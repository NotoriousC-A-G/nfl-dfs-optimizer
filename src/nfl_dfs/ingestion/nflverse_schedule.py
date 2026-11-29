"""Season schedule loader that replaces `nfl_data_py.import_schedules`.

`nfl_data_py` 0.3.2 (unmaintained) hardcodes `http://www.habitatring.com/games.csv`, which began returning 404
(seen 2026-11-28). nflverse publishes the same `games.csv` as a release asset of `nflverse/nflverse-data`
(the source nflreadr/nflreadpy use); this reads that, with the same columns (`season`, `week`, `game_type`,
`home_team`, `away_team`, `gameday`, ...).

The download is cached on disk: a fresh cache (< `CACHE_MAX_AGE_HOURS`) is used without touching the network, and if the
network fetch fails a stale cache is used rather than failing a run (with a warning).
"""

from __future__ import annotations

import time
import warnings
from pathlib import Path

import pandas as pd

SCHEDULE_URL = "https://github.com/nflverse/nflverse-data/releases/download/schedules/games.csv"
CACHE_PATH = Path(__file__).resolve().parents[3] / "data" / "cache" / "nflverse_schedule" / "games.csv"
CACHE_MAX_AGE_HOURS = 6.0


def _load(url: str, cache_path: Path, max_age_hours: float) -> pd.DataFrame:
    if cache_path.exists() and (time.time() - cache_path.stat().st_mtime) < max_age_hours * 3600:
        return pd.read_csv(cache_path)
    try:
        frame = pd.read_csv(url)
    except Exception as exc:  # network/HTTP failure: fall back to a stale cache if there is one
        if cache_path.exists():
            warnings.warn(f"schedule fetch from {url} failed ({exc!r}); using stale cache {cache_path}")
            return pd.read_csv(cache_path)
        raise
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_csv(cache_path, index=False)
    return frame


def import_schedules(years: list[int] | range, *, url: str = SCHEDULE_URL, cache_path: Path = CACHE_PATH,
                     max_age_hours: float = CACHE_MAX_AGE_HOURS) -> pd.DataFrame:
    if min(years) < 1999:
        raise ValueError("Data not available before 1999.")
    scheds = _load(url, cache_path, max_age_hours)
    return scheds[scheds["season"].isin(list(years))]
