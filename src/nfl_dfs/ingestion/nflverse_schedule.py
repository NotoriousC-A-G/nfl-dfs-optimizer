"""Season schedule loader that replaces `nfl_data_py.import_schedules`.

`nfl_data_py` 0.3.2 reads `http://www.habitatring.com/games.csv`, which began returning 404 (seen 2026-11-28).
nflverse publishes the identical `games.csv` in its `nfldata` GitHub repo; this reads that copy and returns the
same frame shape (`season`, `week`, `game_type`, `home_team`, `away_team`, `gameday`, ...).
"""

from __future__ import annotations

import pandas as pd

SCHEDULE_URL = "https://raw.githubusercontent.com/nflverse/nfldata/master/data/games.csv"


def import_schedules(years: list[int] | range) -> pd.DataFrame:
    if min(years) < 1999:
        raise ValueError("Data not available before 1999.")
    scheds = pd.read_csv(SCHEDULE_URL)
    return scheds[scheds["season"].isin(list(years))]
