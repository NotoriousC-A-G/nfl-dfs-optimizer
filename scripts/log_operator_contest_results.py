"""Forward-logs Chris's own manually-built lineups (L1/L2/L3, or however many are live a given
week) into `agent_results.csv` under `agent_id="operator"`, plus the real DK contest results for
every entry those lineups were played into, into `contest_results.csv`.

This is the manual-entry point the week 3 handoff flagged as missing ("no existing mechanism to
log the outcomes of Chris's own 3 manually-built DK entries"). It exists because DK exposes no
results API -- every row here is transcribed by hand from DK's GameCenter screenshots, same as
week 2's real contest_results.csv rows already on disk.

`proj_total`/`salary` per lineup are computed from the real slate snapshot (`storage/
slate_snapshot_store.py`), not hardcoded -- each ROSTER (which real players, which real DK
salary-slot label) is the one thing transcribed by hand below; everything numeric is looked up.

`total_dk_score` is deliberately left blank here, same "forward log now, join later" split
`agent_results_store.py`'s own docstring establishes -- `tracking/postmortem/replay.py` computes
the real settled actual (and full per-player delta) live, by joining `players` against nflverse,
when `scripts/run_postmortem.py` runs. Nothing here needs to duplicate that join.

Run by hand once a week's rosters/results are known (not part of pytest -- writes real files):
    PYTHONPATH=. .venv/bin/python scripts/log_operator_contest_results.py

Entry fees are not transcribed here: after running this, run `scripts/backfill_contest_entry_fees.py`
against a fresh DK contest-entry-history export to fill `entry_fee` on the new rows.

SEASON/WEEK, OPERATOR_LINEUPS, and CONTEST_RESULTS below must be kept current by hand each week,
same convention as every other live script in this project.
"""

from __future__ import annotations

from nfl_dfs.storage.agent_results_store import AgentResultRow, save_agent_results
from nfl_dfs.storage.contest_results_store import ContestResult, save_contest_results
from nfl_dfs.storage.slate_snapshot_store import load_latest_slate_snapshot

SEASON = 2026
WEEK = 16

# (display_name, position_label, team) -- position_label is the DK roster-slot label (FLEX for
# the flex slot, not the player's real position), matching every other writer of this field
# (see `tracking/name_matching.parse_player_token`'s "Name (POS-TEAM)" contract).
OPERATOR_LINEUPS: dict[str, list[tuple[str, str, str]]] = {
    # Week 16 Sunday main slate (12/27, DG 158533), final locked rosters (hand-built; scores confirmed vs DK).
    "L1": [
        ("Fernando Mendoza", "QB", "LV"),
        ("Chuba Hubbard", "RB", "CAR"),
        ("Sean Tucker", "RB", "TB"),
        ("Quentin Johnston", "WR", "LAC"),
        ("Ja'Kobi Lane", "WR", "BAL"),
        ("Harrison Wallace III", "WR", "ARI"),
        ("Brock Bowers", "TE", "LV"),
        ("Tony Pollard", "FLEX", "TEN"),
        ("Chargers", "DST", "LAC"),
    ],
    "L2": [
        ("Justin Herbert", "QB", "LAC"),
        ("Christian McCaffrey", "RB", "SF"),
        ("Sean Tucker", "RB", "TB"),
        ("Quentin Johnston", "WR", "LAC"),
        ("Tetairoa McMillan", "WR", "CAR"),
        ("Xavier Restrepo", "WR", "TEN"),
        ("George Kittle", "TE", "SF"),
        ("Kyle Pitts Sr.", "FLEX", "ATL"),
        ("49ers", "DST", "SF"),
    ],
    "L3": [
        ("Bryce Young", "QB", "CAR"),
        ("Tyler Allgeier", "RB", "ARI"),
        ("Christian McCaffrey", "RB", "SF"),
        ("Tetairoa McMillan", "WR", "CAR"),
        ("Xavier Restrepo", "WR", "TEN"),
        ("Tre Tucker", "WR", "LV"),
        ("Tommy Tremble", "TE", "CAR"),
        ("Ashton Jeanty", "FLEX", "LV"),
        ("Buccaneers", "DST", "TB"),
    ],
}

# Christmas Day slate (Fri 12/25, DG 158575, 3 games) -- logged as "XM-L1" (same convention as week 12's "TG-L*"),
# priced from the Christmas snapshot, not the Sunday one.
XMAS_SNAPSHOT = "data/snapshots/2026-16_123643.json"
XMAS_LINEUPS: dict[str, list[tuple[str, str, str]]] = {
    "XM-L1": [
        ("Bo Nix", "QB", "DEN"),
        ("James Cook III", "RB", "BUF"),
        ("Kyle Monangai", "RB", "CHI"),
        ("DJ Moore", "WR", "BUF"),
        ("Pat Bryant", "WR", "DEN"),
        ("Savion Williams", "WR", "GB"),
        ("Colby Parkinson", "TE", "LAR"),
        ("Jaxon Smith-Njigba", "FLEX", "SEA"),
        ("Seahawks", "DST", "SEA"),
    ],
}

# (lineup_label, contest_name, entries, positions_paid, total_prizes, rank, fpts, winnings), from the DK
# contest-entry-history export + GameCenter screenshots. Hand entries only: XM-L1 160.14 (5 entries, $82 on $45.50),
# L1 144.54 (7, $88 on $49.50), L2 116.92 (7, $0 on $49.50), L3 111.58 (5, $0 on $41.50). The builder-agent lineups'
# mini-MAX entries (5 Sunday + 6 Christmas, $0.50 each) are tracking-only and NOT logged here.
CONTEST_RESULTS: list[tuple[str, str, int, int, float, int, float, float]] = [
    ('L1', 'NFL $20K PYLON [SINGLE ENTRY]', 7501, 2011, 20000.0, 1023, 144.54, 5.0),
    ('L2', 'NFL $25K HUDDLE [SINGLE ENTRY]', 5945, 1245, 25000.0, 3712, 116.92, 0.0),
    ('L2', 'NFL $50K FAIR CATCH [SINGLE ENTRY]', 4901, 1046, 50000.0, 3068, 116.92, 0.0),
    ('L1', 'NFL $60K HUDDLE [SINGLE ENTRY]', 14133, 2870, 60000.0, 1874, 144.54, 10.0),
    ('L3', 'NFL $125K MINI-MAX [150 ENTRY MAX]', 297265, 65750, 125000.0, 192836, 111.58, 0.0),
    ('L2', 'NFL $125K MINI-MAX [150 ENTRY MAX]', 297265, 65750, 125000.0, 163666, 116.92, 0.0),
    ('L1', 'NFL $125K MINI-MAX [150 ENTRY MAX]', 297265, 65750, 125000.0, 34309, 144.54, 1.0),
    ('L1', 'NFL $125K FAIR CATCH [SINGLE ENTRY]', 12254, 2563, 125000.0, 1668, 144.54, 25.0),
    ('L2', 'NFL $10K PYLON [SINGLE ENTRY]', 3963, 1018, 10000.0, 2477, 116.92, 0.0),
    ('L3', 'NFL $50K FAIR CATCH [SINGLE ENTRY]', 4901, 1046, 50000.0, 3582, 111.58, 0.0),
    ('L3', 'NFL $2.25M FANTASY FOOTBALL MILLIONAIRE [$1M TO 1ST]', 105882, 21250, 2250000.0, 73149, 111.58, 0.0),
    ('L2', 'NFL $2.25M FANTASY FOOTBALL MILLIONAIRE [$1M TO 1ST]', 105882, 21250, 2250000.0, 62938, 116.92, 0.0),
    ('L1', 'NFL $2.25M FANTASY FOOTBALL MILLIONAIRE [$1M TO 1ST]', 105882, 21250, 2250000.0, 12979, 144.54, 40.0),
    ('L3', 'NFL $400K PLAY-ACTION [20 ENTRY MAX]', 157193, 34890, 400000.0, 104525, 111.58, 0.0),
    ('L2', 'NFL $400K PLAY-ACTION [20 ENTRY MAX]', 157193, 34890, 400000.0, 89461, 116.92, 0.0),
    ('L1', 'NFL $400K PLAY-ACTION [20 ENTRY MAX]', 157193, 34890, 400000.0, 18050, 144.54, 5.0),
    ('L3', 'NFL $80K FIRST DOWN [20 ENTRY MAX]', 90214, 25666, 80000.0, 60263, 111.58, 0.0),
    ('L2', 'NFL $80K FIRST DOWN [20 ENTRY MAX]', 90214, 25666, 80000.0, 51456, 116.92, 0.0),
    ('L1', 'NFL $80K FIRST DOWN [20 ENTRY MAX]', 90214, 25666, 80000.0, 10695, 144.54, 2.0),
    ('XM-L1', 'NFL $50K HOLIDAY HUDDLE [SINGLE ENTRY]', 11890, 2495, 50000.0, 1194, 160.14, 10.0),
    ('XM-L1', 'NFL $75K FAIR CATCH [SINGLE ENTRY]', 7352, 1524, 75000.0, 852, 160.14, 25.0),
    ('XM-L1', 'NFL $100K MINI-MAX [150 ENTRY MAX]', 237812, 49940, 100000.0, 17910, 160.14, 1.0),
    ('XM-L1', 'NFL $2.25M MERRY MILLIONAIRE [$1M TO 1ST]', 105882, 21250, 2250000.0, 9027, 160.14, 40.0),
    ('XM-L1', 'NFL $250K SLEIGH-ACTION [20 ENTRY MAX]', 99088, 24253, 250000.0, 8331, 160.14, 6.0),
]


def _build_agent_result_row(strategy_name: str, roster: list[tuple[str, str, str]], pool_by_key: dict) -> AgentResultRow:
    players: list[str] = []
    proj_total = 0.0
    salary_total = 0
    for name, position_label, team in roster:
        key = (name, team)
        pool_row = pool_by_key.get(key)
        if pool_row is None:
            raise ValueError(f"{strategy_name}: no snapshot player_pool match for {name} ({team}) -- check spelling/team")
        proj_total += pool_row["projection"] or 0.0
        salary_total += pool_row["salary"]
        players.append(f"{name} ({position_label}-{team})")

    return AgentResultRow(
        season=SEASON,
        week=WEEK,
        agent_id="operator",
        strategy_name=strategy_name,
        proj_total=round(proj_total, 2),
        salary=salary_total,
        players=tuple(players),
    )


def main() -> None:
    snapshot = load_latest_slate_snapshot(SEASON, WEEK)
    if snapshot is None:
        print(f"No slate snapshot found for season={SEASON} week={WEEK} -- run live_integration_check_dashboard.py first.")
        return

    pool_by_key = {(row["identity"]["display_name"], row["team"]): row for row in snapshot["player_pool"]}

    agent_rows = []
    for strategy_name, roster in OPERATOR_LINEUPS.items():
        row = _build_agent_result_row(strategy_name, roster, pool_by_key)
        agent_rows.append(row)
        print(f"{strategy_name}: proj_total={row.proj_total} salary={row.salary} ({len(row.players)} players)")
        if row.salary > 50000:
            raise ValueError(f"{strategy_name}: salary {row.salary} exceeds the $50,000 cap -- check the roster")

    import json as _json
    from pathlib import Path as _Path

    xmas_snapshot = _json.loads(_Path(XMAS_SNAPSHOT).read_text())
    xmas_pool = {(row["identity"]["display_name"], row["team"]): row for row in xmas_snapshot["player_pool"]}
    for strategy_name, roster in XMAS_LINEUPS.items():
        row = _build_agent_result_row(strategy_name, roster, xmas_pool)
        agent_rows.append(row)
        print(f"{strategy_name}: proj_total={row.proj_total} salary={row.salary} ({len(row.players)} players)")
        if row.salary > 50000:
            raise ValueError(f"{strategy_name}: salary {row.salary} exceeds the $50,000 cap -- check the roster")

    written = save_agent_results(agent_rows)
    print(f"agent_results.csv: {'wrote' if written else 'nothing new to write (already logged)'} -> {written}")

    contest_rows = [
        ContestResult(
            season=SEASON,
            week=WEEK,
            lineup_label=label,
            contest_name=contest_name,
            entries=entries,
            positions_paid=positions_paid,
            total_prizes=total_prizes,
            rank=rank,
            fpts=fpts,
            winnings=winnings,
        )
        for label, contest_name, entries, positions_paid, total_prizes, rank, fpts, winnings in CONTEST_RESULTS
    ]
    written = save_contest_results(contest_rows)
    print(f"contest_results.csv: {'wrote' if written else 'nothing new to write (already logged)'} -> {written}")

    total_winnings = sum(c.winnings for c in contest_rows)
    cashed = sum(1 for c in contest_rows if c.winnings > 0)
    print(f"Real: {len(contest_rows)} entries, {cashed} cashed, ${total_winnings:.2f} total winnings.")


if __name__ == "__main__":
    main()
