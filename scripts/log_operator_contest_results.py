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
WEEK = 12

# (display_name, position_label, team) -- position_label is the DK roster-slot label (FLEX for
# the flex slot, not the player's real position), matching every other writer of this field
# (see `tracking/name_matching.parse_player_token`'s "Name (POS-TEAM)" contract).
OPERATOR_LINEUPS: dict[str, list[tuple[str, str, str]]] = {
    # Week 12 main slate (Sun 11/29), final locked rosters.
    "L1": [
        ("Joe Burrow", "QB", "CIN"),
        ("Chase Brown", "RB", "CIN"),
        ("Jacory Croskey-Merritt", "RB", "WAS"),
        ("Josh Cameron", "WR", "JAX"),
        ("Ja'Marr Chase", "WR", "CIN"),
        ("Chris Olave", "WR", "NO"),
        ("T.J. Hockenson", "TE", "MIN"),
        ("Antonio Williams", "FLEX", "WAS"),
        ("Patriots", "DST", "NE"),
    ],
    "L2": [
        ("Jayden Daniels", "QB", "WAS"),
        ("Jacory Croskey-Merritt", "RB", "WAS"),
        ("Christian McCaffrey", "RB", "SF"),
        ("Nico Collins", "WR", "HOU"),
        ("Jakobi Meyers", "WR", "JAX"),
        ("Antonio Williams", "WR", "WAS"),
        ("Brenton Strange", "TE", "JAX"),
        ("Trey McBride", "FLEX", "ARI"),
        ("Vikings", "DST", "MIN"),
    ],
    "L3": [
        ("C.J. Stroud", "QB", "HOU"),
        ("Breece Hall", "RB", "NYJ"),
        ("Bijan Robinson", "RB", "ATL"),
        ("Justin Jefferson", "WR", "MIN"),
        ("Nico Collins", "WR", "HOU"),
        ("Josh Cameron", "WR", "JAX"),
        ("Mason Taylor", "TE", "NYJ"),
        ("Omarion Hampton", "FLEX", "LAC"),
        ("Chargers", "DST", "LAC"),
    ],
}

# (lineup_label, contest_name, entries, positions_paid, total_prizes, rank, fpts, winnings), from DK GameCenter
# screenshots. Two min-cashes (L3 First Down $1.50, L3 Play-Action $5). Scores: L1 112.54, L2 128.80, L3 135.44. entry_fee -> backfill script.
CONTEST_RESULTS: list[tuple[str, str, int, int, float, int, float, float]] = [
    ("L2", "NFL $5K PYLON [SINGLE ENTRY]", 1981, 500, 5000.0, 652, 128.80, 0.0),
    ("L2", "NFL $6K HUDDLE [SINGLE ENTRY]", 1426, 300, 6000.0, 505, 128.80, 0.0),
    ("L1", "$500K NFL POCKET CUP QUALIFIER #326", 129601, 950, 1200.0, 80637, 112.54, 0.0),
    ("L2", "$500K NFL POCKET CUP QUALIFIER #326", 129601, 950, 1200.0, 45543, 128.80, 0.0),
    ("L3", "$500K NFL POCKET CUP QUALIFIER #326", 129601, 950, 1200.0, 32987, 135.44, 0.0),
    ("L1", "NFL $125K FAIR CATCH [SINGLE ENTRY]", 12254, 2563, 125000.0, 7299, 112.54, 0.0),
    ("L3", "NFL $50K FAIR CATCH [SINGLE ENTRY]", 4901, 1046, 50000.0, 1150, 135.44, 0.0),
    ("L2", "NFL $50K FAIR CATCH [SINGLE ENTRY]", 4901, 1046, 50000.0, 1651, 128.80, 0.0),
    ("L1", "NFL $60K HUDDLE [SINGLE ENTRY]", 14268, 2870, 60000.0, 8438, 112.54, 0.0),
    ("L1", "NFL $25K PYLON [SINGLE ENTRY]", 9908, 2576, 25000.0, 5981, 112.54, 0.0),
    ("L1", "NFL $500K FLEA FLICKER [$100K TO 1ST]", 118906, 25250, 500000.0, 73376, 112.54, 0.0),
    ("L2", "NFL $500K FLEA FLICKER [$100K TO 1ST]", 118906, 25250, 500000.0, 40804, 128.80, 0.0),
    ("L3", "NFL $500K FLEA FLICKER [$100K TO 1ST]", 118906, 25250, 500000.0, 29172, 135.44, 0.0),
    ("L1", "NFL $100K FIRST DOWN [20 ENTRY MAX]", 118906, 32096, 100000.0, 70869, 112.54, 0.0),
    ("L2", "NFL $100K FIRST DOWN [20 ENTRY MAX]", 118906, 32096, 100000.0, 38585, 128.80, 0.0),
    ("L3", "NFL $100K FIRST DOWN [20 ENTRY MAX]", 118906, 32096, 100000.0, 27567, 135.44, 1.5),
    ("L1", "NFL $2.5M FANTASY FOOTBALL MILLIONAIRE [$1M TO 1ST]", 140853, 30413, 2500000.0, 84714, 112.54, 0.0),
    ("L2", "NFL $2.5M FANTASY FOOTBALL MILLIONAIRE [$1M TO 1ST]", 140853, 30413, 2500000.0, 45985, 128.80, 0.0),
    ("L3", "NFL $2.5M FANTASY FOOTBALL MILLIONAIRE [$1M TO 1ST]", 140853, 30413, 2500000.0, 32609, 135.44, 0.0),
    ("L1", "NFL $500K PLAY-ACTION [20 ENTRY MAX]", 198176, 48591, 500000.0, 115246, 112.54, 0.0),
    ("L2", "NFL $500K PLAY-ACTION [20 ENTRY MAX]", 198176, 48591, 500000.0, 61467, 128.80, 0.0),
    ("L3", "NFL $500K PLAY-ACTION [20 ENTRY MAX]", 198176, 48591, 500000.0, 43280, 135.44, 5.0),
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
