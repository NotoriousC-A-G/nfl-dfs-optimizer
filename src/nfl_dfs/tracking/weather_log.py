"""Append-only log of the weather we had for each game, every time we looked, and the check of that forecast against what happened.

Why (Chris, 2026-12-02): until now the weather the pipeline saw was never kept -- the slate snapshot holds only a weather *score*, the
dashboard that displayed the readings is overwritten each week, and the analysts' packets carried none at all. Without the forecast we
cannot ask the two questions that make the weather model improvable: how wrong was the forecast, and did the effect we assumed
(``build/evidence/weather_input.py``: ~-0.15 pass-rate-over-expected points per mph above 5, ~-3.2 for rain/snow, the rain term scaled by
intensity band) match what the game did -- in particular the intensity multipliers, which are an assumption nothing else can validate.

* ``weather_log.csv`` (``data/agent-performance/``): one row per (game, fetch). Unlike the call ledger this is NOT first-call-wins --
  a forecast changes through the week and every look is information -- so rows are timestamped and the *latest at or before kickoff* is
  the one scored. Rows come from the build scripts, the live dashboard and ``scripts/log_weather.py`` (the final pre-kickoff refresh).
* ``score_weather`` joins each logged outdoor game to what happened (play-by-play weather text, game pass rate over expected, pass
  attempts, total vs line) and ``model_check`` aggregates predicted vs realized pass-rate shift against the dry-game baseline.

Pure functions over data passed in; the only I/O is the CSV.
"""

from __future__ import annotations

import csv
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

import pandas as pd

from nfl_dfs.normalization.team_aliases import normalize_team

_REPO_ROOT = Path(__file__).resolve().parents[3]
WEATHER_LOG_PATH = _REPO_ROOT / "data" / "agent-performance" / "weather_log.csv"

FIELDNAMES = [
    "season", "week", "game_id", "home", "away", "fetched_at", "kickoff_utc", "source", "is_indoor", "temperature_f", "wind_mph",
    "precipitation_band", "has_precipitation", "nws_short_forecast", "nws_precip_prob_pct", "expected_proe_shift", "precip_intensity_scale", "severity",
]


@dataclass(frozen=True)
class WeatherLogRow:
    season: int
    week: int
    game_id: str  # "AWAY@HOME"
    home: str
    away: str
    fetched_at: str  # ISO-8601 UTC
    kickoff_utc: str
    source: str  # which script looked: "build" | "dashboard" | "final" | ...
    is_indoor: bool
    temperature_f: float | None
    wind_mph: float | None
    precipitation_band: str | None
    has_precipitation: bool | None
    nws_short_forecast: str | None
    nws_precip_prob_pct: float | None
    expected_proe_shift: float | None
    precip_intensity_scale: float | None
    severity: str | None


def row_from_packet_weather(season: int, week: int, home: str, away: str, kickoff_utc: str, weather: dict[str, Any], *, source: str, now: datetime | None = None) -> WeatherLogRow:
    """`weather` is `weather_input.weather_packet_dict`'s output."""
    now = now or datetime.now(timezone.utc)
    return WeatherLogRow(
        season, week, f"{away}@{home}", home, away, now.strftime("%Y-%m-%dT%H:%M:%SZ"), kickoff_utc, source, bool(weather.get("is_indoor")),
        weather.get("temperature_f"), weather.get("wind_mph"), weather.get("precipitation_band"), weather.get("has_precipitation"),
        weather.get("nws_short_forecast"), weather.get("nws_precipitation_probability_pct"), weather.get("expected_proe_shift"),
        weather.get("precip_intensity_scale"), weather.get("severity"),
    )


def _cell(v: Any) -> str:
    return "" if v is None else str(v)


def _num(x: str) -> float | None:
    return float(x) if x not in ("", None) else None


def _bool(x: str) -> bool | None:
    return None if x in ("", None) else x == "True"


def append_rows(rows: Iterable[WeatherLogRow], *, path: Path | None = None) -> int:
    """Append rows; exact repeats of (game_id, fetched_at, source) are skipped (same-second re-runs), nothing else is deduplicated."""
    path = path or WEATHER_LOG_PATH
    existing = {(r.season, r.week, r.game_id, r.fetched_at, r.source) for r in read_log(path=path)}
    new = [r for r in rows if (r.season, r.week, r.game_id, r.fetched_at, r.source) not in existing]
    if not new:
        return 0
    path.parent.mkdir(parents=True, exist_ok=True)
    write_header = not path.exists() or path.stat().st_size == 0
    with open(path, "a", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDNAMES)
        if write_header:
            w.writeheader()
        for r in new:
            w.writerow({k: _cell(getattr(r, k)) for k in FIELDNAMES})
        f.flush()
        os.fsync(f.fileno())
    return len(new)


def read_log(*, path: Path | None = None, season: int | None = None, week: int | None = None) -> list[WeatherLogRow]:
    path = path or WEATHER_LOG_PATH
    if not path.exists():
        return []
    out = []
    with open(path, newline="") as f:
        for r in csv.DictReader(f):
            row = WeatherLogRow(
                int(r["season"]), int(r["week"]), r["game_id"], r["home"], r["away"], r["fetched_at"], r["kickoff_utc"], r["source"], r["is_indoor"] == "True",
                _num(r["temperature_f"]), _num(r["wind_mph"]), r["precipitation_band"] or None, _bool(r["has_precipitation"]), r["nws_short_forecast"] or None,
                _num(r["nws_precip_prob_pct"]), _num(r["expected_proe_shift"]), _num(r["precip_intensity_scale"]), r["severity"] or None,
            )
            if (season is None or row.season == season) and (week is None or row.week == week):
                out.append(row)
    return out


def final_forecast_by_game(rows: Iterable[WeatherLogRow]) -> dict[str, WeatherLogRow]:
    """Per game, the last look at or before kickoff (falling back to the latest look if all are after, e.g. a backfill)."""
    best: dict[str, WeatherLogRow] = {}
    for r in sorted(rows, key=lambda r: r.fetched_at):
        before = r.fetched_at <= r.kickoff_utc
        cur = best.get(r.game_id)
        if cur is None or before or cur.fetched_at > cur.kickoff_utc:
            best[r.game_id] = r
    return best


# ---- actual conditions + the check ------------------------------------------------------------------------------------------------------


_WET = re.compile(r"Rain|Snow|Shower|Drizzle|Storm|Thunder", re.IGNORECASE)


def parse_actual_weather(text: str | None) -> dict[str, Any]:
    """The nflverse play-by-play weather string, e.g. 'Rain Temp: 52° F, Humidity: 78%, Wind: SE 21 mph'."""
    if not isinstance(text, str) or not text:  # None, "", or a NaN float (pandas fills missing weather with NaN)
        return {"temp": None, "wind": None, "wet": None, "text": None}
    t = re.search(r"Temp: (-?\d+)", text)
    w = re.search(r"Wind: \w* ?(\d+) mph", text)
    return {"temp": float(t.group(1)) if t else None, "wind": float(w.group(1)) if w else None, "wet": bool(_WET.search(text)), "text": text}


def game_outcomes(pbp: pd.DataFrame, *, week: int, total_lines: dict[tuple[str, str], float] | None = None) -> pd.DataFrame:
    """One row per game that week: actual weather text, pass rate over expected (mean `pass_oe`, points), pass attempts (both teams), plays, total points
    and (when `total_lines[(home, away)]` is given) points vs the line."""
    df = pbp[(pbp["week"] == week) & pbp["play_type"].isin(["pass", "run"]) & pbp["posteam"].notna()]
    rows = []
    for game_id, g in df.groupby("game_id"):
        raw_home, raw_away = g["home_team"].iloc[0], g["away_team"].iloc[0]
        home = normalize_team("nflverse_schedule", raw_home) or raw_home  # pbp says "LA"; the rest of the pipeline says "LAR"
        away = normalize_team("nflverse_schedule", raw_away) or raw_away
        total = float(g["home_score"].max() + g["away_score"].max())
        line = (total_lines or {}).get((home, away))
        rows.append({
            "game_id": f"{away}@{home}", "home": home, "away": away, "weather_text": g["weather"].dropna().iloc[0] if g["weather"].notna().any() else None,
            "roof": g["roof"].iloc[0] if "roof" in g else None, "proe": float(g["pass_oe"].mean()), "pass_attempts": int((g["pass_attempt"] == 1).sum()), "plays": len(g),
            "total": total, "vs_line": None if line is None else total - line,
        })
    return pd.DataFrame(rows)


def dry_baseline_proe(pbp: pd.DataFrame) -> float | None:
    """Mean game PROE across this data's outdoor games whose recorded weather was dry -- the reference the weather shift is measured from."""
    df = pbp[pbp["play_type"].isin(["pass", "run"]) & pbp["posteam"].notna() & pbp["roof"].isin(["outdoors", "open"])]
    vals = []
    for _gid, g in df.groupby("game_id"):
        text = g["weather"].dropna().iloc[0] if g["weather"].notna().any() else None
        if text and not _WET.search(text) and g["pass_oe"].notna().any():
            wind = parse_actual_weather(text)["wind"]
            if wind is None or wind <= 5:  # calm and dry: the no-weather reference
                vals.append(float(g["pass_oe"].mean()))
    return sum(vals) / len(vals) if vals else None


@dataclass(frozen=True)
class WeatherCheck:
    game_id: str
    forecast: WeatherLogRow | None
    actual: dict[str, Any]
    proe: float | None
    pass_attempts: int | None
    total: float | None
    vs_line: float | None
    actual_shift: float | None  # game PROE minus the calm-dry baseline
    wind_error: float | None  # forecast wind - actual wind
    wet_forecast_right: bool | None


def score_weather(log_rows: Iterable[WeatherLogRow], outcomes: pd.DataFrame, *, baseline: float | None) -> list[WeatherCheck]:
    final = final_forecast_by_game(log_rows)
    checks = []
    for o in outcomes.itertuples():
        f = final.get(o.game_id)
        actual = parse_actual_weather(o.weather_text)
        indoor = o.roof in ("dome", "closed")
        if f is None and indoor:
            continue
        wind_err = None if f is None or f.wind_mph is None or actual["wind"] is None else f.wind_mph - actual["wind"]
        wet_forecast = None
        if f is not None and actual["wet"] is not None and not f.is_indoor:
            wet_forecast = (f.precipitation_band not in (None, "none") or bool(f.has_precipitation)) == actual["wet"]
        checks.append(WeatherCheck(
            o.game_id, f, actual, o.proe, o.pass_attempts, o.total, None if pd.isna(o.vs_line) else o.vs_line,
            None if baseline is None or pd.isna(o.proe) else o.proe - baseline, wind_err, wet_forecast,
        ))
    return checks


def model_check(checks: Iterable[WeatherCheck]) -> list[dict]:
    """Group logged outdoor games by the forecast severity and compare the shift we expected with the one that happened.
    One row per severity: n, mean expected shift, mean realized shift (game PROE vs the calm-dry baseline), mean points vs the line."""
    groups: dict[str, list[WeatherCheck]] = {}
    for c in checks:
        if c.forecast is None or c.forecast.is_indoor or c.actual_shift is None or c.forecast.expected_proe_shift is None:
            continue
        groups.setdefault(c.forecast.severity or "none", []).append(c)
    rows = []
    for sev in ("none", "notable", "severe"):
        g = groups.get(sev)
        if not g:
            continue
        vs = [c.vs_line for c in g if c.vs_line is not None]
        rows.append({
            "severity": sev, "n": len(g), "expected_shift": sum(c.forecast.expected_proe_shift for c in g) / len(g),
            "actual_shift": sum(c.actual_shift for c in g) / len(g), "vs_line": sum(vs) / len(vs) if vs else None,
        })
    return rows


def total_lines_by_game(schedule: pd.DataFrame, *, season: int, week: int) -> dict[tuple[str, str], float]:
    """(home, away) -> closing total line from the nflverse schedule, team codes normalized like the log's."""
    out: dict[tuple[str, str], float] = {}
    for r in schedule[(schedule["season"] == season) & (schedule["week"] == week)].itertuples():
        if pd.notna(r.total_line):
            out[(normalize_team("nflverse_schedule", r.home_team) or r.home_team, normalize_team("nflverse_schedule", r.away_team) or r.away_team)] = float(r.total_line)
    return out


def season_checks(season: int, pbp: pd.DataFrame, schedule: pd.DataFrame, *, path: Path | None = None) -> tuple[list[WeatherCheck], float | None]:
    """Every logged game of the season scored against its outcome, across all logged weeks, plus the calm-dry baseline used."""
    rows = read_log(path=path, season=season)
    baseline = dry_baseline_proe(pbp)
    checks: list[WeatherCheck] = []
    for week in sorted({r.week for r in rows}):
        outcomes = game_outcomes(pbp, week=week, total_lines=total_lines_by_game(schedule, season=season, week=week))
        if outcomes.empty:
            continue
        checks.extend(score_weather([r for r in rows if r.week == week], outcomes, baseline=baseline))
    return checks, baseline
