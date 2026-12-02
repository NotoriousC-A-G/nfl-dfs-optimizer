"""Red/yellow/green call ledger: a prospective, append-only record of *who we expected to beat or miss
their projection, and why*, scored against what actually happened.

Why this exists (Chris, 2026-12-02): projections are what every DFS player sees and are built mostly
from past performance; the edge has to come from game script and the specific offense-vs-defense
matchup. A retrospective test of the flat snapshot features (spread, pace, PROE, weather, PFF
coverage grades, defense-vs-position) found nothing out of sample, so rather than guess at a new
projection formula we log the judgment calls we already make -- and grade them. Over a few weeks
this answers "do the script/matchup calls add anything beyond the projection?" with real data.

Two sources of calls share one schema:
  * ``analyst`` -- derived mechanically from the saved build artifact (``storage/build_artifact_store``):
    every game analyst writes scenario branches with probabilities and a per-player ``mean_mult`` /
    ``q90_mult`` (a multiplier on the vendor projection inside that scenario). A player's expected
    multiplier is the probability-weighted mean over branches (absent from a branch = 1.0, i.e. the
    scenario says nothing about them). The call colour is that expected multiplier read against
    ``GREEN_AT`` / ``RED_AT``. These are *labels for review*, not gates -- nothing in the build
    consumes them, and the thresholds are plain constants meant to be tuned from the ledger itself.
  * ``operator`` -- Chris's own hand calls, entered the same way as every other hand-logged input.

Append-only and first-call-wins, idempotent on ``(season, week, source, canonical_id)``: re-logging
after the games can never rewrite a call, so the ledger stays an honest prospective record.
"""

from __future__ import annotations

import csv
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

_REPO_ROOT = Path(__file__).resolve().parents[3]
LEDGER_DIR = _REPO_ROOT / "data" / "agent-performance"
LEDGER_PATH = LEDGER_DIR / "rygl_ledger.csv"

# Colour thresholds on the probability-weighted projection multiplier. Guidance, not gates: they only
# label calls for review and are meant to be revisited once the ledger has enough weeks behind it.
GREEN_AT = 1.06
RED_AT = 0.94

FIELDNAMES = [
    "season",
    "week",
    "source",  # "analyst" | "operator"
    "canonical_id",
    "name",
    "team",
    "position",
    "color",  # "green" | "yellow" | "red"
    "expected_mult",  # analyst: prob-weighted mean_mult; operator: blank unless given
    "q90_mult",  # analyst: prob-weighted q90_mult
    "vendor_proj",  # the projection the call is relative to, at log time
    "game_id",
    "rationale",
]


@dataclass(frozen=True)
class LedgerCall:
    season: int
    week: int
    source: str
    canonical_id: str
    name: str
    team: str
    position: str
    color: str
    expected_mult: float | None
    q90_mult: float | None
    vendor_proj: float | None
    game_id: str
    rationale: str

    @property
    def key(self) -> tuple:
        return (self.season, self.week, self.source, self.canonical_id)


def color_for(expected_mult: float) -> str:
    if expected_mult >= GREEN_AT:
        return "green"
    if expected_mult <= RED_AT:
        return "red"
    return "yellow"


def pick_final_artifact(artifacts: Iterable[dict]) -> dict | None:
    """The artifact to log from for one week: only clean runs (exit_code 0), and among those the
    one with the most game theses (a Thanksgiving-only run has 3, the main slate 9-12), latest last."""
    ok = [a for a in artifacts if a.get("exit_code") == 0 and a.get("theses")]
    if not ok:
        return None
    return max(ok, key=lambda a: (len(a["theses"]), a.get("created_at", "")))


def derive_analyst_calls(artifact: dict, player_pool: list[dict]) -> list[LedgerCall]:
    """One call per player any analyst's branches mention. ``player_pool`` is the snapshot pool, used
    for names/teams/positions and the projection the multiplier is relative to."""
    pool = {(r.get("identity") or {}).get("canonical_id"): r for r in player_pool}
    season, week = artifact["season"], artifact["week"]
    calls: list[LedgerCall] = []
    for game_id, thesis in (artifact.get("theses") or {}).items():
        branches = thesis.get("branches") or []
        total_p = sum(b.get("prob", 0.0) for b in branches) or 1.0
        mentioned: dict[str, list[tuple[float, dict]]] = {}
        for b in branches:
            for po in b.get("player_outcomes") or []:
                mentioned.setdefault(po["canonical_id"], []).append((b.get("prob", 0.0) / total_p, po))
        for cid, hits in mentioned.items():
            row = pool.get(cid)
            if row is None:
                continue
            p_in = sum(p for p, _ in hits)
            exp_mult = sum(p * po["mean_mult"] for p, po in hits) + (1.0 - p_in)  # absent from a branch = 1.0
            q90 = sum(p * po["q90_mult"] for p, po in hits) + (1.0 - p_in)
            # rationale: the reason attached to the scenario that moves this player furthest from 1.0, probability-weighted
            _, lead = max(hits, key=lambda h: h[0] * abs(h[1]["mean_mult"] - 1.0))
            calls.append(
                LedgerCall(
                    season=season,
                    week=week,
                    source="analyst",
                    canonical_id=cid,
                    name=row["identity"]["display_name"],
                    team=row["team"],
                    position=row["position"],
                    color=color_for(exp_mult),
                    expected_mult=round(exp_mult, 4),
                    q90_mult=round(q90, 4),
                    vendor_proj=row.get("projection"),
                    game_id=game_id,
                    rationale=(lead.get("reason") or "").strip(),
                )
            )
    return calls


def _to_row(c: LedgerCall) -> dict[str, str]:
    def f(x):
        return "" if x is None else str(x)

    return {
        "season": str(c.season),
        "week": str(c.week),
        "source": c.source,
        "canonical_id": c.canonical_id,
        "name": c.name,
        "team": c.team,
        "position": c.position,
        "color": c.color,
        "expected_mult": f(c.expected_mult),
        "q90_mult": f(c.q90_mult),
        "vendor_proj": f(c.vendor_proj),
        "game_id": c.game_id,
        "rationale": c.rationale,
    }


def _from_row(r: dict[str, str]) -> LedgerCall:
    def num(x):
        return float(x) if x not in ("", None) else None

    return LedgerCall(
        season=int(r["season"]),
        week=int(r["week"]),
        source=r["source"],
        canonical_id=r["canonical_id"],
        name=r["name"],
        team=r["team"],
        position=r["position"],
        color=r["color"],
        expected_mult=num(r["expected_mult"]),
        q90_mult=num(r["q90_mult"]),
        vendor_proj=num(r["vendor_proj"]),
        game_id=r["game_id"],
        rationale=r["rationale"],
    )


def read_ledger(*, path: Path | None = None, season: int | None = None, week: int | None = None) -> list[LedgerCall]:
    path = path or LEDGER_PATH
    if not path.exists():
        return []
    with open(path, newline="") as f:
        calls = [_from_row(r) for r in csv.DictReader(f)]
    return [c for c in calls if (season is None or c.season == season) and (week is None or c.week == week)]


def save_calls(calls: Iterable[LedgerCall], *, path: Path | None = None) -> list[LedgerCall]:
    """Append calls whose key isn't already on file (first call wins). Returns what was written."""
    path = path or LEDGER_PATH
    existing = {c.key for c in read_ledger(path=path)}
    new: list[LedgerCall] = []
    for c in calls:
        if c.key in existing:
            continue
        existing.add(c.key)
        new.append(c)
    if not new:
        return []
    path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not path.exists() or path.stat().st_size == 0
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if write_header:
            w.writeheader()
        for c in new:
            w.writerow(_to_row(c))
        f.flush()
        os.fsync(f.fileno())
    return new


# ---- scoring -------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ScoredCall:
    call: LedgerCall
    actual: float
    proj: float
    ratio: float  # actual / proj
    err: float  # actual - proj
    top5: bool  # finished top 5 at its position among scored players that week
    beat_q90: bool  # actual >= the analyst's own q90 multiplier x projection (the "ceiling" the call named)


def score_calls(
    calls: Iterable[LedgerCall], actual_by_id_by_week: dict[int, dict[str, float]], position_ranks: dict[tuple[int, str], dict[str, int]] | None = None
) -> tuple[list[ScoredCall], int]:
    """Join calls to settled points. Returns (scored, n_without_result). A player with no settled score
    (inactive/unmatched) is *not* scored as zero -- same 'absence, not zero' rule as the rest of the repo."""
    scored: list[ScoredCall] = []
    missing = 0
    for c in calls:
        act = (actual_by_id_by_week.get(c.week) or {}).get(c.canonical_id)
        if act is None or not c.vendor_proj or c.vendor_proj <= 0:
            missing += 1
            continue
        rank = ((position_ranks or {}).get((c.week, c.position)) or {}).get(c.canonical_id)
        scored.append(
            ScoredCall(
                call=c,
                actual=act,
                proj=c.vendor_proj,
                ratio=act / c.vendor_proj,
                err=act - c.vendor_proj,
                top5=rank is not None and rank <= 5,
                beat_q90=c.q90_mult is not None and act >= c.q90_mult * c.vendor_proj,
            )
        )
    return scored, missing


def rank_by_position(actual_by_id: dict[str, float], pool: list[dict]) -> dict[str, dict[str, int]]:
    """{position: {canonical_id: rank}} among *scored* players one week, 1 = best."""
    by_pos: dict[str, list[tuple[str, float]]] = {}
    pos_of = {(r.get("identity") or {}).get("canonical_id"): r.get("position") for r in pool}
    for cid, pts in actual_by_id.items():
        pos = pos_of.get(cid)
        if pos:
            by_pos.setdefault(pos, []).append((cid, pts))
    out: dict[str, dict[str, int]] = {}
    for pos, rows in by_pos.items():
        rows.sort(key=lambda x: -x[1])
        out[pos] = {cid: i + 1 for i, (cid, _) in enumerate(rows)}
    return out


def summarize(scored: list[ScoredCall], key=lambda s: s.call.color) -> list[dict]:
    groups: dict[str, list[ScoredCall]] = {}
    for s in scored:
        groups.setdefault(key(s), []).append(s)
    rows = []
    for k, g in groups.items():
        n = len(g)
        rows.append(
            {
                "group": k,
                "n": n,
                "mean_proj": sum(s.proj for s in g) / n,
                "mean_actual": sum(s.actual for s in g) / n,
                "mean_err": sum(s.err for s in g) / n,
                "mean_ratio": sum(s.ratio for s in g) / n,
                "top5_rate": sum(s.top5 for s in g) / n,
                "beat_q90_rate": sum(s.beat_q90 for s in g) / n,
                "mean_expected_mult": (sum(s.call.expected_mult for s in g if s.call.expected_mult is not None) / max(1, sum(1 for s in g if s.call.expected_mult is not None))),
            }
        )
    return sorted(rows, key=lambda r: str(r["group"]))
