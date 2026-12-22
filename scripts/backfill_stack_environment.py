"""One-off/repeatable: reconstruct `stack_environment.csv` for past weeks from what was saved at the time -- each week's
`agent_results.csv` lineups, that week's latest slate snapshot (Vegas implied totals) and latest build artifact (the
analysts' theses). Rows are marked source="reconstructed"; build-time rows (written by `build_pool_lineups.py`) always
win, and the file is idempotent, so re-running is safe. Weeks with no slate snapshot are skipped.

The snapshot is the LAST one saved that week (the Sunday re-run), so its lines are the closing-ish ones, not necessarily
those in force when a Saturday build ran. That is the honest limit of a reconstruction and why `source` exists.

    PYTHONPATH=. .venv/bin/python scripts/backfill_stack_environment.py
"""

from __future__ import annotations

from nfl_dfs.storage.agent_results_store import read_agent_results
from nfl_dfs.storage.build_artifact_store import load_latest_build_artifact
from nfl_dfs.storage.slate_snapshot_store import load_latest_slate_snapshot
from nfl_dfs.storage.stack_environment_store import save_stack_environments
from nfl_dfs.tracking.stack_environment import build_stack_environment_rows

SEASON = 2026


def main() -> None:
    rows = [r for r in read_agent_results() if r.season == SEASON]
    for week in sorted({r.week for r in rows}):
        snapshot = load_latest_slate_snapshot(SEASON, week)
        if snapshot is None:
            print(f"week {week}: no slate snapshot -- skipped")
            continue
        artifact = load_latest_build_artifact(SEASON, week)
        env = build_stack_environment_rows(
            [r for r in rows if r.week == week], snapshot["player_pool"], source="reconstructed", theses=(artifact or {}).get("theses")
        )
        save_stack_environments(env)
        stacked = sum(1 for e in env if e.stack_team)
        print(f"week {week}: {len(env)} lineup(s), {stacked} with a 3+ player stack, analyst read for {sum(1 for e in env if e.analyst_p_total_up is not None)}")


if __name__ == "__main__":
    main()
