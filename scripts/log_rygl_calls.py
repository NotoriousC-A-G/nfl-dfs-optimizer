"""Log the red/yellow/green call ledger for one week (see `tracking/rygl_ledger.py` for what it is and why).

Analyst calls are derived from the week's saved build artifact + slate snapshot -- no hand entry. Operator
calls (Chris's own) are the OPERATOR_CALLS list below, same hand-maintained convention as
`scripts/log_operator_contest_results.py`. Append-only, first call wins, so it is safe to re-run; run it
BEFORE the games (right after the Sunday-morning build) so the ledger is genuinely prospective.

    PYTHONPATH=. .venv/bin/python scripts/log_rygl_calls.py            # WEEK below
    PYTHONPATH=. .venv/bin/python scripts/log_rygl_calls.py --backfill # every week that has a build artifact (retrospective: tag it as such when reading results)

SEASON/WEEK must be kept current by hand, like every other live script here.
"""

from __future__ import annotations

import json
import sys

from nfl_dfs.storage.build_artifact_store import DEFAULT_DIR
from nfl_dfs.storage.slate_snapshot_store import load_latest_slate_snapshot
from nfl_dfs.tracking.rygl_ledger import LedgerCall, derive_analyst_calls, pick_final_artifact, save_calls

SEASON = 2026
WEEK = 13

# (name, team, color, one-line thesis) -- Chris's own calls, matched to the snapshot pool by (name, team).
# color is "green" | "red" | "yellow". Leave empty if you made no hand calls this week.
OPERATOR_CALLS: list[tuple[str, str, str, str]] = []


def _artifact_for(season: int, week: int) -> dict | None:
    files = sorted(DEFAULT_DIR.glob(f"{season}-{week:02d}_*.json"))
    return pick_final_artifact(json.loads(f.read_text()) for f in files)


def _log_week(season: int, week: int) -> None:
    artifact = _artifact_for(season, week)
    snapshot = load_latest_slate_snapshot(season, week)
    if artifact is None or snapshot is None:
        print(f"week {week}: no clean build artifact and/or slate snapshot -- skipped")
        return
    pool = snapshot["player_pool"]
    calls = derive_analyst_calls(artifact, pool)

    by_key = {(r["identity"]["display_name"], r["team"]): r for r in pool}
    for name, team, color, thesis in OPERATOR_CALLS if (season, week) == (SEASON, WEEK) else []:
        row = by_key.get((name, team))
        if row is None:
            raise ValueError(f"operator call: no pool match for {name} ({team})")
        if color not in ("green", "yellow", "red"):
            raise ValueError(f"operator call for {name}: color must be green/yellow/red, got {color!r}")
        calls.append(
            LedgerCall(season, week, "operator", row["identity"]["canonical_id"], name, team, row["position"], color, None, None, row.get("projection"), "", thesis)
        )

    written = save_calls(calls)
    by_color: dict[str, int] = {}
    for c in written:
        by_color[c.color] = by_color.get(c.color, 0) + 1
    print(f"week {week}: {len(calls)} calls derived, {len(written)} newly logged {by_color}")


def main() -> None:
    if "--backfill" in sys.argv:
        weeks = sorted({int(p.name.split("-")[1][:2]) for p in DEFAULT_DIR.glob(f"{SEASON}-*.json")})
        for w in weeks:
            _log_week(SEASON, w)
    else:
        _log_week(SEASON, WEEK)


if __name__ == "__main__":
    main()
