"""Third-party article commentary on the evidence packet (build/evidence/commentary.py)."""

import datetime as dt

from nfl_dfs.build.evidence.builder import build_evidence_packets
from nfl_dfs.build.evidence.commentary import ArticleDoc, digest, eligible, render_commentary, select_for_game, units
from nfl_dfs.build.evidence.contracts import flatten, packet_keys
from nfl_dfs.build.evidence.fingerprint import material_fingerprint
from nfl_dfs.build.expert.prompts import render_article_consensus
from nfl_dfs.build.thesis.prompts import PROMPT_VERSION, render_packet

TODAY = dt.date(2026, 12, 25)
PLAYERS = [("Jordan Love", "GB"), ("Christian Watson", "GB"), ("Josh Jacobs", "GB"), ("Caleb Williams", "CHI"), ("Savion Williams", "GB")]

SURVEY = (
    "Who is your favorite correlation?\n"
    "stevietpfl:\nJordan Love\n+\nChristian Watson\n+\nSavion Williams\n"
    "– This is my favorite stack on the slate. Watson had a 32.8% target share in those 2 games and 50.6% of the team's air yards.\n"
    "A paragraph about nothing relevant at all, just long enough to close a unit on its own line here.\n"
    "Krayton: the Packers are my favorite team once again, and Jacobs is a fade for me because of the matchup ahead.\n"
)


def _doc(title="NFL DFS Expert Survey: Week 16 (Christmas Slate)", date="2026-12-24", text=SURVEY, slug="survey-week-16", **kw):
    return ArticleDoc("RotoGrinders", slug, title, "Staff", date, text, **kw)


def _select(docs, **kw):
    return select_for_game(docs, teams=("CHI", "GB"), players=PLAYERS, week=16, as_of=TODAY, **kw)


def test_units_merge_short_fragments_into_the_following_sentence():
    us = units(SURVEY)
    stack = next(u for u in us if "Jordan Love" in u)
    assert "stevietpfl: Jordan Love + Christian Watson + Savion Williams" in stack  # the name-per-line table collapsed into one unit
    assert "32.8% target share" in stack


def test_select_matches_players_and_team_nicknames_verbatim():
    snips = _select([_doc()])
    texts = " ".join(s.text for s in snips)
    assert "32.8% target share" in texts and "Packers" in texts
    assert all("nothing relevant" not in s.text for s in snips)  # a unit that names no player/team is not selected
    assert snips[0].source == "RotoGrinders" and snips[0].title.startswith("NFL DFS Expert Survey")


def test_last_name_matches_only_when_unique_among_listed_players():
    only_jacobs = _select([_doc(text="Jacobs looks like a fade for me because of the matchup ahead and the likely game script here.\n")])
    assert only_jacobs and only_jacobs[0].mentions == ("Josh Jacobs",)
    ambiguous = _select([_doc(text="Williams looks like a strong play for me because of the matchup ahead and the likely game script.\n")])
    assert ambiguous == ()  # two Williamses are listed: a bare "Williams" cannot be attributed


def test_bare_last_name_is_not_credited_when_it_belongs_to_a_different_person():
    players = [("Ty Johnson", "BUF"), ("Josh Allen", "BUF")]
    sel = lambda t: select_for_game([_doc(text=t)], teams=("BUF", "DEN"), players=players, week=16, as_of=TODAY)
    assert sel("A year ago we built Christmas lineups around games started by Josh Johnson and Max Brosmer, which was grim.\n") == ()
    assert sel("Johnson should see more work if the game script holds up the way the line suggests it will here.\n")[0].mentions == ("Ty Johnson",)
    assert sel("Ty Johnson and the Bills backfield should be fine against that front, in my view of the matchup.\n")


def test_fanduel_only_titles_are_excluded_like_the_circumstance_engine():
    assert not eligible(_doc(title="Cracking FanDuel- Christmas (Week 16)", slug="fd"), week=16, as_of=TODAY)
    assert eligible(_doc(title="DraftKings & FanDuel Expert Survey: Week 16"), week=16, as_of=TODAY)
    assert eligible(_doc(title="Cracking DraftKings- Week 16", slug="dk"), week=16, as_of=TODAY)


def test_eligibility_window_and_other_week_and_non_dfs():
    assert eligible(_doc(), week=16, as_of=TODAY)
    assert not eligible(_doc(date="2026-12-10"), week=16, as_of=TODAY)  # older than the window
    assert not eligible(_doc(date="2026-12-19"), week=16, as_of=TODAY)  # last Saturday's slate: before this week's Tuesday (12-22)
    assert eligible(_doc(date="2026-12-22"), week=16, as_of=TODAY)
    assert not eligible(_doc(date="2026-12-26"), week=16, as_of=TODAY)  # after the run
    assert not eligible(_doc(date=None), week=16, as_of=TODAY)
    assert not eligible(_doc(title="NFL DFS Expert Survey: Week 15", slug="survey-week-15"), week=16, as_of=TODAY)  # last week's piece, inside the window
    assert not eligible(_doc(title="NFL Confidence Pool Rankings Week 16", slug="cp-week-16"), week=16, as_of=TODAY)


def test_caps_per_article_and_total_and_flags_are_carried():
    many = "\n".join(f"Jordan Love is a name in sentence number {i} and this line is long enough to close its own unit properly." for i in range(8))
    one = _select([_doc(text=many, is_gated=True, platform_mixed=True)])
    assert len(one) == 3  # MAX_PER_ARTICLE
    assert all(s.is_gated and s.platform_mixed for s in one)
    docs = [_doc(text=many.replace("sentence number", f"article {i} sentence"), slug=f"a{i}") for i in range(6)]  # identical text across articles is de-duplicated
    assert len(_select(docs)) == 10  # MAX_SNIPPETS


def test_long_unit_is_truncated_around_the_first_mention():
    text = "filler " * 300 + "then Christian Watson is the key piece of the whole Green Bay offense today. " + "more " * 300 + "end.\n"
    s = _select([_doc(text=text)])[0]
    assert "Christian Watson" in s.text and len(s.text) <= 900 + 4 and s.text.startswith("\u2026")


def test_digest_changes_with_new_article_and_not_otherwise():
    a = _select([_doc()])
    assert digest(a) == digest(_select([_doc()]))
    b = _select([_doc(), _doc(slug="x", title="Another take (Week 16)", text="Jordan Love is going to carry this offense through the whole Christmas game, I think.\n")])
    assert digest(a) != digest(b)


def test_render_marks_it_as_opinion_and_flags():
    lines = render_commentary(_select([_doc(is_gated=True, platform_mixed=True)]))
    out = "\n".join(lines)
    assert "OPINIONS" in out and "NOT citeable" in out and "gated: free preview only" in out and "DK+FD mixed" in out
    assert render_commentary(()) == []


def test_rule_13_is_in_the_analyst_prompt_version():
    assert PROMPT_VERSION == "analyst-v9"


def _pool():
    def rec(cid, name, team, pos):
        return {"identity": {"canonical_id": cid, "display_name": name}, "team": team, "position": pos, "salary": 6000, "projection": 15.0}
    return [rec("lv", "Jordan Love", "GB", "QB"), rec("cw", "Caleb Williams", "CHI", "QB")]


def test_packet_carries_commentary_but_it_is_not_citeable_and_moves_the_fingerprint():
    sp = [{"home_team": "CHI", "away_team": "GB", "spread": -2.0}]
    kw = dict(season=2026, week=16, articles_as_of=TODAY)
    with_art = build_evidence_packets(_pool(), sp, None, articles=[_doc()], **kw)["GB@CHI"]
    without = build_evidence_packets(_pool(), sp, None, articles=[], **kw)["GB@CHI"]
    unloaded = build_evidence_packets(_pool(), sp, None, **kw)["GB@CHI"]
    assert with_art.commentary and not without.commentary and not unloaded.commentary
    assert any("no captured article" in g for g in without.data_gaps)
    assert any("not loaded" in g for g in unloaded.data_gaps)
    assert not any(k.startswith("commentary") for k in flatten(with_art)) and packet_keys(with_art) == packet_keys(without) - set()  # same citeable keys
    assert with_art.packet_sha != without.packet_sha
    assert material_fingerprint(with_art) != material_fingerprint(without)
    assert "Third-party commentary" in render_packet(with_art) and "Third-party commentary" not in render_packet(without)
    assert "Jordan Love" in render_article_consensus({"GB@CHI": with_art})
    assert "no captured article commentary" in render_article_consensus({"GB@CHI": without})


# ---- article discovery from the sites' own "this week" pages -----------------------------------------------------------------

def test_rotogrinders_featured_links_keep_nfl_slugs_only_and_dedupe():
    from nfl_dfs.ingestion.rotogrinders_articles import parse_featured_links
    html = """
    <a href="/articles/nfl-dfs-picks-draftkings-fanduel-expert-survey-2026-week-16-christmas-4518882">Survey</a>
    <a href="/articles/nfl-dfs-picks-draftkings-fanduel-expert-survey-2026-week-16-christmas-4518882?x=1">Survey again</a>
    <a href="/articles/world-cup-dfs-simulation-optimal-lineups-tool-draftkings-4204420">World Cup</a>
    <a href="/articles/rotogrinders-interview-andy-meansy53-means-2406703">Interview</a>
    <a href="/columns/nfl-weatheredge-3114160">not an article</a>
    <a href="/articles/vaneks-views-nfl-dfs-picks-draftkings-fanduel-week-16-christmas-slate-2026-4518866"></a>
    """
    got = parse_featured_links(html)
    assert [l.slug for l in got] == [
        "nfl-dfs-picks-draftkings-fanduel-expert-survey-2026-week-16-christmas-4518882",
        "vaneks-views-nfl-dfs-picks-draftkings-fanduel-week-16-christmas-slate-2026-4518866",
    ]
    assert got[0].title == "Survey" and got[1].title == got[1].slug  # no link text -> slug placeholder; the body fetch supplies the real title


def test_footballguys_this_week_links_find_the_two_draftkings_pieces_including_holiday_slugs():
    from nfl_dfs.ingestion.footballguys_articles import THIS_WEEK_CATEGORY_ID, parse_this_week_links
    html = """
    <a href="https://www.footballguys.com/article/2026-cracking-draftkings-week-Christmas">Cracking DFS</a>
    <a href="https://www.footballguys.com/article/2026-cracking-fanduel-week-Christmas">Cracking FD</a>
    <a href="/article/2026-draftkings-gpp-domination-week-16">GPP Domination</a>
    <a href="/article/2026-draftkings-gpp-domination-week-16">dup</a>
    <a href="https://www.footballguys.com/article/2026-the-top-10-week16">Top 10</a>
    """
    got = parse_this_week_links(html)
    assert [l.slug for l in got] == ["2026-cracking-draftkings-week-Christmas", "2026-draftkings-gpp-domination-week-16"]  # no FanDuel, no Top 10
    assert all(l.category_id == THIS_WEEK_CATEGORY_ID for l in got)
