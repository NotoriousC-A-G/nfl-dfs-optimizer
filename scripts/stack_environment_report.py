"""Does an agent pick the higher-total game BEFORE kickoff, or does it just win when its shootout happens to hit?

Joins `stack_environment.csv` (forecast side, logged at build time) to `agent_results.csv` scores and the nflverse schedule
(what the stacked team and game actually scored). Prints one row per lineup for the chosen agent, then, per agent, how the
pre-game environment relates to the outcome. Small samples: read as a log, not a test.

    PYTHONPATH=. .venv/bin/python scripts/stack_environment_report.py [agent_id]      # default chalk_pivot
"""

from __future__ import annotations

import sys

import pandas as pd

from nfl_dfs.ingestion.nflverse_schedule import import_schedules
from nfl_dfs.storage.agent_results_store import read_agent_results
from nfl_dfs.storage.stack_environment_store import read_stack_environments

SEASON = 2026


def _actuals(sched: pd.DataFrame, week: int, team: str | None) -> tuple[float | None, float | None]:
    if not team:
        return None, None
    g = sched[(sched["week"] == week) & ((sched["home_team"] == team) | (sched["away_team"] == team))]
    if g.empty or pd.isna(g.iloc[0]["home_score"]):
        return None, None
    g = g.iloc[0]
    mine = g["home_score"] if g["home_team"] == team else g["away_score"]
    return float(mine), float(g["home_score"] + g["away_score"])


def main(agent_id: str) -> None:
    sched = import_schedules([SEASON])
    scores = {(r.week, r.agent_id, r.strategy_name): r.total_dk_score for r in read_agent_results() if r.season == SEASON}
    rows = []
    for e in read_stack_environments(season=SEASON):
        mine, total = _actuals(sched, e.week, e.stack_team)
        rows.append({
            "week": e.week, "agent": e.agent_id, "lineup": e.strategy_name, "score": scores.get((e.week, e.agent_id, e.strategy_name)),
            "stack": f"{e.stack_team or '-'}({e.stack_size})", "impl_tot": e.stack_implied_total, "game_tot": e.game_implied_total,
            "game_rank": f"{e.game_total_rank}/{e.n_games}" if e.game_total_rank else "-", "p_up": e.analyst_p_total_up, "p_big": e.analyst_p_total_big_up,
            "act_team_pts": mine, "act_game_tot": total, "src": e.source,
        })
    df = pd.DataFrame(rows).sort_values(["agent", "week", "lineup"])
    if df.empty:
        print("stack_environment.csv is empty -- run scripts/backfill_stack_environment.py first.")
        return
    pd.set_option("display.width", 220)
    print(df[df["agent"] == agent_id].drop(columns="agent").to_string(index=False))
    d = df[df["score"].notna() & df["impl_tot"].notna()]
    print("\nPer agent (lineups with a 3+ stack and a score): n, avg stack implied total, avg game-total rank, corr(implied total, score), corr(analyst p_big, score)")
    for a, g in d.groupby("agent"):
        rk = g["game_rank"].str.split("/").str[0].astype(float).mean()
        c1 = g["impl_tot"].corr(g["score"]) if len(g) > 2 else float("nan")
        c2 = g["p_big"].corr(g["score"]) if g["p_big"].notna().sum() > 2 else float("nan")
        print(f"  {a:18s} n={len(g):2d}  implied {g['impl_tot'].mean():5.1f}  rank {rk:4.1f}  corr(impl,score) {c1:+.2f}  corr(p_big,score) {c2:+.2f}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "chalk_pivot")
