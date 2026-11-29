import os

import pandas as pd
import pytest

from nfl_dfs.ingestion import nflverse_schedule as ns


def _csv(path, seasons=(2025, 2026)):
    pd.DataFrame({"season": list(seasons), "week": [1] * len(seasons)}).to_csv(path, index=False)


def test_fetches_filters_and_caches(tmp_path):
    src, cache = tmp_path / "src.csv", tmp_path / "c" / "games.csv"
    _csv(src)
    out = ns.import_schedules([2026], url=str(src), cache_path=cache)
    assert list(out["season"]) == [2026]
    assert cache.exists()


def test_fresh_cache_skips_network(tmp_path):
    cache = tmp_path / "games.csv"
    _csv(cache)
    out = ns.import_schedules([2025], url=str(tmp_path / "missing.csv"), cache_path=cache)
    assert list(out["season"]) == [2025]


def test_stale_cache_used_when_fetch_fails(tmp_path):
    cache = tmp_path / "games.csv"
    _csv(cache)
    old = cache.stat().st_mtime - 48 * 3600
    os.utime(cache, (old, old))
    with pytest.warns(UserWarning, match="stale cache"):
        out = ns.import_schedules([2026], url=str(tmp_path / "missing.csv"), cache_path=cache)
    assert list(out["season"]) == [2026]


def test_no_cache_and_fetch_fails_raises(tmp_path):
    with pytest.raises(Exception):
        ns.import_schedules([2026], url=str(tmp_path / "missing.csv"), cache_path=tmp_path / "games.csv")


def test_pre_1999_rejected(tmp_path):
    with pytest.raises(ValueError):
        ns.import_schedules([1998], url="x", cache_path=tmp_path / "g.csv")
