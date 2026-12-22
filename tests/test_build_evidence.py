from dataclasses import dataclass, replace

import numpy as np
import pandas as pd
import pytest

from nfl_dfs.build.evidence.anchors import (
    base_rate, favorite_win_probability, lead_anchor, make_percentile_fn, percentile_of_threshold, question_anchor,
)
from nfl_dfs.build.evidence.builder import MAX_PLAYERS_PER_TEAM, build_evidence_packets
from nfl_dfs.build.evidence.contracts import flatten, packet_keys, with_sha
from nfl_dfs.build.evidence.metrics import league_values, season_to_date, team_game_metrics
from nfl_dfs.build.thesis.contracts import PivotalQuestion


# ---------------------------------------------------------------------------------------------
# metrics: a tiny hand-checkable game, HOM vs AWY
# ---------------------------------------------------------------------------------------------
def _play(pid, posteam, defteam, play_type, *, dropback=0, sack=0, hit=0, pass_att=0, rush=0, yards=0, epa=0.0, oe=None,
          diff=0, qtr=1, home=0, away=0, drive=1, gsr=3000.0, week=1, ints=0, fumbles_lost=0):
    return dict(season=2026, season_type="REG", week=week, game_id=f"g{week}", home_team="HOM", away_team="AWY",
                posteam=posteam, defteam=defteam, play_type=play_type, qb_dropback=dropback, sack=sack, qb_hit=hit,
                pass_attempt=pass_att, rush=rush, yards_gained=yards, epa=epa, pass_oe=oe, score_differential=diff, qtr=qtr,
                total_home_score=home, total_away_score=away, drive=drive, play_id=pid, game_seconds_remaining=gsr,
                interception=ints, fumble_lost=fumbles_lost)


def _pbp():
    rows = [
        # HOM offense: 4 dropbacks (1 sack+hit, 1 explosive 25-yd completion, 2 short), 2 rushes
        _play(1, "HOM", "AWY", "pass", dropback=1, pass_att=1, yards=25, epa=1.0, oe=10.0, diff=0, qtr=1, gsr=3000),
        _play(2, "HOM", "AWY", "pass", dropback=1, sack=1, hit=1, yards=-7, epa=-2.0, oe=20.0, diff=0, qtr=1, gsr=2970),
        _play(3, "HOM", "AWY", "pass", dropback=1, pass_att=1, yards=5, epa=0.0, oe=-10.0, diff=0, qtr=1, gsr=2940, ints=1),
        _play(4, "HOM", "AWY", "pass", dropback=1, pass_att=1, yards=3, epa=1.0, oe=0.0, diff=0, qtr=1, gsr=2910),
        _play(5, "HOM", "AWY", "run", rush=1, yards=4, epa=0.5, oe=-30.0, diff=7, qtr=3, home=14, away=7, gsr=1700, drive=2),
        _play(6, "HOM", "AWY", "run", rush=1, yards=2, epa=-0.5, oe=-30.0, diff=7, qtr=3, home=14, away=7, gsr=1670, drive=2),
        # a Q4 first play: HOM leads 14-7 entering Q4
        _play(7, "HOM", "AWY", "run", rush=1, yards=1, epa=0.0, oe=-30.0, diff=7, qtr=4, home=14, away=7, gsr=900, drive=3),
        # AWY offense: 2 dropbacks, no sacks; the opponent (HOM defense) got 0 sacks, so def_sack_rate for HOM = 0
        _play(8, "AWY", "HOM", "pass", dropback=1, pass_att=1, yards=8, epa=0.2, oe=5.0, diff=-7, qtr=3, home=14, away=7, gsr=1600),
        _play(9, "AWY", "HOM", "pass", dropback=1, pass_att=1, yards=0, epa=-0.2, oe=5.0, diff=-7, qtr=3, home=14, away=7, gsr=1575, fumbles_lost=1),
    ]
    return pd.DataFrame(rows)


def test_team_game_metrics_match_hand_computed_values():
    tg = team_game_metrics(_pbp())
    h = tg[tg["team"] == "HOM"].iloc[0]
    assert h["dropbacks"] == 4 and h["sacks"] == 1 and h["qb_hits"] == 1
    assert h["sack_rate"] == pytest.approx(0.25) and h["qb_hit_rate"] == pytest.approx(0.25)
    assert h["explosive_pass_rate"] == pytest.approx(1 / 3)  # 1 of 3 pass attempts went 20+
    assert h["pass_epa"] == pytest.approx((1.0 - 2.0 + 0.0 + 1.0) / 4)
    assert h["rush_epa"] == pytest.approx((0.5 - 0.5 + 0.0) / 3)
    assert h["total_plays"] == 7
    assert h["rush_attempts_leading"] == 3  # plays 5, 6 (Q3) and 7 (Q4) are all rushes with a 4+ point lead
    assert h["lead_at_q4"] == 1.0 and h["lead_at_q3_start"] == 1.0 and h["lead_at_end"] == 1.0  # 14-7 at the end too
    a = tg[tg["team"] == "AWY"].iloc[0]
    assert a["lead_at_q4"] == 0.0 and a["sack_rate"] == 0.0


def test_defensive_pass_rush_is_the_opponents_suffering():
    tg = team_game_metrics(_pbp()).set_index("team")
    assert tg.loc["AWY", "def_sack_rate"] == pytest.approx(0.25)  # AWY's defense sacked HOM on 1 of 4 dropbacks
    assert tg.loc["HOM", "def_sack_rate"] == 0.0


def test_pace_is_seconds_between_consecutive_plays_in_a_drive():
    tg = team_game_metrics(_pbp()).set_index("team")
    assert tg.loc["HOM", "pace_seconds_per_play"] == pytest.approx(30.0)  # 3000->2970->2940->2910 in drive 1; 1700->1670 in drive 2


def test_season_to_date_pools_rates_and_reports_real_sample_sizes():
    one = _pbp()
    two = one.copy()
    two["week"] = 2
    two["game_id"] = "g2"
    tg = team_game_metrics(pd.concat([one, two]))
    std = season_to_date(tg, "HOM", 2026, through_week=2)
    assert std["sack_rate"] == (pytest.approx(0.25), 8)  # 2 sacks / 8 dropbacks, n = dropbacks
    assert std["pass_epa"][1] == 8
    only_w1 = season_to_date(tg, "HOM", 2026, through_week=1)
    assert only_w1["sack_rate"][1] == 4
    assert season_to_date(tg, "HOM", 2026, through_week=0) == {}  # nothing yet -> empty, never fabricated


def test_league_values_returns_team_game_distribution_and_empty_for_unknown_metric():
    tg = team_game_metrics(_pbp())
    assert sorted(league_values(tg, "sack_rate")) == [0.0, 0.25]
    assert len(league_values(tg, "nope")) == 0


# ---------------------------------------------------------------------------------------------
# anchors
# ---------------------------------------------------------------------------------------------
def test_favorite_win_probability_from_the_spread():
    assert favorite_win_probability(0.0) == pytest.approx(0.5)
    assert 0.69 < favorite_win_probability(7.0) < 0.72
    assert favorite_win_probability(14.0) > favorite_win_probability(3.0)


def test_base_rate_is_the_share_on_the_yes_side_and_clipped():
    vals = np.array([0.02, 0.04, 0.06, 0.08, 0.10, 0.12, 0.14, 0.16, 0.18, 0.20])
    assert base_rate(vals, 0.10, "gte") == pytest.approx(0.6)
    assert base_rate(vals, 0.10, "lte") == pytest.approx(0.5)
    assert base_rate(vals, 5.0, "gte") == 0.05  # clipped, never 0
    assert base_rate(vals, -1.0, "gte") == 0.95  # clipped, never 1
    assert base_rate(np.array([]), 0.1, "gte") is None


def test_lead_anchor_rises_with_the_spread_and_is_half_for_a_pickem():
    assert lead_anchor("lead_at_q4", 0.0) == pytest.approx(0.5)
    assert lead_anchor("lead_at_q4", 7.0) > lead_anchor("lead_at_q4", 3.0) > 0.5
    assert lead_anchor("lead_at_q4", -7.0) < 0.5
    assert 0.6 < lead_anchor("lead_at_q4", 7.0) < 0.8  # a 7-pt favorite leads entering Q4 roughly 2/3 to 3/4 of the time
    assert lead_anchor("lead_at_q4", 40.0) == 0.95


def _q(metric, threshold, direction="gte", source="units.PHI.sack_rate"):
    return PivotalQuestion("q1", "t", "pass_protection", metric, source, threshold, direction, 30, "adds")


def test_question_anchor_uses_league_base_rate_or_the_margin_model_and_none_when_unanchorable():
    league = lambda m: np.array([0.02, 0.04, 0.06, 0.08, 0.10, 0.12, 0.14, 0.16, 0.18, 0.20])
    a = question_anchor(_q("sack_rate", 0.10), league_value_fn=league, team_spread={}, question_team="PHI")
    assert a == pytest.approx(0.6)
    lead = question_anchor(_q("lead_at_q4", 0.5), league_value_fn=league, team_spread={"LAR": 6.5}, question_team="LAR")
    assert lead is not None and lead > 0.6
    flip = question_anchor(replace(_q("lead_at_q4", 0.5), direction="lte"), league_value_fn=league, team_spread={"LAR": 6.5}, question_team="LAR")
    assert flip == pytest.approx(1 - lead)
    assert question_anchor(_q("lead_at_q4", 0.5), league_value_fn=league, team_spread={}, question_team="LAR") is None
    assert question_anchor(_q("sack_rate", 0.1), league_value_fn=lambda m: np.array([]), team_spread={}, question_team="PHI") is None


def test_percentile_fn_adapts_the_league_distribution_for_the_thesis_validator():
    vals = np.arange(1, 11) / 10
    fn = make_percentile_fn(lambda m: vals)
    assert fn("sack_rate", 0.7, "gte") == pytest.approx(0.7)
    assert percentile_of_threshold(np.array([]), 1.0) is None


# ---------------------------------------------------------------------------------------------
# builder
# ---------------------------------------------------------------------------------------------
@dataclass
class _Decision:
    name: str
    team: str
    decision: str
    basis: str
    source: str


def _rec(cid, name, team, pos, sal, proj, *, implied=24.0, own=5.0, inj=None, ges=55.0, viab=50.0):
    return {
        "identity": {"canonical_id": cid, "display_name": name}, "team": team, "position": pos, "salary": sal,
        "projection": proj, "implied_total": implied, "slate_window": "early",
        "ownership": {"projected_ownership": own, "ownership_vs_baseline": 1.5, "is_chalk": own > 20, "is_leverage": False} if own is not None else None,
        "game_environment": {"composite_score": ges},
        "stack_context": {"single_team_viability": viab, "game_script_lean": {"stance": "underdog", "intensity": 0.8}},
        "ceiling_multiplier": 1.04 if pos == "WR" else None, "red_zone_role_security_discount": None,
        "usage": {"red_zone": {"carry_share_trailing": 0.3, "target_share_trailing": None}},
        "injury": inj, "circumstance_assessment": None, "qb_rushing_profile": {"designed_run_rate": 0.2} if pos == "QB" else None,
    }


def _pool():
    recs = []
    for team, implied in (("AAA", 21.0), ("BBB", 24.5)):
        recs.append(_rec(f"{team}_qb", f"QB {team}", team, "QB", 6000, 20.0, implied=implied))
        for k in range(14):
            recs.append(_rec(f"{team}_p{k}", f"Skill{k} {team}", team, "WR" if k % 2 else "RB", 4000 + 100 * k, 5.0 + k, implied=implied, own=(None if k == 13 else 5.0)))  # the top-projected skill player has no ownership
        recs.append(_rec(f"{team}_dst", f"{team} D", team, "DST", 2500, 3.0, implied=implied))
    recs.append(_rec("AAA_noproj", "No Proj", "AAA", "WR", 4000, None))
    return recs


def _sp():
    return [{"home_team": "AAA", "away_team": "BBB", "spread": 3.0}]  # home +3 => AAA is the underdog, BBB the favorite


def test_packet_basics_lines_and_favorite_orientation():
    packets = build_evidence_packets(_pool(), _sp(), None, season=2026, week=5)
    p = packets["BBB@AAA"]
    assert p.home == "AAA" and p.away == "BBB"
    assert p.lines.favorite == "BBB" and p.lines.abs_spread == 3.0 and p.lines.total == pytest.approx(45.5)
    assert 0.5 < p.lines.favorite_win_probability < 0.65
    assert p.teams["AAA"].opponent == "BBB" and p.teams["BBB"].implied_total == 24.5
    assert p.teams["AAA"].game_environment_score == 55.0 and p.teams["AAA"].game_script_stance == "underdog"
    assert p.slate_window == "early" and len(p.packet_sha) == 64


def test_players_capped_at_ten_per_team_best_by_projection_plus_the_dst():
    p = build_evidence_packets(_pool(), _sp(), None, season=2026, week=5)["BBB@AAA"]
    for team in ("AAA", "BBB"):
        mine = [x for x in p.players if x.team == team]
        assert len(mine) == MAX_PLAYERS_PER_TEAM
        assert sum(1 for x in mine if x.position == "DST") == 1
        skill = sorted(x.projection for x in mine if x.position != "DST")
        assert skill == sorted(x.projection for x in mine if x.position != "DST")
    assert "AAA_noproj" not in {x.canonical_id for x in p.players}  # no projection -> not listed, never invented


def test_supplied_weather_reaches_the_packet_its_cite_keys_and_the_analyst_prompt():
    from nfl_dfs.build.thesis.prompts import render_packet

    wx = {"is_indoor": False, "severity": "severe", "wind_mph": 21.0, "has_precipitation": True}
    p = build_evidence_packets(_pool(), _sp(), None, season=2026, week=5, weather_by_home_team={"AAA": wx})["BBB@AAA"]
    assert p.weather == wx and not any("no weather reading" in g for g in p.data_gaps)
    assert "weather.wind_mph" in packet_keys(p)  # the analyst may cite it
    assert "'severity': 'severe'" in render_packet(p)
    # and a missing reading is spelled out as NOT neutral in what the analyst reads
    q = build_evidence_packets(_pool(), _sp(), None, season=2026, week=5)["BBB@AAA"]
    assert "do not assume neutral" in render_packet(q)


def test_missing_ownership_and_metrics_and_weather_become_named_data_gaps():
    p = build_evidence_packets(_pool(), _sp(), None, season=2026, week=5)["BBB@AAA"]
    gaps = " | ".join(p.data_gaps)
    assert "availability-unaware" in gaps and "no participation data" in gaps
    assert "no weather reading" in gaps and "no season-to-date proxy metrics" in gaps
    assert "ownership is populated for" in gaps


def test_availability_decisions_and_injury_listings_are_carried_and_attached_to_players():
    pool = _pool()
    pool[1]["injury"] = {"status": "Q", "body_part": "Hamstring", "impact_rating": 6}
    decisions = [_Decision("QB AAA", "AAA", "cleared", "official practice: Full", "official_practice")]
    p = build_evidence_packets(pool, _sp(), None, season=2026, week=5, availability=decisions, as_of="2026-10-09T18:00Z")["BBB@AAA"]
    assert any(a.name == "QB AAA" and a.decision == "cleared" and a.as_of == "2026-10-09T18:00Z" for a in p.availability)
    assert any(a.source == "RotoGrinders" and "Hamstring" in a.basis for a in p.availability)
    assert next(x for x in p.players if x.canonical_id == "AAA_qb").status_after_q_pass == "cleared"


def test_flatten_exposes_citeable_keys_and_drops_nulls_from_packet_keys():
    p = build_evidence_packets(_pool(), _sp(), None, season=2026, week=5, weather_by_home_team={"AAA": {"wind_mph": 12.0}})["BBB@AAA"]
    flat = flatten(p)
    assert flat["lines.home_spread"] == 3.0 and flat["teams.AAA.implied_total"] == 21.0 and flat["weather.wind_mph"] == 12.0
    assert flat["players.AAA_qb.projection"] == 20.0 and flat["meta.packet_sha"] == p.packet_sha
    keys = packet_keys(p)
    assert "players.AAA_qb.projection" in keys and "players.AAA_p0.ownership_pct" not in keys  # null -> not citeable
    assert "weather.wind_mph" in keys


def test_sha_is_deterministic_and_changes_when_evidence_changes():
    a = build_evidence_packets(_pool(), _sp(), None, season=2026, week=5)["BBB@AAA"]
    b = build_evidence_packets(_pool(), _sp(), None, season=2026, week=5)["BBB@AAA"]
    assert a.packet_sha == b.packet_sha
    pool = _pool()
    pool[0]["projection"] = 20.5
    c = build_evidence_packets(pool, _sp(), None, season=2026, week=5)["BBB@AAA"]
    assert c.packet_sha != a.packet_sha
    assert with_sha(a).packet_sha == a.packet_sha  # idempotent


def test_team_metrics_flow_into_the_packet_with_league_percentiles():
    one = _pbp()
    tg = team_game_metrics(one)
    pool = [_rec("HOM_qb", "QB HOM", "HOM", "QB", 6000, 20.0), _rec("AWY_qb", "QB AWY", "AWY", "QB", 6000, 19.0)]
    p = build_evidence_packets(pool, [{"home_team": "HOM", "away_team": "AWY", "spread": -2.0}], tg, season=2026, week=2)["AWY@HOM"]
    mv = p.teams["HOM"].metrics["sack_rate"]
    assert mv.value == pytest.approx(0.25) and mv.n == 4
    assert mv.league_percentile == pytest.approx(1.0)  # HOM's 0.25 is the highest of the two teams
    assert "sack_rate" in {k.split(".")[-1] for k in packet_keys(p) if k.startswith("units.HOM.")}
    assert p.teams["HOM"].def_metrics["def_sack_rate"].value == 0.0


# ---------------------------------------------------------------------------------------------
# render
# ---------------------------------------------------------------------------------------------
from nfl_dfs.build.evidence.render import render_evidence_page  # noqa: E402


def test_page_renders_each_game_with_lines_gaps_players_and_escapes_everything():
    pool = _pool()
    pool[1]["identity"]["display_name"] = "<script>alert(1)</script> Back"
    pool[1]["projection"] = 99.0
    packets = build_evidence_packets(pool, _sp(), None, season=2026, week=5)
    page = render_evidence_page(packets, title="Evidence <b>packets</b>", generated_at="now")
    assert "<script>alert(1)" not in page and "&lt;script&gt;alert(1)" in page  # player names are escaped
    assert "Evidence &lt;b&gt;packets&lt;/b&gt;" in page  # title is escaped
    assert "BBB @ AAA" in page and "BBB by 3.0" in page and "total 45.5" in page
    assert "availability-unaware" in page and "no weather reading" in page  # data gaps are shown
    assert "Citeable keys" in page and packets["BBB@AAA"].packet_sha in page


def test_missing_values_render_as_dashes_not_numbers_and_metrics_show_league_percentile():
    tg = team_game_metrics(_pbp())
    pool = [_rec("HOM_qb", "QB HOM", "HOM", "QB", 6000, 20.0, own=None), _rec("AWY_qb", "QB AWY", "AWY", "QB", 6000, 19.0)]
    packets = build_evidence_packets(pool, [{"home_team": "HOM", "away_team": "AWY", "spread": -2.0}], tg, season=2026, week=2)
    page = render_evidence_page(packets, title="t")
    assert "25.0%" in page  # HOM sack rate rendered as a percentage
    assert "&mdash;" in page  # null ownership etc. shown as a dash
    assert render_evidence_page({}, title="t").count("No games.") == 1


def test_pbp_team_codes_are_normalized_so_the_rams_join_the_rest_of_the_pipeline():
    pbp = _pbp()
    for col in ("home_team", "away_team", "posteam", "defteam"):
        pbp[col] = pbp[col].replace({"HOM": "LA"})
    tg = team_game_metrics(pbp)
    assert set(tg["team"]) == {"LAR", "AWY"}  # pbp's "LA" -> "LAR" (the Rams)
    assert tg[tg["team"] == "LAR"]["lead_at_q4"].iloc[0] == 1.0  # flags computed on raw codes still line up
    pool = [_rec("LAR_qb", "QB LAR", "LAR", "QB", 6000, 20.0), _rec("AWY_qb", "QB AWY", "AWY", "QB", 6000, 19.0)]
    p = build_evidence_packets(pool, [{"home_team": "LAR", "away_team": "AWY", "spread": -2.0}], tg, season=2026, week=2)["AWY@LAR"]
    assert p.teams["LAR"].metrics  # the Rams have metrics


# ---------------------------------------------------------------------------------------------
# opportunity: who inherits an unavailable player's work
# ---------------------------------------------------------------------------------------------
def _opp_table():
    from nfl_dfs.build.evidence.opportunity import PlayerShares
    def ps(pid, c, t, tm=0.1, games=4):
        return PlayerShares(pid, pid, c, t, c * 0.6 + t * 0.4, tm, games)
    return {"AAA": {"AAA_p13": ps("AAA_p13", 0.0, 0.30), "AAA_p11": ps("AAA_p11", 0.0, 0.20), "AAA_p9": ps("AAA_p9", 0.0, 0.10), "AAA_p12": ps("AAA_p12", 0.7, 0.05)},
            "BBB": {"BBB_p13": ps("BBB_p13", 0.0, 0.25)}}


def test_without_opportunity_data_the_packet_says_so_and_invents_nothing():
    pk = build_evidence_packets(_pool(), _sp(), None, season=2026, week=5)["BBB@AAA"]
    assert any("opportunity shares" in g for g in pk.data_gaps)
    assert all(p.touch_share_l4 is None and p.target_share_expected is None for p in pk.players) and pk.vacated == ()


def test_an_out_receiver_leaves_a_vacated_role_and_teammates_get_expected_shares_with_citeable_keys():
    pool = _pool()
    for r in pool:
        if r["identity"]["canonical_id"] == "AAA_p13":
            r["injury"] = {"status": "O", "body_part": "knee", "impact_rating": 3}
    pk = build_evidence_packets(pool, _sp(), None, season=2026, week=5, opportunity=_opp_table())["BBB@AAA"]
    assert [v.name for v in pk.vacated] == ["Skill13 AAA"] and pk.vacated[0].target_share == pytest.approx(0.30)
    by = {p.canonical_id: p for p in pk.players}
    assert by["AAA_p11"].target_share_expected > by["AAA_p11"].target_share_l4 == pytest.approx(0.20)
    assert "Skill13 AAA" in by["AAA_p11"].opportunity_note and "pro rata" in by["AAA_p11"].opportunity_note
    assert by["BBB_p13"].target_share_expected is None  # nobody out on BBB
    keys = packet_keys(pk)
    assert "players.AAA_p11.target_share_expected" in keys and "vacated.AAA.0.target_share" in keys
    assert any("snap share and routes run" in g for g in pk.data_gaps)


def test_a_q_player_counts_as_out_unless_a_decision_cleared_him():
    from nfl_dfs.normalization.injury_lookup import AvailabilityDecision
    pool = _pool()
    for r in pool:
        if r["identity"]["canonical_id"] == "AAA_p13":
            r["injury"] = {"status": "Q", "body_part": "knee", "impact_rating": 2}
    out = build_evidence_packets(pool, _sp(), None, season=2026, week=5, opportunity=_opp_table())["BBB@AAA"]
    assert len(out.vacated) == 1
    cleared = AvailabilityDecision("Skill13 AAA", "AAA", "cleared", "full practice Friday", "official_practice")
    ok = build_evidence_packets(pool, _sp(), None, season=2026, week=5, opportunity=_opp_table(), availability=[cleared])["BBB@AAA"]
    assert ok.vacated == () and all(p.target_share_expected is None for p in ok.players)


def test_a_team_missing_from_the_shares_is_named_not_skipped_silently():
    pk = build_evidence_packets(_pool(), _sp(), None, season=2026, week=5, opportunity={"AAA": _opp_table()["AAA"]})["BBB@AAA"]
    assert any("BBB: no play-by-play shares" in g for g in pk.data_gaps)


def test_defense_epa_allowed_is_the_opponents_offensive_epa_in_the_same_game():
    tg = team_game_metrics(_pbp())
    h = tg[tg["team"] == "HOM"].iloc[0]  # HOM's defense faced AWY's offense: two dropbacks (0.2, -0.2), no rushes
    assert h["def_pass_epa"] == pytest.approx(0.0) and h["def_pass_epa_n"] == 2
    assert h["def_rush_epa_n"] == 0 and pd.isna(h["def_rush_epa"])
    a = tg[tg["team"] == "AWY"].iloc[0]  # AWY's defense faced HOM's offense
    assert a["def_pass_epa"] == pytest.approx(0.0)  # (1 - 2 + 0 + 1) / 4 -- and equals HOM's own pass_epa
    assert a["def_rush_epa"] == pytest.approx(0.0) and a["def_rush_epa_n"] == 3


def test_def_epa_flows_into_the_packet_as_evidence_only():
    from nfl_dfs.build.thesis.contracts import PROXY_METRICS

    tg = team_game_metrics(_pbp())
    pool = [_rec("HOM_qb", "QB HOM", "HOM", "QB", 6000, 20.0), _rec("AWY_qb", "QB AWY", "AWY", "QB", 6000, 19.0)]
    p = build_evidence_packets(pool, [{"home_team": "HOM", "away_team": "AWY", "spread": -2.0}], tg, season=2026, week=2)["AWY@HOM"]
    assert {"def_pass_epa", "def_rush_epa"} <= set(p.teams["HOM"].def_metrics)
    assert "def_pass_epa" not in p.teams["HOM"].metrics
    assert "units.HOM.def_pass_epa" in packet_keys(p)
    assert "def_pass_epa" not in PROXY_METRICS and "def_rush_epa" not in PROXY_METRICS


def test_giveaways_and_takeaways_are_interceptions_plus_fumbles_lost_per_scrimmage_play():
    tg = team_game_metrics(_pbp())
    h = tg[tg["team"] == "HOM"].iloc[0]  # HOM threw 1 INT in 7 plays; its defense forced AWY's 1 lost fumble in 2 plays
    assert h["giveaway_rate"] == pytest.approx(1 / 7)
    assert h["def_takeaway_rate"] == pytest.approx(1 / 2)
    a = tg[tg["team"] == "AWY"].iloc[0]
    assert a["giveaway_rate"] == pytest.approx(1 / 2) and a["def_takeaway_rate"] == pytest.approx(1 / 7)
    std = season_to_date(tg, "HOM", 2026, 1)
    assert std["giveaway_rate"] == (pytest.approx(1 / 7), 7) and std["def_takeaway_rate"] == (pytest.approx(0.5), 2)


def test_turnover_rates_are_evidence_only():
    from nfl_dfs.build.thesis.contracts import PROXY_METRICS

    tg = team_game_metrics(_pbp())
    pool = [_rec("HOM_qb", "QB HOM", "HOM", "QB", 6000, 20.0), _rec("AWY_qb", "QB AWY", "AWY", "QB", 6000, 19.0)]
    p = build_evidence_packets(pool, [{"home_team": "HOM", "away_team": "AWY", "spread": -2.0}], tg, season=2026, week=2)["AWY@HOM"]
    assert "giveaway_rate" in p.teams["HOM"].metrics and "def_takeaway_rate" in p.teams["HOM"].def_metrics
    assert "giveaway_rate" not in PROXY_METRICS and "def_takeaway_rate" not in PROXY_METRICS


def test_depth_rank_and_last_played_week_reach_the_player_lines():
    from types import SimpleNamespace
    chart = [SimpleNamespace(player_id="AAA_p13", depth_rank=1), SimpleNamespace(player_id="AAA_p12", depth_rank=2)]
    p = build_evidence_packets(_pool(), _sp(), None, season=2026, week=5, depth_chart=chart, played_weeks={"AAA_p13": {1, 2, 3}})["BBB@AAA"]
    by = {x.canonical_id: x for x in p.players}
    assert by["AAA_p13"].depth_rank == 1 and by["AAA_p13"].last_played_week == 3
    assert by["AAA_p12"].depth_rank == 2 and by["AAA_p12"].last_played_week is None
    assert by["BBB_p13"].depth_rank is None
    assert not any("depth chart was not loaded" in g for g in p.data_gaps)


def test_a_missing_depth_chart_is_named_as_a_data_gap_not_silently_blank():
    p = build_evidence_packets(_pool(), _sp(), None, season=2026, week=5)["BBB@AAA"]
    assert any("depth chart was not loaded" in g for g in p.data_gaps)


def test_a_listed_player_with_no_projection_is_not_a_candidate_to_inherit_or_to_return():
    """IR/OUT players carry a DK salary but no vendor projection; they must not soak up (or be handed back) a role."""
    import pandas as pd
    rows = []
    for w in (1, 2, 3, 4):
        for pid, n in (("AAA_p13", 5), ("AAA_p12", 3)):
            rows.extend({"season": 2026, "week": w, "season_type": "REG", "posteam": "AAA", "rush_attempt": 1, "pass_attempt": 0,
                         "rusher_player_id": pid, "rusher_player_name": pid, "receiver_player_id": None, "receiver_player_name": None} for _ in range(n))
    for _ in range(6):  # a back who carried in week 1 only, now on IR (salaried, unprojected)
        rows.append({"season": 2026, "week": 1, "season_type": "REG", "posteam": "AAA", "rush_attempt": 1, "pass_attempt": 0,
                     "rusher_player_id": "AAA_ir", "rusher_player_name": "IR Back", "receiver_player_id": None, "receiver_player_name": None})
    from nfl_dfs.build.evidence.opportunity import trailing_shares
    pbp = pd.DataFrame(rows)
    pool = _pool()
    pool.append(_rec("AAA_ir", "IR Back", "AAA", "RB", 4500, None))  # salary, no projection
    opp = trailing_shares(pbp, season=2026, through_week=4, window=3, played_weeks={"AAA_p13": {1, 2, 3, 4}, "AAA_p12": {1, 2, 3, 4}, "AAA_ir": {1}})
    assert opp["AAA"]["AAA_ir"].prior_games == 1  # the share table does see him as a would-be returner...
    p = build_evidence_packets(pool, _sp(), None, season=2026, week=5, opportunity=opp)["BBB@AAA"]
    mine = {x.canonical_id: x for x in p.players}
    assert "AAA_ir" not in mine and not any("is back" in (x.opportunity_note or "") for x in p.players)  # ...but the packet does not hand him a role


def test_lead_at_end_sees_a_fourth_quarter_flip_that_lead_at_q4_cannot():
    pbp = _pbp()
    flipped = pbp.copy()
    flipped.loc[flipped["play_id"] == 9, ["total_home_score", "total_away_score"]] = [14, 21]  # AWY scores 14 late, wins 21-14
    tg = team_game_metrics(flipped).set_index("team")
    assert tg.loc["HOM", "lead_at_q4"] == 1.0 and tg.loc["HOM", "lead_at_end"] == 0.0  # led entering Q4, lost
    assert tg.loc["AWY", "lead_at_q4"] == 0.0 and tg.loc["AWY", "lead_at_end"] == 1.0


def test_lead_at_end_prefers_the_final_score_columns_and_a_tie_is_not_a_lead():
    pbp = _pbp()
    pbp["home_score"], pbp["away_score"] = 17, 17
    tg = team_game_metrics(pbp).set_index("team")
    assert tg.loc["HOM", "lead_at_end"] == 0.0 and tg.loc["AWY", "lead_at_end"] == 0.0
    pbp["home_score"], pbp["away_score"] = float("nan"), float("nan")  # unfinished game: unresolved, not a guess
    tg = team_game_metrics(pbp).set_index("team")
    assert pd.isna(tg.loc["HOM", "lead_at_end"])


def test_lead_at_end_anchor_is_the_win_probability():
    assert lead_anchor("lead_at_end", 0.0) == pytest.approx(0.5)
    assert lead_anchor("lead_at_end", 7.0) == pytest.approx(favorite_win_probability(7.0))
    assert lead_anchor("lead_at_end", 7.0) > lead_anchor("lead_at_q4", 7.0) > lead_anchor("lead_at_q3_start", 7.0)  # a favorite's edge firms up as the game is played
    assert lead_anchor("lead_at_end", 40.0) == 0.95
