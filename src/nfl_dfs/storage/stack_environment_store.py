"""Pre-game environment of each lineup's primary stack, logged when the lineup is BUILT so it can later be
judged against what happened (the question behind it: does an agent actually pick the higher-total game
before kickoff, or does it just win when its shootout happens to hit?).

One row per `(season, week, agent_id, strategy_name)` -- the same key as `agent_results.csv`, which this file
joins to for the score. Only the forecast side is stored (it can't be recomputed after the lines move); the
actuals (the stack team's real points, the game's real total) come from the nflverse schedule at report time.

Append-only and idempotent on the key, same posture as `agent_results_store.py`: the first value written
wins, so a build-time row is never overwritten by a later post-hoc reconstruction. `source` says which it was.
"""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parents[3]
STACK_ENV_PATH = _REPO_ROOT / "data" / "agent-performance" / "stack_environment.csv"

FIELDNAMES = [
    "season", "week", "agent_id", "strategy_name",
    "stack_team",  # blank when the lineup has no 3+ player stack
    "stack_size", "opp_team",
    "stack_implied_total", "opp_implied_total", "game_implied_total",
    "game_total_rank",  # 1 = highest implied game total on the slate
    "n_games",
    "analyst_p_total_up",  # analysts' own probability the game total lands ABOVE the line (branch mass with total_shift > 0)
    "analyst_p_total_big_up",  # ... and by 2+ points (branch mass with total_shift >= +2): the "shootout" read
    "analyst_top_branch",  # the analysts' single most likely branch: "b2 41%: <description>"
    "source",  # "build" (logged at build time) or "reconstructed" (rebuilt later from that week's saved snapshot)
]


@dataclass(frozen=True)
class StackEnvironment:
    season: int
    week: int
    agent_id: str
    strategy_name: str
    stack_team: str | None
    stack_size: int
    opp_team: str | None
    stack_implied_total: float | None
    opp_implied_total: float | None
    game_implied_total: float | None
    game_total_rank: int | None
    n_games: int
    source: str
    analyst_p_total_up: float | None = None
    analyst_p_total_big_up: float | None = None
    analyst_top_branch: str | None = None


def _key(season, week, agent_id, strategy_name) -> tuple[str, str, str, str]:
    return (str(season), str(week), agent_id, strategy_name)


def _fmt(v) -> str:
    return "" if v is None else str(v)


def read_stack_environments(*, season: int | None = None, week: int | None = None, path: Path | None = None) -> list[StackEnvironment]:
    p = path if path is not None else STACK_ENV_PATH
    if not p.exists():
        return []
    out = []
    with open(p, newline="") as f:
        for d in csv.DictReader(f):
            if season is not None and int(d["season"]) != season:
                continue
            if week is not None and int(d["week"]) != week:
                continue
            fl = lambda k: float(d[k]) if d[k] else None
            out.append(StackEnvironment(
                int(d["season"]), int(d["week"]), d["agent_id"], d["strategy_name"], d["stack_team"] or None, int(d["stack_size"] or 0),
                d["opp_team"] or None, fl("stack_implied_total"), fl("opp_implied_total"), fl("game_implied_total"),
                int(d["game_total_rank"]) if d["game_total_rank"] else None, int(d["n_games"] or 0), d["source"],
                fl("analyst_p_total_up"), fl("analyst_p_total_big_up"), d.get("analyst_top_branch") or None,
            ))
    return out


def save_stack_environments(rows: list[StackEnvironment], *, path: Path | None = None) -> Path | None:
    """Append rows not already present (idempotent on the agent_results key). `None` when `rows` is empty."""
    if not rows:
        return None
    p = path if path is not None else STACK_ENV_PATH
    p.parent.mkdir(parents=True, exist_ok=True)
    have = {_key(r.season, r.week, r.agent_id, r.strategy_name) for r in read_stack_environments(path=p)}
    fresh = [r for r in rows if _key(r.season, r.week, r.agent_id, r.strategy_name) not in have]
    if not fresh:
        return p
    write_header = not p.exists()
    with open(p, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if write_header:
            w.writeheader()
        for r in fresh:
            w.writerow({k: _fmt(getattr(r, k)) for k in FIELDNAMES})
    return p
