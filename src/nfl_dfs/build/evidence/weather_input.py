"""Weather for the evidence packets the game analysts read.

Until now `build_evidence_packets(..., weather_by_home_team=...)` was never given anything: none of its
callers fetched weather, so every packet carried `weather: None` and every thesis was written blind to it.
Week 12 (2026-11-29) is the cost: NO@CIN played in rain, 52F, SE wind 21 mph (28 points against a 47.5 line,
CIN 21 pass attempts against ~40 expected) after the analysts built a pass-heavy CIN thesis while their own
packet said "no weather reading".

What the history says (1,530 outdoor games with a pass-rate-over-expected reading, 2018-2026, nflverse play-by-play):
  * pass rate over expected (PROE, game-level, sd 6.1 points) falls ~0.15 points per mph of wind above 5 mph (se 0.04), and
    ~3.2 points when it is raining/snowing at all (se 0.6) -- the rain effect holds in calm wind (n=89). Totals come in
    ~0.2 points per mph (above 5) and ~4 points under the line in rain/snow (the market only partly prices it).
  * Wind is graded, not a cliff: there is no 15 mph threshold in the data. Dry-game PROE by wind: 0-5 mph +0.2, 6-10 -0.9,
    11-15 -0.5, 16-20 -1.8, 21-25 -2.8 (n=10), 26+ -12 (n=5). The straight line understates the extreme tail.
  * The historical weather text records rain/snow but NOT intensity, so "heavy" vs "light" cannot be measured from outcomes
    (the 19 "light rain" games actually ran 7 points under the line, vs 4 for plain "rain" -- noise at that size). Intensity
    does come through on the forecast side as `precipitation_band` (ADR-0015 rate bands). The precipitation term is therefore
    SCALED by the band's ADR-0015 completion-drop magnitude relative to a moderate-rain reference (light 0.7x, moderate 1.0x,
    heavy 1.5x for rain; snow likewise, capped). That scaling is an ASSUMPTION -- the ADR's magnitudes are partly cited and
    partly extrapolated, and the reference band (that an average historical rain game was "moderate") is a guess -- not
    an outcome-backed estimate. It exists because intensity plainly matters and ignoring it is also a choice; revisit it
    when forecast intensity has been logged against results (or backfilled from the Open-Meteo archive).
  * Typical effects are modest (a rain game is ~0.5 sd of game PROE); only the combinations and the extreme-wind tail are big.
    Weather is one input alongside lead, pace and personnel -- week 12 NO@CIN (rain, 52F, SE wind 21 mph; 28 points on a 47.5
    line; CIN 21 pass attempts vs ~40 expected) had all of them at once.

`expected_proe_shift` applies that fit; `severity` ('none' < 'notable' < 'severe') is a label derived from it, nothing is gated.

What this module does:
  * `fetch_weather_for_slate` -- one reading per game from `ingestion/weather.fetch_weather_reading` (Open-Meteo
    primary, NWS cross-check; domes/retractable roofs short-circuit to a neutral indoor reading), keyed by home team.
    Kickoff times come from the nflverse schedule. A failed fetch is NOT swallowed silently: it prints a WARNING
    naming each outdoor game that has no reading, because "assumed neutral" is how this went unnoticed.
  * `weather_packet_dict` -- the plain-primitive dict the packet (and its citeable `weather.<field>` keys) carries.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

import pandas as pd

from nfl_dfs.ingestion.stadiums import get_stadium
from nfl_dfs.ingestion.weather import (
    RAIN_HEAVY_PP_DROP,
    RAIN_LIGHT_PP_DROP,
    RAIN_MODERATE_PP_DROP,
    SNOW_HEAVY_PP_DROP,
    SNOW_LIGHT_PP_DROP,
    SNOW_MODERATE_PP_DROP,
    WeatherReading,
    fetch_weather_reading,
)
from nfl_dfs.normalization.team_aliases import normalize_team

# Fit on 1,530 outdoor games, 2018-2026: PROE ~ b_wind * max(wind - 5, 0) + b_precip * [rain/snow]. se: wind 0.037, precip 0.59.
PROE_PER_MPH_ABOVE_5 = -0.151
PROE_PRECIP = -3.186
WIND_TAIL_MPH = 25.0  # 5 games at 26+ mph averaged -12 PROE, far past the line: flagged severe regardless of the fit
# Intensity scaling of the precipitation term (ASSUMPTION, see module docstring): band pp-drop / moderate-rain pp-drop.
PRECIP_BAND_PP = {
    "light_rain": RAIN_LIGHT_PP_DROP, "moderate_rain": RAIN_MODERATE_PP_DROP, "heavy_rain": RAIN_HEAVY_PP_DROP,
    "light_snow": SNOW_LIGHT_PP_DROP, "moderate_snow": SNOW_MODERATE_PP_DROP, "heavy_snow": SNOW_HEAVY_PP_DROP,
}
PRECIP_REFERENCE_PP = RAIN_MODERATE_PP_DROP
PRECIP_SHIFT_FLOOR = -6.0  # heavy snow would otherwise scale to ~-11.5 on an extrapolated ADR figure; cap the assumption
NOTABLE_AT = -1.5  # expected PROE shift (points)
SEVERE_AT = -4.0
_ET = ZoneInfo("America/New_York")


def _is_wet(reading: WeatherReading) -> bool:
    """Open-Meteo (the primary source) shows rain/snow in the window: banded rate when present, else the precipitation flag."""
    if reading.precipitation_band not in (None, "none"):
        return True  # rate-banded (ADR-0015) -- the better signal when present
    return bool(reading.has_precipitation) or bool(reading.nws_storm_flag)


def precip_probability(reading: WeatherReading) -> float:
    """How much of the precipitation term applies. 1.0 when Open-Meteo shows rain/snow; when it shows none but the NWS gives a chance
    (e.g. 'Chance Snow Showers 47%' on a game Open-Meteo calls dry -- week 13 MIA@DEN), that chance, so the two sources disagreeing
    shows up as a probability-weighted shift instead of being dropped. The NWS figure is its window maximum, so this leans cautious."""
    if _is_wet(reading):
        return 1.0
    p = reading.nws_precipitation_probability_pct
    return 0.0 if p is None else max(0.0, min(p / 100.0, 1.0))


def precip_intensity_scale(reading: WeatherReading) -> float:
    """1.0 when wet but intensity unknown (the historical average); otherwise band pp-drop / moderate-rain reference."""
    pp = PRECIP_BAND_PP.get(reading.precipitation_band or "")
    return 1.0 if pp is None else pp / PRECIP_REFERENCE_PP


def expected_proe_shift(reading: WeatherReading) -> float:
    """Expected change in game pass-rate-over-expected (points) from this weather: the historical wind/precip fit, with the
    precipitation term scaled by forecast intensity (an assumption -- see module docstring) and weighted by the chance it is
    wet (`precip_probability`). 0 indoors."""
    if reading.is_indoor:
        return 0.0
    wind = reading.wind_mph or 0.0
    precip = max(PROE_PRECIP * precip_intensity_scale(reading), PRECIP_SHIFT_FLOOR) * precip_probability(reading)
    return round(PROE_PER_MPH_ABOVE_5 * max(wind - 5.0, 0.0) + precip, 2)


def severity(reading: WeatherReading) -> str:
    """'none' | 'notable' | 'severe', from `expected_proe_shift` (<= -1.5 notable, <= -4 severe) or wind at the extreme tail."""
    if reading.is_indoor:
        return "none"
    shift = expected_proe_shift(reading)
    if shift <= SEVERE_AT or (reading.wind_mph or 0.0) >= WIND_TAIL_MPH:
        return "severe"
    if shift <= NOTABLE_AT:
        return "notable"
    return "none"


def weather_packet_dict(reading: WeatherReading) -> dict[str, Any]:
    """Primitives only (the packet's cite keys are `weather.<field>`). None-valued fields are kept as None so the
    analyst can see a leg is *unavailable* rather than zero."""
    return {
        "is_indoor": reading.is_indoor,
        "severity": severity(reading),
        "expected_proe_shift": expected_proe_shift(reading),
        "precip_intensity_scale": precip_intensity_scale(reading) if _is_wet(reading) else None,
        "precip_probability": precip_probability(reading),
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


def _lacks_nws(reading: WeatherReading) -> bool:
    return (not reading.is_indoor) and reading.nws_short_forecast is None and reading.nws_precipitation_probability_pct is None


def fetch_weather_for_slate(
    games: list[tuple[str, str]],
    kickoffs: dict[tuple[str, str], str],
    *,
    fetch: Callable[[str, str], WeatherReading] = fetch_weather_reading,
    emit: Callable[[str], None] = print,
    carry_forward: Callable[[str, str], Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """{home_team: weather packet dict}. Prints a WARNING for every OUTDOOR game left without a reading (no kickoff
    time found, or the fetch failed) -- an indoor game never needs one.

    `carry_forward(home, away)` returns the most recent logged look for that game (or None). When the fresh reading came back
    WITHOUT its NWS leg (the secondary source timed out) the NWS forecast text and precipitation chance are carried over from that
    look, and the game is named in a notice -- a blank leg would otherwise flip the packet fingerprint and re-ask the game's analyst."""
    out: dict[str, dict[str, Any]] = {}
    missing: list[str] = []
    carried: list[str] = []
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
                reading = fetch(home, kickoff)
                if carry_forward is not None and _lacks_nws(reading):
                    prior = carry_forward(home, away)
                    if prior is not None and (prior.nws_short_forecast is not None or prior.nws_precip_prob_pct is not None):
                        reading = dataclasses.replace(
                            reading, nws_short_forecast=prior.nws_short_forecast, nws_precipitation_probability_pct=prior.nws_precip_prob_pct,
                            source_notes=f"{reading.source_notes} | NWS leg carried forward from the {prior.fetched_at} look (live NWS pull failed)".strip(" |"),
                        )
                        carried.append(f"{away}@{home} (from {prior.fetched_at})")
                out[home] = weather_packet_dict(reading)
            except Exception as exc:  # noqa: BLE001
                reason = f"fetch failed: {exc}"
        if reason and outdoor:
            missing.append(f"{away}@{home} ({reason})")
    if carried:
        emit("NOTICE: NWS pull failed for " + "; ".join(carried) + " -- carried the earlier logged NWS forecast forward so the packet stays comparable.")
    if missing:
        emit(
            "WARNING: NO WEATHER READING for outdoor game(s): " + "; ".join(missing)
            + " -- the analysts will be told it is missing, not neutral. Check wind/precipitation by hand before locking."
        )
    return out


def _logged_nws_lookup(season: int, week: int, *, path=None, max_age_hours: float = 72.0) -> Callable[[str, str], Any]:
    """Latest logged look for a game that HAS NWS data and is recent enough to still describe the same forecast window."""
    from nfl_dfs.tracking.weather_log import read_log

    try:
        rows = [r for r in read_log(path=path, season=season, week=week) if r.nws_short_forecast is not None or r.nws_precip_prob_pct is not None]
    except Exception:  # noqa: BLE001 -- the lookup is a convenience; never let it break a fetch
        rows = []
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=max_age_hours)).strftime("%Y-%m-%dT%H:%M:%SZ")
    best: dict[tuple[str, str], Any] = {}
    for r in sorted(rows, key=lambda r: r.fetched_at):
        if r.fetched_at >= cutoff:
            best[(r.home, r.away)] = r

    def lookup(home: str, away: str):
        return best.get((home, away))

    return lookup


def fetch_weather_for_snapshot(
    snapshot: dict, *, season: int, week: int, fetch=fetch_weather_reading, emit=print, log_source: str | None = None
) -> dict[str, dict[str, Any]]:
    """The one call the build scripts make: derives the slate's games from the snapshot and the kickoffs from the
    nflverse schedule, and returns the `weather_by_home_team` argument for `build_evidence_packets`.

    With `log_source` set (the calling script's name) every reading is also appended to the weather log
    (`tracking/weather_log.py`) so the forecast we had is kept and can be checked against what happened."""
    from nfl_dfs.ingestion.nflverse_schedule import import_schedules

    games = games_from_pool(snapshot["player_pool"])
    try:
        kickoffs = kickoff_utc_by_game(import_schedules([season]), season=season, week=week)
    except Exception as exc:  # noqa: BLE001
        emit(f"WARNING: could not load the schedule for kickoff times ({exc}); no weather will be fetched")
        kickoffs = {}
    weather = fetch_weather_for_slate(games, kickoffs, fetch=fetch, emit=emit, carry_forward=_logged_nws_lookup(season, week))
    if log_source:
        log_slate_weather(weather, games, kickoffs, season=season, week=week, source=log_source, emit=emit)
    return weather


def log_slate_weather(
    weather_by_home: dict[str, dict[str, Any]], games: list[tuple[str, str]], kickoffs: dict[tuple[str, str], str], *,
    season: int, week: int, source: str, emit=print, path=None,
) -> int:
    """Append one weather-log row per game that has a reading. Never raises: logging must not break a build."""
    from nfl_dfs.tracking.weather_log import append_rows, row_from_packet_weather

    now = datetime.now(timezone.utc)
    rows = [
        row_from_packet_weather(season, week, home, away, kickoffs[(home, away)], weather_by_home[home], source=source, now=now)
        for home, away in games if home in weather_by_home and (home, away) in kickoffs
    ]
    try:
        n = append_rows(rows, path=path)
        emit(f"Weather log: {n} row(s) appended ({source}).")
        return n
    except Exception as exc:  # noqa: BLE001
        emit(f"WARNING: could not append to the weather log ({exc}); the forecast for this run was NOT kept")
        return 0
