"""Final pre-kickoff weather refresh: fetch the current forecast for every game on the slate and append it to the weather log
(`tracking/weather_log.py`), then print what we have, game by game, so a rain or wind game is seen before lock.

The build scripts log their own look when they run (Friday/Saturday/Sunday); this is the last look -- run it right before lock
(and again after inactives if the build isn't rerun). The postmortem scores the LAST look at or before kickoff for each game.

    PYTHONPATH=. .venv/bin/python scripts/log_weather.py

SEASON/WEEK must be kept current by hand, like every other live script here.
"""

from __future__ import annotations

from nfl_dfs.build.evidence.weather_input import fetch_weather_for_snapshot
from nfl_dfs.storage.slate_snapshot_store import load_latest_slate_snapshot

SEASON = 2026
WEEK = 13


def main() -> None:
    snapshot = load_latest_slate_snapshot(SEASON, WEEK)
    if snapshot is None:
        print(f"No slate snapshot for season={SEASON} week={WEEK} -- run live_integration_check_dashboard.py first.")
        return
    weather = fetch_weather_for_snapshot(snapshot, season=SEASON, week=WEEK, log_source="final")
    print(f"\n{'home':<6}{'sev':<9}{'temp':>6}{'wind':>6}  {'precip':<15}{'exp PROE shift':>15}")
    for home, w in sorted(weather.items()):
        if w.get("is_indoor"):
            print(f"{home:<6}indoors")
            continue
        band = w.get("precipitation_band") or ("wet" if w.get("has_precipitation") else "dry")
        print(f"{home:<6}{w.get('severity', ''):<9}{w.get('temperature_f') or 0:>6.0f}{w.get('wind_mph') or 0:>6.0f}  {band:<15}{w.get('expected_proe_shift') or 0:>15.1f}")


if __name__ == "__main__":
    main()
