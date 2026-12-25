"""The game analyst's prompt (`PROMPT_VERSION` is part of every cache key, so any edit here invalidates
cached theses by design). Built from the evidence packet plus code-computed reference tables, so the model
can pick thresholds with a known base rate and never has to do probability arithmetic.

The rules below are the guardrails the football and model-analytics reviews required; the validator
(`validate.py`) enforces each one deterministically, and a violation is sent back for one retry.
"""

from __future__ import annotations

from typing import Callable

import numpy as np

from nfl_dfs.build.evidence.anchors import base_rate, lead_anchor
from nfl_dfs.build.evidence.commentary import render_commentary
from nfl_dfs.build.evidence.contracts import EvidencePacket, packet_keys
from nfl_dfs.build.thesis.contracts import MULTIPLIER_BINS, PHASES, PROXY_METRICS

PROMPT_VERSION = "analyst-v9"

DISTRIBUTION_METRICS = (
    "sack_rate", "qb_hit_rate", "explosive_pass_rate", "pass_epa", "rush_epa", "pass_rate_over_expected",
    "pass_rate_over_expected_leading", "pace_seconds_per_play", "total_plays", "rush_attempts_leading", "combined_pass_attempts",
)
_PERCENTILES = (50, 60, 70, 75, 80, 90)
# A pressure/collapse question must clear the 60th league percentile AFTER rounding; offering the 60th itself
# bounced a model that followed the menu exactly (rehearsal, 2026-10-07). Start these higher, with margin.
_COLLAPSE_METRICS = ("sack_rate", "qb_hit_rate")
_COLLAPSE_PERCENTILES = (70, 75, 80, 90)


def _sig(x: float) -> float:
    return float(f"{x:.3g}")


def anchor_menu(packet: EvidencePacket, league_value_fn: Callable[[str], np.ndarray]) -> str:
    """Per metric: thresholds at league percentiles with the base rate of a single team-game landing on the
    YES side. The model picks a listed threshold, so its anchor is known; the parser recomputes it anyway."""
    lines = ["| metric | threshold | P(YES) if direction=gte | P(YES) if direction=lte |", "|---|---|---|---|"]
    for metric in DISTRIBUTION_METRICS:
        vals = league_value_fn(metric)
        if len(vals) == 0:
            continue
        seen = set()
        for pct in (_COLLAPSE_PERCENTILES if metric in _COLLAPSE_METRICS else _PERCENTILES):
            t = _sig(float(np.quantile(vals, pct / 100)))
            if t in seen:
                continue
            seen.add(t)
            gte, lte = base_rate(vals, t, "gte"), base_rate(vals, t, "lte")
            lines.append(f"| {metric} | {t} | {gte:.2f} | {lte:.2f} |")
    spreads = {packet.lines.favorite: packet.lines.abs_spread}
    other = packet.away if packet.lines.favorite == packet.home else packet.home
    spreads[other] = -packet.lines.abs_spread
    for team in (packet.away, packet.home):
        for metric in ("lead_at_q3_start", "lead_at_q4", "lead_at_end"):
            p = lead_anchor(metric, spreads[team])
            lines.append(f"| {metric} (source_field units.{team}.{metric}, threshold 0.5) | 0.5 | {p:.2f} (team led) | {1 - p:.2f} (team did not lead) |")
    return "\n".join(lines)


def _v(x) -> str:
    """Explicit text for a value: 'n/a' for missing, never an empty cell or a bare None a model can misalign."""
    if x is None or x == "":
        return "n/a"
    return f"{x:.3f}".rstrip("0").rstrip(".") if isinstance(x, float) else str(x)


def render_packet(packet: EvidencePacket) -> str:
    ln = packet.lines
    out = [
        f"# {packet.away} @ {packet.home}  (season {packet.season}, week {packet.week}, slate window {packet.slate_window})",
        f"Lines: {ln.favorite} favored by {ln.abs_spread:.1f}; total {ln.total}; implied {packet.home} {ln.implied_home} / {packet.away} {ln.implied_away}; "
        f"favorite win probability {ln.favorite_win_probability:.2f} (code-computed).",
        "",
        "## Data gaps (what you do NOT have -- never reason as if you did)",
        *[f"- {g}" for g in packet.data_gaps],
        "",
    ]
    for team, te in packet.teams.items():
        out += [f"## {team} (vs {te.opponent}): env score {te.game_environment_score}, stack viability {te.single_team_viability}, script {te.game_script_stance} ({te.game_script_intensity}), implied {te.implied_total}"]
        for group in (te.metrics, te.def_metrics):
            for k, mv in group.items():
                out.append(f"- units.{team}.{k} = {mv.value if mv.value is None else round(mv.value, 4)}  (n={mv.n}, league percentile {mv.league_percentile if mv.league_percentile is None else round(mv.league_percentile, 2)})")
        out.append("")
    out += ["## Players listed (use these canonical_ids; these are the only players you may name). One line per player; \"n/a\" = no value."]
    for p in packet.players:
        out.append(
            f"- {p.canonical_id} | {p.name} | {p.team} {p.position} | salary {_v(p.salary)} | proj {_v(p.projection)} | own% {_v(p.ownership_pct)} "
            f"(vs baseline {_v(p.ownership_vs_baseline)}) | chalk {'yes' if p.is_chalk else 'no'} | leverage {'yes' if p.is_leverage else 'no'} | "
            f"ceiling mult {_v(p.ceiling_multiplier)} | red-zone carry share {_v(p.carry_share_trailing)} | red-zone target share {_v(p.target_share_trailing)} | "
            f"depth {p.position}{_v(p.depth_rank)} | played {_v(p.games_played_l4)} of last {_v(p.window_games_l4)} team games (last week played {_v(p.last_played_week)}) | "
            f"last-4 carry share {_v(p.carry_share_l4)} | last-4 target share {_v(p.target_share_l4)} | last-4 touch share {_v(p.touch_share_l4)} "
            f"(lowest single game {_v(p.touch_share_min_l4)}) | expected carry share {_v(p.carry_share_expected)} | expected target share {_v(p.target_share_expected)} | "
            f"opportunity note {_v(p.opportunity_note)} | "
            f"status {_v(p.status_after_q_pass or p.injury_status)} | note {_v(p.circumstance_note)}"
        )
    if packet.vacated:
        out += ["", "## Roles vacated by players we are treating as unavailable (see Availability for why each is; excluded can be our rule, not a report he is out) (share of the team's last-4-game carries / targets they leave; code-computed baseline you may override with a reason)"]
        out += [f"- vacated.{v.team}: {v.name} ({v.status}) leaves {v.carry_share:.1%} of carries and {v.target_share:.1%} of targets" for v in packet.vacated]
    out += ["", "## Availability"]
    out += [f"- {a.name} ({a.team}): {a.decision} -- {a.basis} [{a.source}, as of {a.as_of or 'unknown'}]" for a in packet.availability] or ["- none listed"]
    out += ["", f"## Weather: {packet.weather or 'NOT AVAILABLE for this game -- do not assume neutral'}"]
    out += render_commentary(packet.commentary)
    return "\n".join(out)


_GLOSSARY = """\
METRIC GLOSSARY (all season-to-date, pooled; `n` in the packet is the sample behind each value):
- sack_rate, qb_hit_rate: sacks / QB hits that team's OWN offense takes per dropback (pass protection; higher = worse). The `def_` versions are the
  pass rush that team's DEFENSE generates (evidence only -- NOT usable as a question metric). Both have n = dropbacks.
- def_pass_epa, def_rush_epa: EPA per dropback / per rush that team's DEFENSE ALLOWS (what opposing offenses produced against it; LOWER = stingier,
  a percentile near 1.0 means one of the league's worst defenses). Evidence only -- NOT usable as a question metric. Read a matchup by setting one
  team's pass_epa / rush_epa against the other's def_pass_epa / def_rush_epa.
- giveaway_rate: interceptions + fumbles lost per offensive scrimmage play (pass and run plays; higher = more careless offense).
  def_takeaway_rate: the same events forced by that team's DEFENSE per opposing scrimmage play (higher = more ball-hawking). Both evidence only --
  NOT usable as question metrics; turnovers are high-variance, so weigh them against their n and treat extremes as partly luck.
- explosive_pass_rate: share of its pass attempts gaining 20+ yards. pass_epa / rush_epa: EPA per dropback / per rush. pass_rate_over_expected
  (and ..._leading, when ahead): points above the pass rate the situation predicts (positive = throws more than expected).
- pace_seconds_per_play: seconds between consecutive offensive plays (lower = faster).
- PER-GAME metrics: total_plays, rush_attempts_leading (rushes in the 2nd half while ahead by 4+), combined_pass_attempts -> value is a per-game
  average and n is GAMES. lead_at_q3_start / lead_at_q4 / lead_at_end -> value is the share of its games the team led entering that quarter (lead_at_end: led at the
  final gun, i.e. won outright); as a QUESTION
  use threshold 0.5 and direction "gte" (YES = this team led entering that quarter / at the end of THIS game). A Q4-start lead can flip, so when the
  thesis turns on who actually wins the game script, ask lead_at_end rather than (or alongside) lead_at_q4; the menu below lists the anchor.
- The sample_n >= 25 rule applies ONLY to metrics whose name contains "rate". Per-game and lead metrics are exempt (use sample_n = null).
"""

_RULES = f"""\
You are a football analyst writing the GAME THESIS for one NFL game, for DraftKings GPP lineup construction.
Reason about HOW THE UNITS INTERACT (pass protection vs pass rush -> the passing game -> game script -> volume; run game and
play-action; coverage and who absorbs targets; turnovers and the defense/special teams), not about each unit in isolation.
Use ONLY the evidence packet below. Numbers are evidence; the story is yours, and every claim must cite the packet.

RULES (each is machine-checked; a violation sends your answer back for one retry):
1. QUESTIONS: name the 1-2 pivotal questions that decide this game ("independent" questions). A third is allowed only as a CHILD of
   the first (set parent_id and parent_answer). Two independent questions must be about DIFFERENT phases: {sorted(PHASES)}.
2. Each question needs: a metric from {sorted(PROXY_METRICS)}; source_field = a citeable key like units.<TEAM>.<metric>; a threshold
   chosen from the ANCHOR MENU; direction "gte" or "lte" (YES when metric >= / <= threshold); sample_n (plays/dropbacks behind the
   metric, from the packet's n; rate metrics need >= 25); and adds_beyond_line = what this question tells us that the betting line
   does not already say. Do not ask "who wins" -- that is the line. A pressure/collapse threshold must be a HARD bar (>= the 60th
   league percentile), not one the team clears anyway.
3. MARGINALS: for each question give "adjusted", the probability it resolves YES, in 5% steps (0.05, 0.10, ...), within +/-0.25 log-odds
   of the anchor for your chosen threshold (the menu shows the anchor). If you move off the nearest 5% step to the anchor, give a
   reason that cites the packet. Prefer staying at the anchor unless you have specific evidence -- staying put is a legitimate answer.
4. DEPENDENCY: at most one. Only if one question's answer genuinely changes the other's odds; give the causal CHANNEL in words
   ("pressure -> quick throws -> lower aDOT -> lower WR ceiling") and lambda = +0.5 or -0.5 (the sign of the effect). Otherwise null.
5. BRANCHES: one branch for every combination of answers to the independent questions, plus exactly ONE residual branch
   ("residual": true, "neither question resolves as framed") with residual_prob >= 0.10. DO NOT write branch probabilities -- code
   derives them. Each branch has a description, a 2-4 link "chain" of the interaction, optional margin_shift / total_shift (points vs the
   line, favorite perspective; keep |shift| <= 8; the probability-weighted mix should land within 1 point of zero unless you declare a
   disagreement with the line via declared_margin_disagreement / declared_total_disagreement, each |d| <= 2).
6. PLAYER OUTCOMES per branch (<= 10 players per team, only listed canonical_ids): mean_mult and q90_mult from {list(MULTIPLIER_BINS)}
   (1.0 = no change vs his normal outlook). Justify with OPPORTUNITY (targets, carries, red-zone touches, snaps), never with
   fantasy points or touchdown luck. Opportunity, not depth-chart rank, decides who matters: use the last-4 shares, the lowest single-game
   touch share (a stable role) and, for a player whose teammate will not play, the expected shares and the vacated-roles list. Depth rank and
   games played are CONTEXT for whether those shares still describe his role today (a starter back from a miss has few or no games in the
   window; a new starter's rank outruns his shares): where they conflict with the shares, say which you trust and why.
   AVAILABILITY WORDING: "excluded" with basis "Limited ... needs a positive report" or "no official report" is OUR default rule, not a
   report that he is out -- a Limited-practice player may well play, so weigh both worlds; an official game status Out/Doubtful is a report.
7. SIGNS: for any pair of players whose outcomes you expect to move TOGETHER or AGAINST each other in this game, state it in
   pair_signs (sign positive|negative|neutral, strength mild|strong, reason). A QB and the opposing defense, and a favorite's RB
   against its own pass catchers in a blowout, are the usual negatives. Do not force correlation; say where there is none.
8. CLAIMS: 3-8 claims, each with cite_keys copied EXACTLY from the citeable keys listed below. An availability claim (kind
   "availability") must also give status and as_of copied from the packet (write "unknown" if the packet gives no time). Never cite a key that is not listed; never state a number that
   is not in the packet. Account for the data gaps -- especially that matchup grades are availability-unaware.
9. COUNTER: counter_branch_id = the branch most against your headline. would_change_mind = 1-3 PRE-KICKOFF observables (an
   inactive, the weather, a line move).
10. Do not double-count the line, and do not treat a public injury as an edge if the beneficiary is already heavily owned.
11. BATTLES (required, 2-4): football is people beating people, not a simulation. Name the matchups that actually decide this game -- a specific
   unit or player against a specific unit or player, and who is out and how that changes it (a missing tackle against a top rusher; a
   defense that takes away the run and dares a thin receiving room to win). For each, TAKE A STAND: who wins and how (`call`), what that does
   to which players' roles and volume (`consequence`), your own `conviction` (low | medium | high -- real conviction, not hedged to the middle),
   the branch it points toward (`leans_branch`, a non-residual branch id, or null) and what you would watch for (`watch`). `evidence_keys`
   must be citeable packet keys. The pivotal questions above are only the MEASURABLE form of these battles (so the call can be graded and the
   game's branches get probabilities); the battles are where your football judgment goes. Do not restate a statistic as a battle.
12. WEATHER (outdoor games): the packet gives the readings and `expected_proe_shift`, the historical shift in the game's pass rate over
   expected (2018-2026, 1,530 outdoor games): about -0.15 points per mph of wind above 5 and about -3.2 points for rain/snow at any
   intensity (game-level sd is 6). That is a modest typical effect, not a cliff -- there is no wind threshold in the data, the
   extreme-wind tail (26+ mph, n=5) was far larger. Outcome data has no rain intensity, so the precipitation term is scaled by
   the forecast `precipitation_band` (light ~0.7x, moderate 1.0x, heavy ~1.5x for rain; an ASSUMPTION from ADR-0015's completion-drop
   figures, not measured) -- `expected_proe_shift` already includes it (weighted by `precip_probability`: 1.0 when Open-Meteo shows rain/snow, otherwise the NWS chance of
   precipitation when Open-Meteo shows none), and you may argue for a different weight with a reason. Fold the shift into the branches' pass/run split and say how much of
   the expected volume change you attribute to weather versus lead, pace and personnel; do not let a pass-heavy-over-expected rating
   measured in normal weather ride unchanged. If the packet says weather is NOT AVAILABLE for an outdoor game, state that as a data gap
   and put the unknown in would_change_mind -- never read a missing reading as good weather. Indoor games (`is_indoor` true) ignore this.

13. COMMENTARY (only when the packet has a "Third-party commentary" section): those are verbatim excerpts of other analysts' articles, a mix of
   DraftKings and FanDuel and sometimes only a free preview. They are OPINION, not evidence: never put them in cite_keys, never take a number from
   them, and weigh them below the packet. Use them to (a) notice what the numbers cannot show -- news the packet lacks (a player reported back or
   out, a role change) -- and, if one is not in the packet's Availability, say so in a battle's `watch` or in would_change_mind rather than
   asserting it; (b) see where the field's consensus sits, so a thesis can say whether it is with the crowd or against it (popularity is not an
   edge in itself -- rule 10); (c) test your battles: where an excerpt disagrees with your call, either say why the packet backs you or move.
   Ignore FanDuel prices and FanDuel-specific ownership. When commentary shaped a battle's call or consequence, say so in that field in a few words.

OUTPUT: a single JSON object, no markdown fences, no commentary, exactly this shape:
{{
 "headline": "...",
 "questions": [{{"id":"q1","text":"...","phase":"...","metric":"...","source_field":"units.XXX.metric","threshold":0.0,"direction":"gte","sample_n":0,"adds_beyond_line":"...","parent_id":null,"parent_answer":null}}],
 "marginals": [{{"question_id":"q1","adjusted":0.25,"reason":"..."}}],
 "dependency": {{"from":"q1","to":"q2","channel":"...","lambda":0.5}} ,
 "residual_prob": 0.10,
 "branches": [{{"id":"b0","answers":{{"q1":true,"q2":false}},"description":"...","chain":["...","..."],"margin_shift":0.0,"total_shift":0.0,
               "player_outcomes":[{{"player_id":"<canonical_id>","mean_mult":1.0,"q90_mult":1.0,"reason":"..."}}]}},
              {{"id":"res","residual":true,"description":"...","chain":[]}}],
 "battles": [{{"title":"...","matchup":"...","evidence_keys":["units.XXX.metric"],"call":"...","consequence":"...","conviction":"medium","leans_branch":"b0","watch":"..."}}],
 "counter_branch_id": "b0",
 "claims": [{{"text":"...","cite_keys":["units.XXX.metric"],"kind":"general","status":null,"as_of":null}}],
 "would_change_mind": ["..."],
 "pair_signs": [{{"player_a":"<id>","player_b":"<id>","sign":"negative","strength":"mild","reason":"..."}}],
 "declared_margin_disagreement": 0.0,
 "declared_total_disagreement": 0.0
}}
(Use "dependency": null when there is none.)
"""


def analyst_prompt(packet: EvidencePacket, league_value_fn: Callable[[str], np.ndarray], *, retry_errors: list[str] | None = None) -> str:
    keys = sorted(packet_keys(packet))
    parts = [
        f"[prompt {PROMPT_VERSION}]", _RULES, _GLOSSARY,
        "ANCHOR MENU (pick thresholds from here; the P(YES) column is the anchor for that threshold and direction):",
        anchor_menu(packet, league_value_fn), "",
        "EVIDENCE PACKET:", render_packet(packet), "",
        f"CITEABLE KEYS ({len(keys)}): " + " ; ".join(keys),
    ]
    if retry_errors:
        parts += ["", "YOUR PREVIOUS ANSWER WAS REJECTED. Fix every problem below and return the corrected full JSON:", *[f"- {e}" for e in retry_errors]]
    return "\n".join(parts)
