"""Derive each lineup's primary stack and its pre-game environment (implied totals) from the slate snapshot's
player pool -- so the same function serves build-time logging and a later reconstruction for past weeks.

Primary stack = the team with the most non-DST players, if that is 3 or more. A tie goes to the team the
lineup's QB plays for (the required QB stack), then to the alphabetically first team, so the choice is
deterministic. A lineup with no 3+ player stack is logged with a blank stack team: that is information too.

The analysts' own read of the stacked game comes from that game's thesis in the build artifact: the probability
mass on branches whose `total_shift` (their expected points vs the Vegas total) is above the line, and by 2+ points,
plus their single most likely branch in words. The branch mix is validated to reproduce the line, so these are
relative to the market total, not an absolute forecast. Blank when no thesis exists for the game.

Implied totals come from the pool's `implied_total` (a team's Vegas implied points). The game's total is the
two sides added together; `game_total_rank` ranks it against every game on the slate (1 = highest).
"""

from __future__ import annotations

import re
from collections import Counter

from nfl_dfs.storage.agent_results_store import AgentResultRow
from nfl_dfs.storage.stack_environment_store import StackEnvironment

_TOKEN = re.compile(r"^(.*) \((\w+)-(\w+)\)$")
MIN_STACK = 3


def parse_tokens(players: tuple[str, ...]) -> list[tuple[str, str, str]]:
    """`"Name (POS-TEAM)"` tokens -> (name, position_label, team)."""
    out = []
    for tok in players:
        m = _TOKEN.match(tok)
        if m:
            out.append((m.group(1), m.group(2), m.group(3)))
    return out


def primary_stack_team(players: tuple[str, ...]) -> tuple[str | None, int]:
    parsed = [(n, pos, t) for n, pos, t in parse_tokens(players) if pos != "DST"]
    counts = Counter(t for _, _, t in parsed)
    if not counts:
        return None, 0
    top = max(counts.values())
    if top < MIN_STACK:
        return None, top
    tied = sorted(t for t, c in counts.items() if c == top)
    qb_teams = {t for _, pos, t in parsed if pos == "QB"}
    pick = next((t for t in tied if t in qb_teams), tied[0])
    return pick, top


def slate_environment(player_pool: list[dict]) -> tuple[dict[str, float], dict[str, str]]:
    """({team: implied_total}, {team: opponent}) from the pool, first non-null value per team."""
    implied: dict[str, float] = {}
    opp: dict[str, str] = {}
    for p in player_pool:
        t = p.get("team")
        if not t:
            continue
        if t not in implied and p.get("implied_total") is not None:
            implied[t] = float(p["implied_total"])
        if t not in opp and p.get("opponent_team_this_week"):
            opp[t] = p["opponent_team_this_week"]
    return implied, opp


BIG_UP_POINTS = 2.0  # a branch that moves the game total up by this many points or more counts as a "shootout" branch


def analyst_game_read(theses: dict | None, team: str | None, opp: str | None) -> tuple[float | None, float | None, str | None]:
    """(P(total up), P(total up big), top-branch text) from the thesis of the game `team` plays in; Nones if absent."""
    if not theses or not team or not opp:
        return None, None, None
    thesis = next((t for gid, t in theses.items() if set(gid.split("@")) == {team, opp}), None)
    if not thesis:
        return None, None, None
    branches = [b for b in thesis.get("branches") or [] if not b.get("is_residual")]
    if not branches:
        return None, None, None
    up = sum(b["prob"] for b in branches if b.get("total_shift", 0.0) > 0)
    big = sum(b["prob"] for b in branches if b.get("total_shift", 0.0) >= BIG_UP_POINTS - 1e-9)
    top = max(branches, key=lambda b: b["prob"])
    return round(up, 4), round(big, 4), f"{top['branch_id']} {top['prob']:.0%}: {top.get('description', '')}"


def build_stack_environment_rows(
    rows: list[AgentResultRow], player_pool: list[dict], *, source: str, theses: dict | None = None
) -> list[StackEnvironment]:
    implied, opp = slate_environment(player_pool)
    totals = sorted(
        {frozenset((t, o)): implied[t] + implied[o] for t, o in opp.items() if t in implied and o in implied}.values(), reverse=True
    )
    out = []
    for r in rows:
        team, size = primary_stack_team(r.players)
        o = opp.get(team) if team else None
        st = implied.get(team) if team else None
        ot = implied.get(o) if o else None
        gt = round(st + ot, 2) if st is not None and ot is not None else None
        rank = (1 + sum(1 for x in totals if x > gt + 1e-9)) if gt is not None else None
        up, big, top = analyst_game_read(theses, team, o)
        out.append(StackEnvironment(r.season, r.week, r.agent_id, r.strategy_name, team, size, o, st, ot, gt, rank, len(totals), source, up, big, top))
    return out
