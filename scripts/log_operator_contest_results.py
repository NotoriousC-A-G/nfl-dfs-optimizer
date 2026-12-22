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
WEEK = 15

# (display_name, position_label, team) -- position_label is the DK roster-slot label (FLEX for
# the flex slot, not the player's real position), matching every other writer of this field
# (see `tracking/name_matching.parse_player_token`'s "Name (POS-TEAM)" contract).
OPERATOR_LINEUPS: dict[str, list[tuple[str, str, str]]] = {
    # Week 15 main slate (Sun 12/20), final locked rosters (hand-built; see DK GameCenter).
    "L1": [
        ("Anthony Richardson Sr.", "QB", "IND"),
        ("Chuba Hubbard", "RB", "CAR"),
        ("Sean Tucker", "RB", "TB"),
        ("Harrison Wallace III", "WR", "ARI"),
        ("Tee Higgins", "WR", "CIN"),
        ("Carnell Tate", "WR", "TEN"),
        ("Isaiah Likely", "TE", "NYG"),
        ("Kyren Williams", "FLEX", "LAR"),
        ("Texans", "DST", "HOU"),
    ],
    "L2": [
        ("Jordan Love", "QB", "GB"),
        ("Tyler Allgeier", "RB", "ARI"),
        ("Sean Tucker", "RB", "TB"),
        ("Pat Bryant", "WR", "DEN"),
        ("Ja'Marr Chase", "WR", "CIN"),
        ("Christian Watson", "WR", "GB"),
        ("Kyle Pitts Sr.", "TE", "ATL"),
        ("Brock Bowers", "FLEX", "LV"),
        ("Buccaneers", "DST", "TB"),
    ],
    "L3": [
        ("Shedeur Sanders", "QB", "CLE"),
        ("Raheim Sanders", "RB", "CLE"),
        ("Jonathan Taylor", "RB", "IND"),
        ("KC Concepcion Jr.", "WR", "CLE"),
        ("CeeDee Lamb", "WR", "DAL"),
        ("Malik Nabers", "WR", "NYG"),
        ("Tommy Tremble", "TE", "CAR"),
        ("Konata Mumpfield", "FLEX", "LAR"),
        ("Texans", "DST", "HOU"),
    ],
}

# (lineup_label, contest_name, entries, positions_paid, total_prizes, rank, fpts, winnings), from the DK
# contest-entry-history export + GameCenter screenshots. 22 entries, 8 cashed ($130 on $163 fees). Scores: L1 134.70, L2 169.80, L3 98.32.
# The 3 $750 Singleback entries (155.90/138.28/103.22) were Chris's non-official variants and are deliberately NOT logged here.
CONTEST_RESULTS: list[tuple[str, str, int, int, float, int, float, float]] = [
    ('L1', 'NFL $125K FAIR CATCH [SINGLE ENTRY]', 12254, 2563, 125000.0, 6017, 134.7, 0.0),
    ('L1', 'NFL $2.5M FANTASY FOOTBALL MILLIONAIRE [$1M TO 1ST]', 117349, 24400, 2500000.0, 52551, 134.7, 0.0),
    ('L2', 'NFL $2.5M FANTASY FOOTBALL MILLIONAIRE [$1M TO 1ST]', 117349, 24400, 2500000.0, 6833, 169.8, 50.0),
    ('L3', 'NFL $2.5M FANTASY FOOTBALL MILLIONAIRE [$1M TO 1ST]', 117349, 24400, 2500000.0, 107479, 98.32, 0.0),
    ('L2', 'NFL $10K PYLON [SINGLE ENTRY]', 3963, 1018, 10000.0, 271, 169.8, 6.0),
    ('L1', 'NFL $20K PYLON [SINGLE ENTRY]', 7927, 2011, 20000.0, 3741, 134.7, 0.0),
    ('L1', 'NFL $20K TRIPLE OPTION [3 ENTRY MAX, $5K TO 1ST]', 7927, 1655, 20000.0, 3889, 134.7, 0.0),
    ('L2', 'NFL $20K TRIPLE OPTION [3 ENTRY MAX, $5K TO 1ST]', 7927, 1655, 20000.0, 582, 169.8, 6.0),
    ('L3', 'NFL $20K TRIPLE OPTION [3 ENTRY MAX, $5K TO 1ST]', 7927, 1655, 20000.0, 7379, 98.32, 0.0),
    ('L2', 'NFL $25K HUDDLE [SINGLE ENTRY]', 5945, 1245, 25000.0, 411, 169.8, 15.0),
    ('L1', 'NFL $450K PLAY-ACTION [20 ENTRY MAX]', 178359, 46370, 450000.0, 73647, 134.7, 0.0),
    ('L2', 'NFL $450K PLAY-ACTION [20 ENTRY MAX]', 178359, 46370, 450000.0, 9328, 169.8, 8.0),
    ('L3', 'NFL $450K PLAY-ACTION [20 ENTRY MAX]', 178359, 46370, 450000.0, 160092, 98.32, 0.0),
    ('L1', 'NFL $500K FLEA FLICKER [$100K TO 1ST]', 118906, 25250, 500000.0, 52428, 134.7, 0.0),
    ('L2', 'NFL $500K FLEA FLICKER [$100K TO 1ST]', 118906, 25250, 500000.0, 6797, 169.8, 12.0),
    ('L3', 'NFL $500K FLEA FLICKER [$100K TO 1ST]', 118906, 25250, 500000.0, 108380, 98.32, 0.0),
    ('L2', 'NFL $50K FAIR CATCH [SINGLE ENTRY]', 4901, 1046, 50000.0, 312, 169.8, 30.0),
    ('L3', 'NFL $50K FAIR CATCH [SINGLE ENTRY]', 4901, 1046, 50000.0, 4592, 98.32, 0.0),
    ('L1', 'NFL $60K HUDDLE [SINGLE ENTRY]', 14268, 2870, 60000.0, 6781, 134.7, 0.0),
    ('L1', 'NFL $80K FIRST DOWN [20 ENTRY MAX]', 95124, 25666, 80000.0, 41098, 134.7, 0.0),
    ('L2', 'NFL $80K FIRST DOWN [20 ENTRY MAX]', 95124, 25666, 80000.0, 5431, 169.8, 3.0),
    ('L3', 'NFL $80K FIRST DOWN [20 ENTRY MAX]', 95124, 25666, 80000.0, 86085, 98.32, 0.0),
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
