"""Bring-back cost diagnostic (guidance only -- never a gate).

Football Guys (Wk 7-13 study, 2026-12): a bring-back (an RB/WR/TE from the team opposing the lineup's QB) is "free correlation" when it costs
no projected points and a poor trade past ~2 points. This module prices it for OUR lineups: for a lineup that holds a bring-back, re-solve the
same variation with bring-backs forbidden and report how many projected points the bring-back costs. Positive = the bring-back lineup projects
lower than its best no-bring-back twin (points sacrificed); zero or negative = free.

Nothing here changes which lineup is built (see ADR note in the build record); it only makes the price visible to Chris at lock time.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from nfl_dfs.optimizer.lineup import Lineup

# (upper bound of points sacrificed, label) -- the article's buckets, in its own words
BUCKETS: tuple[tuple[float, str], ...] = (
    (0.0, "free correlation"),
    (1.0, "acceptable sacrifice"),
    (2.0, "needs a compelling narrative"),
    (3.0, "probably doing more harm than good"),
)
OVER_LABEL = "borderline irrational confidence"


def bring_backs_in(lineup: Lineup, opponent_of: dict[str, str]) -> tuple[str, ...]:
    """Display names of every RB/WR/TE the lineup holds from its own QB's opponent."""
    qb_teams = {p.team for p in lineup.players if p.position == "QB"}
    return tuple(
        p.display_name for p in lineup.players
        if p.position in ("RB", "WR", "TE") and any(opponent_of.get(t) == p.team for t in qb_teams)
    )


def bucket(points_sacrificed: float) -> str:
    for upper, label in BUCKETS:
        if points_sacrificed <= upper:
            return label
    return OVER_LABEL


@dataclass(frozen=True)
class BringBackCost:
    bring_backs: tuple[str, ...]
    projected: float
    alternative_projected: float | None  # best no-bring-back twin under the same pool/constraints; None if there is none
    points_sacrificed: float | None  # alternative - actual (can be negative = the bring-back lineup projects HIGHER)
    label: str
    note: str = ""

    def summary(self) -> str:
        names = ", ".join(self.bring_backs)
        if self.points_sacrificed is None:
            return f"bring-back {names}: no bring-back-free twin exists ({self.note}) -- cost unknown"
        gap = f"{self.points_sacrificed:+.1f} proj pts vs the best no-bring-back twin ({self.alternative_projected:.1f})"
        return f"bring-back {names}: {gap} -> {self.label}"


def price_bring_back(
    lineup: Lineup, opponent_of: dict[str, str], solve_without: Callable[[], Lineup | None],
) -> BringBackCost | None:
    """None when the lineup holds no bring-back. `solve_without` re-solves the same build with every bring-back forbidden and
    returns the lineup (or None / raises if the twin cannot be built)."""
    held = bring_backs_in(lineup, opponent_of)
    if not held:
        return None
    try:
        alt = solve_without()
        note = "" if alt is not None else "solver found no twin"
    except Exception as exc:  # diagnostic only: any failure to build the twin must never break a build
        alt, note = None, str(exc)[:120]
    if alt is None:
        return BringBackCost(held, lineup.total_projected_points, None, None, "unknown", note)
    cost = alt.total_projected_points - lineup.total_projected_points
    return BringBackCost(held, lineup.total_projected_points, alt.total_projected_points, cost, bucket(cost))
