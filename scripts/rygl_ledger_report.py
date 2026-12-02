"""Score the red/yellow/green ledger against settled points and print how the calls did.

The question it answers: do our script/matchup calls (analyst scenario branches today, Chris's hand calls
when logged) predict who beats or misses the projection -- and by how much, beyond what the projection
already said? Reads `data/agent-performance/rygl_ledger.csv`; needs live nflverse data (NOT part of pytest).

    PYTHONPATH=. .venv/bin/python scripts/rygl_ledger_report.py
"""

from __future__ import annotations

import warnings

import nfl_data_py as nfl

from nfl_dfs.ingestion.offense_actual_scoring import fetch_weekly_player_stats
from nfl_dfs.storage.slate_snapshot_store import load_latest_slate_snapshot
from nfl_dfs.tracking.postmortem.actual_points import actual_points_by_canonical_id
from nfl_dfs.tracking.rygl_ledger import rank_by_position, read_ledger, score_calls, summarize

SEASON = 2026


def _fmt(rows: list[dict]) -> None:
    print(f"{'group':<14}{'n':>5}{'proj':>7}{'actual':>8}{'err':>7}{'act/proj':>10}{'top5':>7}{'>=q90':>7}{'call_mult':>10}")
    for r in rows:
        print(f"{str(r['group']):<14}{r['n']:>5}{r['mean_proj']:>7.1f}{r['mean_actual']:>8.1f}{r['mean_err']:>7.2f}{r['mean_ratio']:>10.2f}{r['top5_rate']:>7.2f}{r['beat_q90_rate']:>7.2f}{r['mean_expected_mult']:>10.2f}")


def main() -> None:
    calls = read_ledger(season=SEASON)
    if not calls:
        print("ledger is empty -- run scripts/log_rygl_calls.py first")
        return
    weeks = sorted({c.week for c in calls})
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        weekly = fetch_weekly_player_stats(SEASON)
        pbp = nfl.import_pbp_data([SEASON], include_participation=False)
    actual: dict[int, dict[str, float]] = {}
    ranks: dict[tuple[int, str], dict[str, int]] = {}
    for w in weeks:
        snap = load_latest_slate_snapshot(SEASON, w)
        if snap is None:
            continue
        actual[w] = actual_points_by_canonical_id(snap["player_pool"], season=SEASON, week=w, weekly=weekly, pbp=pbp)
        for pos, m in rank_by_position(actual[w], snap["player_pool"]).items():
            ranks[(w, pos)] = m

    scored, missing = score_calls(calls, actual, ranks)
    print(f"{len(calls)} calls over weeks {weeks}; {len(scored)} scored, {missing} without a settled score (inactive/unmatched -- excluded, not zeroed)\n")
    for source in sorted({s.call.source for s in scored}):
        sub = [s for s in scored if s.call.source == source]
        print(f"== {source}: by colour ==")
        _fmt(summarize(sub))
        print(f"\n== {source}: by colour x position ==")
        _fmt(summarize(sub, key=lambda s: f"{s.call.color}/{s.call.position}"))
        print(f"\n== {source}: by week ==")
        _fmt(summarize(sub, key=lambda s: f"wk{s.call.week:02d}"))
        print()
    print("Read it as: green should show higher act/proj, err and top5 than red. If it doesn't, the calls aren't adding beyond the projection yet.")


if __name__ == "__main__":
    main()
