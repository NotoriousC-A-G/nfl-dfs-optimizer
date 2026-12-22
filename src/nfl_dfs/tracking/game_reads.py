"""Grade the game analysts' pre-game reads against what actually happened, so the postmortem can answer
"where did we miss, and why" and the season trend can show whether our reads are getting better.

Each analyst thesis (`build/thesis`) asks 1-3 measurable questions about its game ("does MIA take sacks on >= 9.09% of
dropbacks?", "does CIN lead entering the fourth quarter?") with a code-computed league-base-rate ``anchor`` and the
analyst's own ``adjusted`` probability, then writes scenario branches over the answers. Every metric is computable from
play-by-play after the fact (`build/evidence/metrics.team_game_metrics`), so each question resolves to hit/miss and each
game resolves to the branch that actually occurred.

Pure functions over the saved build artifact + the team-game table: no network, no I/O.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

import pandas as pd

LEAD_METRICS = ("lead_at_q4", "lead_at_q3_start", "lead_at_end")  # game-script questions; everything else is a matchup-event question


@dataclass(frozen=True)
class QuestionRead:
    question_id: str
    text: str
    metric: str
    threshold: float
    actual: float
    hit: bool
    anchor: float | None
    adjusted: float | None

    @property
    def is_lead(self) -> bool:
        return self.metric in LEAD_METRICS


@dataclass(frozen=True)
class BranchRead:
    branch_id: str
    prob: float
    description: str
    realized: bool


@dataclass(frozen=True)
class GameRead:
    game_id: str
    headline: str
    questions: tuple[QuestionRead, ...]
    branches: tuple[BranchRead, ...]
    unresolved_questions: int  # questions whose metric couldn't be computed (no play-by-play yet / not a team-game metric)
    realized_prob: float | None  # probability the analyst gave the branch that happened; None unless every question resolved
    actual_weather: str | None  # the play-by-play weather string, e.g. "Rain Temp: 52 F, Humidity: 78%, Wind: SE 21 mph"


def resolve_game_reads(
    artifact: dict, team_game_table: pd.DataFrame, *, week: int, weather_text_by_home: dict[str, str] | None = None
) -> list[GameRead]:
    out: list[GameRead] = []
    for game_id, thesis in (artifact.get("theses") or {}).items():
        _away, home = game_id.split("@")
        marginals = {m["question_id"]: m for m in thesis.get("marginals") or []}
        resolved: dict[str, bool] = {}
        qreads: list[QuestionRead] = []
        for q in thesis.get("questions") or []:
            m = re.match(r"units\.(\w+)\.(\w+)", q.get("source_field", ""))
            if not m or team_game_table.empty:
                continue
            row = team_game_table[(team_game_table["week"] == week) & (team_game_table["team"] == m.group(1))]
            if row.empty or q["metric"] not in row.columns or pd.isna(row.iloc[0][q["metric"]]):
                continue
            actual = float(row.iloc[0][q["metric"]])
            hit = actual >= q["threshold"] if q["direction"] == "gte" else actual <= q["threshold"]
            resolved[q["question_id"]] = bool(hit)
            mg = marginals.get(q["question_id"]) or {}
            qreads.append(QuestionRead(q["question_id"], q["text"], q["metric"], q["threshold"], actual, bool(hit), mg.get("anchor"), mg.get("adjusted")))
        n_questions = len(thesis.get("questions") or [])
        full = bool(resolved) and len(resolved) == n_questions
        branches: list[BranchRead] = []
        realized_prob = None
        for b in thesis.get("branches") or []:
            if b.get("is_residual"):
                continue
            answers = {k: v for k, v in b.get("answers") or []}
            matches = full and all(answers.get(k) == v for k, v in resolved.items())
            branches.append(BranchRead(b["branch_id"], b["prob"], b.get("description", ""), matches))
            if matches:
                realized_prob = b["prob"]
        out.append(
            GameRead(
                game_id, thesis.get("headline", ""), tuple(qreads), tuple(branches), n_questions - len(resolved), realized_prob,
                (weather_text_by_home or {}).get(home),
            )
        )
    return out


def question_calibration(reads_by_week: dict[int, list[GameRead]]) -> list[dict]:
    """One row per week: how the analysts' stated probabilities compare with what happened, split into game-script
    (lead) questions and matchup-event questions. ``stated`` is the analyst's adjusted probability, ``anchor`` the
    code-computed league base rate, ``real`` the share that actually hit."""
    rows = []
    for week in sorted(reads_by_week):
        qs = [q for g in reads_by_week[week] for q in g.questions if q.adjusted is not None]
        row: dict = {"week": week, "n": len(qs)}
        for label, group in (("lead", [q for q in qs if q.is_lead]), ("event", [q for q in qs if not q.is_lead])):
            n = len(group)
            row[f"{label}_n"] = n
            row[f"{label}_stated"] = sum(q.adjusted for q in group) / n if n else None
            row[f"{label}_anchor"] = (sum(q.anchor for q in group if q.anchor is not None) / n) if n else None
            row[f"{label}_real"] = sum(q.hit for q in group) / n if n else None
        row["brier_adjusted"] = sum((q.adjusted - q.hit) ** 2 for q in qs) / len(qs) if qs else None
        row["brier_anchor"] = sum((q.anchor - q.hit) ** 2 for q in qs if q.anchor is not None) / len(qs) if qs else None
        rows.append(row)
    return rows
