import dataclasses

import pandas as pd

from nfl_dfs.build.evidence.weather_input import (
    precip_probability,
    expected_proe_shift,
    fetch_weather_for_slate,
    games_from_pool,
    kickoff_utc_by_game,
    severity,
    weather_packet_dict,
)
from nfl_dfs.ingestion.weather import neutral_reading


def _reading(**kw):
    base = dataclasses.replace(neutral_reading("CIN", "2026-11-29T18:00:00Z", reason="t"), is_indoor=False, wind_any_a_effect_pct=None, temperature_effect_pct=None, precipitation_relative_drop=None)
    return dataclasses.replace(base, **kw)


def test_expected_shift_follows_the_fit_and_severity_is_graded_not_a_wind_cliff():
    assert expected_proe_shift(neutral_reading("MIN", "x", reason="dome")) == 0.0
    assert severity(neutral_reading("MIN", "x", reason="dome")) == "none"
    assert abs(expected_proe_shift(_reading(wind_mph=15.0, has_precipitation=False)) - (-1.51)) < 0.01  # 15 mph is NOT a threshold: -1.5, "notable" only barely
    assert severity(_reading(wind_mph=12.0, has_precipitation=False)) == "none"  # -1.06
    assert severity(_reading(wind_mph=16.0, has_precipitation=False)) == "notable"
    assert severity(_reading(wind_mph=3.0, has_precipitation=True)) == "notable"  # rain alone: -3.2
    assert severity(_reading(wind_mph=21.0, has_precipitation=True)) == "severe"  # the week-12 NO@CIN case: -5.6
    assert severity(_reading(wind_mph=27.0, has_precipitation=False)) == "severe"  # extreme-wind tail override
    assert abs(expected_proe_shift(_reading(wind_mph=21.0, has_precipitation=True)) - (-5.6)) < 0.05


def test_intensity_scales_only_the_precipitation_term_and_is_capped():
    light = expected_proe_shift(_reading(wind_mph=2.0, precipitation_band="light_rain"))
    mod = expected_proe_shift(_reading(wind_mph=2.0, precipitation_band="moderate_rain"))
    heavy = expected_proe_shift(_reading(wind_mph=2.0, precipitation_band="heavy_rain"))
    assert abs(mod - (-3.19)) < 0.01 and abs(light - (-3.19 * 1.4 / 2.0)) < 0.01 and abs(heavy - (-3.19 * 1.5)) < 0.01
    assert light > mod > heavy  # heavier rain, bigger shift
    assert expected_proe_shift(_reading(wind_mph=2.0, has_precipitation=True, precipitation_band=None)) == -3.19  # unknown intensity = historical average
    assert expected_proe_shift(_reading(wind_mph=2.0, precipitation_band="heavy_snow")) == -6.0  # capped
    assert severity(_reading(wind_mph=2.0, precipitation_band="light_rain")) == "notable"
    assert severity(_reading(wind_mph=2.0, precipitation_band="heavy_rain")) == "severe"  # -4.78 on its own
    d = weather_packet_dict(_reading(wind_mph=2.0, precipitation_band="heavy_rain"))
    assert d["precip_intensity_scale"] == 1.5 and weather_packet_dict(_reading(wind_mph=2.0, has_precipitation=False, precipitation_band="none"))["precip_intensity_scale"] is None


def test_packet_dict_is_primitives_and_keeps_unavailable_legs_as_none():
    d = weather_packet_dict(_reading(wind_mph=21.0, has_precipitation=True, precipitation_band=None))
    assert d["severity"] == "severe" and d["expected_proe_shift"] < -5 and d["wind_mph"] == 21.0 and d["precipitation_band"] is None
    assert all(isinstance(v, (str, int, float, bool, type(None))) for v in d.values())


def test_kickoff_conversion_eastern_to_utc_and_team_alias():
    sched = pd.DataFrame(
        [
            {"season": 2026, "week": 12, "gameday": "2026-11-29", "gametime": "13:00", "home_team": "CIN", "away_team": "NO"},
            {"season": 2026, "week": 12, "gameday": "2026-11-29", "gametime": "16:25", "home_team": "LA", "away_team": "GB"},
            {"season": 2026, "week": 11, "gameday": "2026-11-22", "gametime": "13:00", "home_team": "KC", "away_team": "DEN"},
        ]
    )
    k = kickoff_utc_by_game(sched, season=2026, week=12)
    assert k[("CIN", "NO")] == "2026-11-29T18:00:00Z"  # 13:00 EST = 18:00Z
    assert ("LAR", "GB") in k and ("KC", "DEN") not in k  # nflverse "LA" -> pipeline "LAR"; other weeks excluded


def test_games_from_pool_dedupes():
    pool = [{"stack_context": {"home_team": "CIN", "away_team": "NO"}}, {"stack_context": {"home_team": "CIN", "away_team": "NO"}}, {"stack_context": None}]
    assert games_from_pool(pool) == [("CIN", "NO")]


def test_missing_outdoor_weather_warns_loudly_but_indoor_does_not():
    games = [("CIN", "NO"), ("MIN", "ATL"), ("BUF", "KC")]
    kickoffs = {("CIN", "NO"): "2026-11-29T18:00:00Z", ("MIN", "ATL"): "2026-11-29T18:00:00Z"}  # BUF@KC has no kickoff

    def fetch(home, kickoff):
        if home == "CIN":
            raise RuntimeError("api down")
        return neutral_reading(home, kickoff, reason="dome")

    msgs: list[str] = []
    out = fetch_weather_for_slate(games, kickoffs, fetch=fetch, emit=msgs.append)
    assert set(out) == {"MIN"} and out["MIN"]["is_indoor"] is True
    assert len(msgs) == 1 and "NO@CIN" in msgs[0] and "KC@BUF" in msgs[0] and "ATL@MIN" not in msgs[0]


def test_no_warning_when_every_outdoor_game_has_a_reading():
    msgs: list[str] = []
    out = fetch_weather_for_slate([("CIN", "NO")], {("CIN", "NO"): "2026-11-29T18:00:00Z"}, fetch=lambda h, k: _reading(wind_mph=21.0, has_precipitation=True), emit=msgs.append)
    assert out["CIN"]["severity"] == "severe" and msgs == []


def test_nws_chance_weights_the_precipitation_term_when_open_meteo_shows_none():
    # week 13 MIA@DEN: Open-Meteo dry, NWS "Chance Snow Showers" 47%
    r = _reading(wind_mph=3.0, has_precipitation=False, precipitation_band="none", nws_precipitation_probability_pct=47.0)
    assert precip_probability(r) == 0.47 and expected_proe_shift(r) == round(-3.186 * 0.47, 2)
    assert severity(_reading(wind_mph=3.0, has_precipitation=False, precipitation_band="none", nws_precipitation_probability_pct=60.0)) == "notable"
    assert severity(_reading(wind_mph=3.0, has_precipitation=False, precipitation_band="none", nws_precipitation_probability_pct=20.0)) == "none"
    # Open-Meteo wet wins outright: full term regardless of a low NWS number; no NWS figure and no rain = no term
    assert precip_probability(_reading(precipitation_band="light_rain", nws_precipitation_probability_pct=10.0)) == 1.0
    assert precip_probability(_reading(has_precipitation=False, precipitation_band="none", nws_precipitation_probability_pct=None)) == 0.0
    assert weather_packet_dict(r)["precip_probability"] == 0.47


def test_failed_nws_leg_is_carried_forward_from_the_last_logged_look_and_named():
    from nfl_dfs.tracking.weather_log import WeatherLogRow

    prior = WeatherLogRow(2026, 13, "BUF@NE", "NE", "BUF", "2026-12-02T23:00:00Z", "2026-12-06T18:00:00Z", "build", False, 38.0, 6.0, "none", False,
                          "Mostly Sunny", 8.0, -0.4, None, "none")
    blank = _reading(wind_mph=6.0, has_precipitation=False, precipitation_band="none")  # NWS timed out: no forecast text, no chance
    msgs: list[str] = []
    out = fetch_weather_for_slate([("NE", "BUF")], {("NE", "BUF"): "2026-12-06T18:00:00Z"}, fetch=lambda h, k: blank, emit=msgs.append, carry_forward=lambda h, a: prior)
    assert out["NE"]["nws_short_forecast"] == "Mostly Sunny" and out["NE"]["nws_precipitation_probability_pct"] == 8.0
    assert any("carried the earlier logged NWS forecast forward" in m and "BUF@NE" in m for m in msgs)
    # no prior look (or no carry_forward) -> unchanged, nothing invented
    assert fetch_weather_for_slate([("NE", "BUF")], {("NE", "BUF"): "2026-12-06T18:00:00Z"}, fetch=lambda h, k: blank, emit=lambda m: None, carry_forward=lambda h, a: None)["NE"]["nws_short_forecast"] is None
    assert fetch_weather_for_slate([("NE", "BUF")], {("NE", "BUF"): "2026-12-06T18:00:00Z"}, fetch=lambda h, k: blank, emit=lambda m: None)["NE"]["nws_short_forecast"] is None
    # a reading that already has NWS is never overwritten
    live = _reading(wind_mph=6.0, has_precipitation=False, precipitation_band="none", nws_short_forecast="Rain", nws_precipitation_probability_pct=90.0)
    assert fetch_weather_for_slate([("NE", "BUF")], {("NE", "BUF"): "2026-12-06T18:00:00Z"}, fetch=lambda h, k: live, emit=lambda m: None, carry_forward=lambda h, a: prior)["NE"]["nws_short_forecast"] == "Rain"


def test_nws_pull_retries_transient_failures_before_giving_up():
    from datetime import datetime as dt

    from nfl_dfs.ingestion.weather import fetch_nws_window

    class Boom(Exception):
        pass

    calls = {"n": 0}

    class Sess:
        def get(self, *a, **k):
            calls["n"] += 1
            raise Boom("timeout")

    sleeps: list[float] = []
    import warnings

    with warnings.catch_warnings(record=True) as w:
        warnings.simplefilter("always")
        assert fetch_nws_window(39.1, -84.5, dt(2026, 12, 6, 18), session=Sess(), attempts=3, sleep=sleeps.append) is None
    assert calls["n"] == 3 and len(sleeps) == 2 and any("3 attempt" in str(x.message) for x in w)  # tried 3 times, paused between, warned once at the end
