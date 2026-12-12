from datetime import datetime, timezone

import pandas as pd

from nfl_dfs.build.evidence.weather_input import log_slate_weather
from nfl_dfs.tracking.postmortem_renderer import _render_weather_check
from nfl_dfs.tracking.weather_log import (
    append_rows,
    final_forecast_by_game,
    game_outcomes,
    model_check,
    parse_actual_weather,
    read_log,
    row_from_packet_weather,
    score_weather,
    total_lines_by_game,
)

KICK = "2026-11-29T18:00:00Z"


def _w(shift=-5.6, sev="severe", wind=21.0, band="moderate_rain", wet=True, indoor=False):
    return {"is_indoor": indoor, "temperature_f": 52.0, "wind_mph": wind, "precipitation_band": band, "has_precipitation": wet, "expected_proe_shift": shift,
            "severity": sev, "precip_intensity_scale": 1.0, "nws_short_forecast": "Rain", "nws_precipitation_probability_pct": 80.0}


def _row(home="CIN", away="NO", at="2026-11-29T12:00:00Z", source="build", **kw):
    now = datetime.strptime(at, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    return row_from_packet_weather(2026, 12, home, away, KICK, _w(**kw), source=source, now=now)


def test_append_only_roundtrip_keeps_every_look_and_skips_exact_repeats(tmp_path):
    p = tmp_path / "w.csv"
    assert append_rows([_row(at="2026-11-27T12:00:00Z"), _row(at="2026-11-29T12:00:00Z", wind=8.0)], path=p) == 2
    assert append_rows([_row(at="2026-11-29T12:00:00Z", wind=8.0)], path=p) == 0  # same game/time/source: a same-second re-run
    rows = read_log(path=p, season=2026, week=12)
    assert len(rows) == 2 and rows[0].wind_mph == 21.0 and rows[1].wind_mph == 8.0 and rows[0].precipitation_band == "moderate_rain" and rows[0].is_indoor is False
    assert read_log(path=p, week=99) == []


def test_final_forecast_is_the_last_look_at_or_before_kickoff():
    early, late, after = _row(at="2026-11-27T12:00:00Z", wind=5.0), _row(at="2026-11-29T12:00:00Z", wind=21.0), _row(at="2026-11-29T20:00:00Z", wind=1.0)
    assert final_forecast_by_game([early, late, after])["NO@CIN"].wind_mph == 21.0  # the post-kickoff look is not a forecast
    assert final_forecast_by_game([after])["NO@CIN"].wind_mph == 1.0  # only fallback when nothing earlier exists


def test_parse_actual_weather():
    a = parse_actual_weather("Rain Temp: 52° F, Humidity: 78%, Wind: SE 21 mph")
    assert a["temp"] == 52.0 and a["wind"] == 21.0 and a["wet"] is True
    assert parse_actual_weather("Sunny Temp: 70° F, Humidity: 40%, Wind: N 5 mph")["wet"] is False
    assert parse_actual_weather(None)["text"] is None


def _pbp():
    rows = []
    for gid, home, away, hs, as_, wx, oe in (("g1", "CIN", "NO", 19, 9, "Rain Temp: 52° F, Humidity: 78%, Wind: SE 21 mph", -6.0),
                                              ("g2", "LA", "GB", 26, 13, "Clear Temp: 71° F, Humidity: 43%, Wind: SW 3 mph", 1.0),
                                              ("g3", "KC", "DEN", 20, 17, "Sunny Temp: 60° F, Humidity: 40%, Wind: N 4 mph", 1.0)):
        for i in range(6):
            rows.append({"week": 12, "game_id": gid, "home_team": home, "away_team": away, "posteam": home, "play_type": "pass" if i % 2 else "run", "pass_attempt": i % 2,
                         "pass_oe": oe, "home_score": hs, "away_score": as_, "weather": wx, "roof": "outdoors"})
    return pd.DataFrame(rows)


def test_outcomes_normalize_team_codes_and_compute_vs_line():
    sched = pd.DataFrame([{"season": 2026, "week": 12, "home_team": "LA", "away_team": "GB", "total_line": 43.5}, {"season": 2026, "week": 12, "home_team": "CIN", "away_team": "NO", "total_line": 47.5}])
    lines = total_lines_by_game(sched, season=2026, week=12)
    o = game_outcomes(_pbp(), week=12, total_lines=lines).set_index("game_id")
    assert "GB@LAR" in o.index  # pbp "LA" -> pipeline "LAR", so it joins the log
    assert o.loc["NO@CIN", "vs_line"] == (19 + 9) - 47.5 and o.loc["NO@CIN", "pass_attempts"] == 3


def test_score_and_model_check_compare_expected_with_realized_shift():
    sched = pd.DataFrame([{"season": 2026, "week": 12, "home_team": "CIN", "away_team": "NO", "total_line": 47.5}])
    outcomes = game_outcomes(_pbp(), week=12, total_lines=total_lines_by_game(sched, season=2026, week=12))
    checks = score_weather([_row(), _row(home="KC", away="DEN", shift=0.0, sev="none", wind=4.0, band=None, wet=False)], outcomes, baseline=1.0)
    by = {c.game_id: c for c in checks}
    assert by["NO@CIN"].actual_shift == -7.0 and by["NO@CIN"].wind_error == 0.0 and by["NO@CIN"].wet_forecast_right is True
    rows = {r["severity"]: r for r in model_check(checks)}
    assert rows["severe"]["expected_shift"] == -5.6 and rows["severe"]["actual_shift"] == -7.0 and rows["none"]["actual_shift"] == 0.0
    html_ = _render_weather_check(tuple(checks), 1.0, 12, 1)
    assert "NO@CIN" in html_ and "-7.0" in html_ and "Model check" in html_


def test_empty_state_explains_how_forecasts_get_logged():
    assert "log_weather.py" in _render_weather_check((), None, 12, 0)


def test_logging_failure_never_breaks_a_build(tmp_path):
    msgs = []
    bad = tmp_path / "nope"  # a directory where the csv should be
    bad.mkdir()
    n = log_slate_weather({"CIN": _w()}, [("CIN", "NO")], {("CIN", "NO"): KICK}, season=2026, week=12, source="build", emit=msgs.append, path=bad)
    assert n == 0 and any("NOT kept" in m for m in msgs)
    ok = log_slate_weather({"CIN": _w()}, [("CIN", "NO"), ("MIN", "ATL")], {("CIN", "NO"): KICK}, season=2026, week=12, source="build", emit=msgs.append, path=tmp_path / "w.csv")
    assert ok == 1  # MIN@ATL has no reading/kickoff, so it is simply not logged


def test_parse_actual_weather_handles_nan_and_none():
    # pandas fills a missing weather string with NaN (a float), which previously crashed re.search.
    for missing in (None, "", float("nan")):
        assert parse_actual_weather(missing) == {"temp": None, "wind": None, "wet": None, "text": None}
