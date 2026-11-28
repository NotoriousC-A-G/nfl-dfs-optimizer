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
WEEK = 11

# (display_name, position_label, team) -- position_label is the DK roster-slot label (FLEX for
# the flex slot, not the player's real position), matching every other writer of this field
# (see `tracking/name_matching.parse_player_token`'s "Name (POS-TEAM)" contract).
OPERATOR_LINEUPS: dict[str, list[tuple[str, str, str]]] = {
    # Week 11 Sunday main (DK draft group 156561, 10 games). Final entered rosters; L1 flex is the late-lock Likely.
    "L1": [
        ("Caleb Williams", "QB", "CHI"),
        ("Omarion Hampton", "RB", "LAC"),
        ("Emmett Johnson", "RB", "KC"),
        ("George Pickens", "WR", "DAL"),
        ("Luther Burden III", "WR", "CHI"),
        ("Jordyn Tyson", "WR", "NO"),
        ("Colston Loveland", "TE", "CHI"),
        ("Isaiah Likely", "FLEX", "NYG"),
        ("Steelers", "DST", "PIT"),
    ],
    "L2": [
        ("Bo Nix", "QB", "DEN"),
        ("James Cook III", "RB", "BUF"),
        ("Emmett Johnson", "RB", "KC"),
        ("Parker Washington", "WR", "JAX"),
        ("Courtland Sutton", "WR", "DEN"),
        ("George Pickens", "WR", "DAL"),
        ("Mark Andrews", "TE", "BAL"),
        ("Jonah Coleman", "FLEX", "DEN"),
        ("Buccaneers", "DST", "TB"),
    ],
    "L3": [
        ("Patrick Mahomes", "QB", "KC"),
        ("Tony Pollard", "RB", "TEN"),
        ("Emmett Johnson", "RB", "KC"),
        ("CeeDee Lamb", "WR", "DAL"),
        ("Rashee Rice", "WR", "KC"),
        ("Elic Ayomanor", "WR", "TEN"),
        ("Dawson Knox", "TE", "BUF"),
        ("D'Andre Swift", "FLEX", "CHI"),
        ("Eagles", "DST", "PHI"),
    ],
}

# (lineup_label, contest_name, entries, positions_paid, total_prizes, rank, fpts, winnings), transcribed from DK
# GameCenter screenshots. Nothing cashed. entry_fee left blank -> backfill_contest_entry_fees.py once the export exists.
CONTEST_RESULTS: list[tuple[str, str, int, int, float, int, float, float]] = [
    ("L3", "$5K Huddle [Single Entry]", 1189, 262, 5000.0, 560, 143.46, 0.0),
    ("L2", "$5K Huddle [Single Entry]", 1189, 262, 5000.0, 497, 146.40, 0.0),
    ("L3", "$50K Fair Catch [Single Entry]", 4901, 1046, 50000.0, 2255, 143.46, 0.0),
    ("L1", "$125K Fair Catch [Single Entry]", 12254, 2563, 125000.0, 11148, 107.44, 0.0),
    ("L2", "$10K Pylon [Single Entry]", 3963, 1018, 10000.0, 1637, 146.40, 0.0),
    ("L1", "$70K Huddle [Single Entry]", 16646, 4000, 70000.0, 14907, 107.44, 0.0),
    ("L2", "$50K Fair Catch [Single Entry]", 4901, 1046, 50000.0, 2014, 146.40, 0.0),
    ("L1", "$10K Daily Dollar [Single Entry]", 11890, 3080, 10000.0, 10504, 107.44, 0.0),
    ("L3", "$2K T-Mobile Lightening Drive Football Takeover", 46628, 250, 2000.0, 14844, 143.46, 0.0),
    ("L1", "$500K Play-Action [20 Entry Max]", 198176, 48591, 500000.0, 172783, 107.44, 0.0),
    ("L2", "$500K Play-Action [20 Entry Max]", 198176, 48591, 500000.0, 65592, 146.40, 0.0),
    ("L3", "$500K Play-Action [20 Entry Max]", 198176, 48591, 500000.0, 73842, 143.46, 0.0),
    ("L2", "$100K First Down [20 Entry Max]", 118906, 32096, 100000.0, 40771, 146.40, 0.0),
    ("L3", "$100K First Down [20 Entry Max]", 118906, 32096, 100000.0, 45737, 143.46, 0.0),
    ("L1", "$100K First Down [20 Entry Max]", 118906, 32096, 100000.0, 104301, 107.44, 0.0),
    ("L1", "$2.5M Fantasy Football Millionaire [$1M to 1st]", 147058, 30413, 2500000.0, 132029, 107.44, 0.0),
    ("L2", "$2.5M Fantasy Football Millionaire [$1M to 1st]", 147058, 30413, 2500000.0, 52838, 146.40, 0.0),
    ("L3", "$2.5M Fantasy Football Millionaire [$1M to 1st]", 147058, 30413, 2500000.0, 59213, 143.46, 0.0),
    ("L2", "$5K Draft Time Matchups presented by Miller Lite", 55584, 1890, 5000.0, 12421, 146.40, 0.0),
    ("L1", "$25K Pylon [Single Entry]", 9908, 2576, 25000.0, 8926, 107.44, 0.0),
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
