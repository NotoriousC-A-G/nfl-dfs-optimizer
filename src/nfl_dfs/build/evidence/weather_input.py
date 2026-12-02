"""Weather for the evidence packets the game analysts read.

Until now `build_evidence_packets(..., weather_by_home_team=...)` was never given anything: none of its
callers fetched weather, so every packet carried `weather: None` and every thesis was written blind to it.
Week 12 (2026-11-29) is the cost: NO@CIN played in rain, 52F, SE wind 21 mph (28 points against a 47.5 line,
CIN 21 pass attempts against ~40 expected) after the analysts built a pass-heavy CIN thesis while their own
packet said "no weather reading".

Season to date (weeks 1-12, outdoor games): rain/snow or wind >= 15 mph (n=19) landed 2.8 points UNDER the
total and ~4 points less pass-heavy than expected; every other outdoor game landed 1.2 over. The thresholds in
`severity` come from that, and are descriptive labels for the analyst, not gates -- nothing is filtered or capped.

What this module does:
  * `fetch_weather_for_slate` -- one reading per game from `ingestion/weather.fetch_weather_reading` (Open-Meteo
    primary, NWS cross-check; domes/retractable roofs short-circuit to a neutral indoor reading), keyed by home team.
    Kickoff times come from the nflverse schedule. A failed fetch is NOT swallowed silently: it prints a WARNING
    naming each outdoor game that has no reading, because "assumed neutral" is how this went unnoticed.
  * `weather_packet_dict` -- the plain-primitive dict the packet (and its citeable `weather.<field>` keys) carries.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

import pandas as pd

from nfl_dfs.ingestion.stadiums import get_stadium
from nfl_dfs.ingestion.weather import WeatherReading, fetch_weather_reading
from nfl_dfs.normalization.team_aliases import normalize_team

WIND_NOTABLE_MPH = 15.0
WIND_SEVERE_MPH = 20.0
_ET = ZoneInfo("America/New_York")


def severity(reading: WeatherReading) -> str:
    """'none' | 'notable' | 'severe' -- a label, from the season-to-date finding above. Indoor is always 'none'."""
    if reading.is_indoor:
        return "none"
    wind = reading.wind_mph or 0.0
    wet = bool(reading.has_precipitation) or bool(reading.nws_storm_flag) or (reading.precipitation_band not in (None, "none"))
    if wind >= WIND_SEVERE_MPH or (wet and wind >= WIND_NOTABLE_MPH):
        return "severe"
    if wind >= WIND_NOTABLE_MPH or wet:
        return "notable"
    return "none"


def weather_packet_dict(reading: WeatherReading) -> dict[str, Any]:
    """Primitives only (the packet's cite keys are `weather.<field>`). None-valued fields are kept as None so the
    analyst can see a leg is *unavailable* rather than zero."""
    return {
        "is_indoor": reading.is_indoor,
        "severity": severity(reading),
        "temperature_f": reading.temperature_f,
        "wind_mph": reading.wind_mph,
        "has_precipitation": reading.has_precipitation,
        "precipitation_band": reading.precipitation_band,
        "precipitation_relative_drop": reading.precipitation_relative_drop,
        "wind_any_a_effect_pct": reading.wind_any_a_effect_pct,
        "temperature_effect_pct": reading.temperature_effect_pct,
        "nws_short_forecast": reading.nws_short_forecast,
        "nws_precipitation_probability_pct": reading.nws_precipitation_probability_pct,
        "nws_storm_flag": reading.nws_storm_flag,
    }


def kickoff_utc_by_game(schedule: pd.DataFrame, *, season: int, week: int) -> dict[tuple[str, str], str]:
    """(home, away) -> kickoff as an ISO-8601 UTC string, from nflverse `gameday` + `gametime` (US/Eastern)."""
    out: dict[tuple[str, str], str] = {}
    games = schedule[(schedule["season"] == season) & (schedule["week"] == week)]
    for r in games.itertuples():
        if pd.isna(r.gameday) or pd.isna(r.gametime):
            continue
        local = datetime.strptime(f"{r.gameday} {r.gametime}", "%Y-%m-%d %H:%M").replace(tzinfo=_ET)
        home = normalize_team("nflverse_schedule", r.home_team) or r.home_team
        away = normalize_team("nflverse_schedule", r.away_team) or r.away_team
        out[(home, away)] = local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return out


def games_from_pool(player_pool: list[dict]) -> list[tuple[str, str]]:
    """Unique (home, away) pairs on the slate, from each player's stack_context."""
    seen: dict[tuple[str, str], None] = {}
    for r in player_pool:
        sc = r.get("stack_context") or {}
        home, away = sc.get("home_team"), sc.get("away_team")
        if home and away:
            seen[(home, away)] = None
    return list(seen)


def fetch_weather_for_slate(
    games: list[tuple[str, str]],
    kickoffs: dict[tuple[str, str], str],
    *,
    fetch: Callable[[str, str], WeatherReading] = fetch_weather_reading,
    emit: Callable[[str], None] = print,
) -> dict[str, dict[str, Any]]:
    """{home_team: weather packet dict}. Prints a WARNING for every OUTDOOR game left without a reading (no kickoff
    time found, or the fetch failed) -- an indoor game never needs one."""
    out: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    for home, away in games:
        try:
            outdoor = not get_stadium(home).is_indoor
        except Exception:  # noqa: BLE001 -- unknown stadium: treat as outdoor so the gap is visible
            outdoor = True
        kickoff = kickoffs.get((home, away))
        reason = None
        if kickoff is None:
            reason = "no kickoff time in the schedule"
        else:
            try:
                out[home] = weather_packet_dict(fetch(home, kickoff))
            except Exception as exc:  # noqa: BLE001
                reason = f"fetch failed: {exc}"
        if reason and outdoor:
            missing.append(f"{away}@{home} ({reason})")
    if missing:
        emit(
            "WARNING: NO WEATHER READING for outdoor game(s): " + "; ".join(missing)
            + " -- the analysts will be told it is missing, not neutral. Check wind/precipitation by hand before locking."
        )
    return out


def fetch_weather_for_snapshot(snapshot: dict, *, season: int, week: int, fetch=fetch_weather_reading, emit=print) -> dict[str, dict[str, Any]]:
    """The one call the build scripts make: derives the slate's games from the snapshot and the kickoffs from the
    nflverse schedule, and returns the `weather_by_home_team` argument for `build_evidence_packets`."""
    from nfl_dfs.ingestion.nflverse_schedule import import_schedules

    games = games_from_pool(snapshot["player_pool"])
    try:
        kickoffs = kickoff_utc_by_game(import_schedules([season]), season=season, week=week)
    except Exception as exc:  # noqa: BLE001
        emit(f"WARNING: could not load the schedule for kickoff times ({exc}); no weather will be fetched")
        kickoffs = {}
    return fetch_weather_for_slate(games, kickoffs, fetch=fetch, emit=emit)
