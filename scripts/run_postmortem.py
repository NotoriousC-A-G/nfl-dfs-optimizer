"""Live script: builds and renders one week's real, reusable postmortem -- lineup outcomes (all 6
agents + Chris's own played L1/L2/L3), the real DK contest results, the season-to-date record, the
chalk-proxy comparison, the process grade, player exposure, positional bias, each agent's
stack-thesis-hit review, and ceiling patterns. This is the one real path from week 3 on (unlike
week 2, which had no slate snapshot yet and needed `scripts/reconstruct_week2_postmortem.py`'s
one-off HTML-parsing reconstruction) -- run this same script, unmodified, every week; only
SEASON/WEEK change.

Requires: a real slate snapshot for the target week (`storage/slate_snapshot_store.py`, written
automatically by `live_integration_check_dashboard.py`'s own live run), real settled data for the
week's games (nflverse), and -- for the contest-results/season-record sections -- that week's
operator rows already logged via `scripts/log_operator_contest_results.py`. Missing either of the
latter two just renders those sections empty; it doesn't block the rest of the page.

**Also backfills `agent_results.csv`'s `total_dk_score`/`lineup_rank` for this week before reading
season records** (the same join `scripts/collect_agent_results.py` does standalone) -- caught live
on week 3: `tracking/postmortem/replay.py` computes each lineup's real actual total ITSELF, live,
every run, but never writes it back to the CSV (`log_operator_contest_results.py` forward-logs
`total_dk_score` as blank on purpose, "join later"). `season_record.py` reads that CSV column
directly, not `replay.py`'s output -- so without this backfill, a week's season record silently
stays blind to that week's own real scores forever (this week's own `best_week`/`worst_week`/
`avg_delta` all only reflected week 2 until this was added). Running `collect_agent_results.py`
separately is no longer required; this script does it every time, so the CSV can't drift stale.

Run by hand once a week's games are done (NOT part of pytest -- hits live nflverse data):
    PYTHONPATH=. .venv/bin/python scripts/run_postmortem.py

SEASON/WEEK below must be kept current by hand, same convention as every other live script in
this project.
"""

from __future__ import annotations

import warnings

import nfl_data_py as nfl

from nfl_dfs.ingestion.offense_actual_scoring import fetch_weekly_player_stats
from nfl_dfs.storage.agent_results_store import read_agent_results, save_agent_results
from nfl_dfs.storage.build_artifact_store import load_latest_build_artifact
from nfl_dfs.storage.contest_results_store import read_contest_results
from nfl_dfs.storage.slate_snapshot_store import load_latest_slate_snapshot
from nfl_dfs.tracking.agent_results_collector import score_and_backfill_agent_results
from nfl_dfs.tracking.redesign_agent_log import build_chalk_anchor_row, build_redesign_agent_rows
from nfl_dfs.tracking.postmortem.actual_points import actual_points_by_canonical_id
from nfl_dfs.tracking.postmortem.redesign_outcomes import score_redesign_lineups
from nfl_dfs.tracking.postmortem.replay import run_postmortem
from nfl_dfs.tracking.postmortem_renderer import render_postmortem_html
from nfl_dfs.tracking.season_record import compute_season_records
from nfl_dfs.storage.stack_environment_store import save_stack_environments
from nfl_dfs.tracking.stack_environment import build_stack_environment_rows
from nfl_dfs.build.evidence.metrics import team_game_metrics
from nfl_dfs.tracking.learning import assemble as assemble_learning, read_adjustments
from nfl_dfs.ingestion.nflverse_schedule import import_schedules
from nfl_dfs.tracking.weather_log import read_log as read_weather_log, season_checks

SEASON = 2026
WEEK = 16

OUTPUT_PATH = "dashboard_output/postmortem.html"


def main() -> None:
    print(f"Fetching real settled data for season={SEASON}...")
    with warnings.catch_warnings(record=True):
        warnings.simplefilter("always")
        weekly = fetch_weekly_player_stats(SEASON)
        pbp = nfl.import_pbp_data([SEASON], include_participation=False)

    artifact = load_latest_build_artifact(SEASON, WEEK)
    report = run_postmortem(SEASON, WEEK, weekly=weekly, pbp=pbp, build_artifact=artifact)
    if report is None:
        print(f"No slate snapshot found for season={SEASON} week={WEEK} -- run live_integration_check_dashboard.py first.")
        return

    scored = sum(1 for lo in report.lineup_outcomes if lo.actual_total is not None)
    print(f"Scored {scored}/{len(report.lineup_outcomes)} lineup(s).")
    if report.process_grade:
        print(f"Process grade: {report.process_grade.letter} ({report.process_grade.summary})")
    if report.chalk_comparison and not report.chalk_comparison.infeasible:
        print(f"Chalk comparison: our best {report.chalk_comparison.our_actual}, chalk {report.chalk_comparison.chalk_actual}")
    elif report.chalk_comparison:
        print(f"Chalk comparison unavailable: {report.chalk_comparison.reason}")

    # Start (idempotently) tracking the redesign pool agents from the week they first ran, before the
    # backfill below scores every logged row for this week.
    snapshot_for_log = load_latest_slate_snapshot(SEASON, WEEK)
    if artifact is not None and snapshot_for_log is not None:
        new_rows = build_redesign_agent_rows(artifact, snapshot_for_log["player_pool"], SEASON, WEEK)
        save_agent_results(new_rows)
        print(f"Logged {len(new_rows)} redesign agent row(s) to agent_results.csv (idempotent).")
    if snapshot_for_log is not None:
        chalk_anchor_row = build_chalk_anchor_row(snapshot_for_log, SEASON, WEEK)
        if chalk_anchor_row is not None:
            save_agent_results([chalk_anchor_row])
            print("Logged Chalk Anchor to agent_results.csv (idempotent).")

    if snapshot_for_log is not None:  # idempotent safety net: build-time rows already logged are never overwritten
        week_rows = [x for x in read_agent_results() if x.season == SEASON and x.week == WEEK]
        save_stack_environments(build_stack_environment_rows(week_rows, snapshot_for_log["player_pool"], source="reconstructed", theses=(artifact or {}).get("theses")))
        print(f"Checked stack_environment.csv for {len(week_rows)} lineup(s) (idempotent).")

    backfill = score_and_backfill_agent_results(SEASON, WEEK, weekly=weekly, pbp=pbp)
    backfilled_count = sum(1 for r in backfill.scored if r.total_dk_score is not None)
    print(f"Backfilled agent_results.csv: {backfilled_count}/{len(backfill.scored)} row(s) scored for season={SEASON} week={WEEK}.")
    for agent_id, strategy_name, missing in backfill.unresolved:
        print(f"  UNRESOLVED {agent_id}/{strategy_name}: could not match {list(missing)}")

    contest_results = tuple(read_contest_results(season=SEASON, week=WEEK))
    season_records = tuple(compute_season_records(SEASON))
    print(f"{len(contest_results)} real contest entries this week; {len(season_records)} season-to-date records.")

    redesign_outcomes: tuple = ()
    snapshot = load_latest_slate_snapshot(SEASON, WEEK)
    if artifact is not None and snapshot is not None:
        pool = snapshot["player_pool"]
        actual_by_id = actual_points_by_canonical_id(pool, season=SEASON, week=WEEK, weekly=weekly, pbp=pbp)
        redesign_outcomes = tuple(score_redesign_lineups(artifact, pool, actual_by_id))
        print(f"{len(redesign_outcomes)} redesign pipeline lineup(s) graded.")
    else:
        print("No redesign build artifact for this week -- skipping the redesign section.")

    # The learning loop: every pre-game read this season graded against play-by-play and settled points, plus the log of
    # adjustments we made because of what earlier postmortems showed (data/agent-performance/adjustments_log.csv).
    learning = assemble_learning(SEASON, weekly=weekly, pbp=pbp, team_game_table=team_game_metrics(pbp))
    lineup_avgs: dict[int, float] = {}
    agent_rows = [r for r in read_agent_results() if r.season == SEASON and r.agent_id == "operator" and r.total_dk_score is not None and not str(r.strategy_name).startswith(("TG", "XM"))]
    for wk in sorted({r.week for r in agent_rows}):
        scores = [r.total_dk_score for r in agent_rows if r.week == wk]
        lineup_avgs[wk] = sum(scores) / len(scores)
    wx_checks, wx_baseline = season_checks(SEASON, pbp, import_schedules([SEASON]))
    print(f"Weather log: {len(read_weather_log(season=SEASON))} forecast row(s); {len(wx_checks)} game(s) scored.")
    print(f"Learning loop: {len(learning.scored_calls)} scored calls, {sum(len(v) for v in learning.reads_by_week.values())} game reads over weeks {sorted(learning.reads_by_week)}.")

    html_out = render_postmortem_html(
        report, contest_results=contest_results, season_records=season_records, redesign_outcomes=redesign_outcomes,
        learning=learning, adjustments=tuple(read_adjustments()), lineup_avgs=lineup_avgs,
        weather_checks=tuple(wx_checks), weather_baseline=wx_baseline, weather_logged_weeks=len({c.forecast.week for c in wx_checks if c.forecast}),
    )
    with open(OUTPUT_PATH, "w") as f:
        f.write(html_out)
    print(f"Wrote {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
