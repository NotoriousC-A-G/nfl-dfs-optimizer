"""The learning loop behind the postmortem: grade every pre-game read we made this season, and keep a log of
the adjustments we made because of what the grades showed, so each change can be judged by the weeks that follow it.

Two inputs the postmortem page can't derive from one week's snapshot:
  * the season so far -- every saved build artifact's analyst questions resolved against play-by-play
    (`tracking/game_reads.py`) and every logged red/yellow/green call scored against settled points
    (`tracking/rygl_ledger.py`);
  * `data/agent-performance/adjustments_log.csv` -- one row per change (finding -> change -> what to watch), with the
    first week it was live. The postmortem prints each change next to the weekly diagnostics so before/after is visible.
"""

from __future__ import annotations

import csv
import json
from dataclasses import dataclass
from pathlib import Path

import pandas as pd

from nfl_dfs.storage.build_artifact_store import DEFAULT_DIR
from nfl_dfs.storage.slate_snapshot_store import load_latest_slate_snapshot
from nfl_dfs.tracking.game_reads import GameRead, question_calibration, resolve_game_reads
from nfl_dfs.tracking.postmortem.actual_points import actual_points_by_canonical_id
from nfl_dfs.tracking.rygl_ledger import ScoredCall, pick_final_artifact, rank_by_position, read_ledger, score_calls

ADJUSTMENTS_PATH = Path(__file__).resolve().parents[3] / "data" / "agent-performance" / "adjustments_log.csv"


@dataclass(frozen=True)
class Adjustment:
    date: str
    effective_week: int
    finding: str
    change: str
    ref: str
    watch: str


def read_adjustments(path: Path | None = None) -> list[Adjustment]:
    path = path or ADJUSTMENTS_PATH
    if not path.exists():
        return []
    with open(path, newline="") as f:
        return [Adjustment(r["date"], int(r["effective_week"]), r["finding"], r["change"], r["ref"], r["watch"]) for r in csv.DictReader(f)]


@dataclass(frozen=True)
class LearningInputs:
    scored_calls: tuple[ScoredCall, ...]
    reads_by_week: dict[int, list[GameRead]]
    calibration: tuple[dict, ...]


def _final_artifacts(season: int, base_dir: Path | None = None) -> dict[int, dict]:
    root = base_dir or DEFAULT_DIR
    by_week: dict[int, list[dict]] = {}
    for f in sorted(root.glob(f"{season}-*.json")) if root.exists() else []:
        a = json.loads(f.read_text())
        by_week.setdefault(a["week"], []).append(a)
    return {w: art for w, v in by_week.items() if (art := pick_final_artifact(v)) is not None}


def weather_text_by_home(pbp: pd.DataFrame, week: int) -> dict[str, str]:
    """Home team -> the play-by-play weather string for that game ('Rain Temp: 52 F, Humidity: 78%, Wind: SE 21 mph')."""
    if "weather" not in pbp.columns:
        return {}
    g = pbp[(pbp["week"] == week) & pbp["weather"].notna()].groupby("home_team")["weather"].first()
    return {str(k): str(v) for k, v in g.items()}


def assemble(season: int, *, weekly: pd.DataFrame, pbp: pd.DataFrame, team_game_table: pd.DataFrame, base_dir: Path | None = None) -> LearningInputs:
    artifacts = _final_artifacts(season, base_dir)
    reads: dict[int, list[GameRead]] = {}
    for week, art in sorted(artifacts.items()):
        reads[week] = resolve_game_reads(art, team_game_table, week=week, weather_text_by_home=weather_text_by_home(pbp, week))

    calls = read_ledger(season=season)
    actual: dict[int, dict[str, float]] = {}
    ranks: dict[tuple[int, str], dict[str, int]] = {}
    for week in sorted({c.week for c in calls}):
        snap = load_latest_slate_snapshot(season, week)
        if snap is None:
            continue
        actual[week] = actual_points_by_canonical_id(snap["player_pool"], season=season, week=week, weekly=weekly, pbp=pbp)
        for pos, m in rank_by_position(actual[week], snap["player_pool"]).items():
            ranks[(week, pos)] = m
    scored, _missing = score_calls(calls, actual, ranks)
    return LearningInputs(tuple(scored), reads, tuple(question_calibration(reads)))
