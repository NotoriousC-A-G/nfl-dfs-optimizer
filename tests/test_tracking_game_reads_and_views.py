import pandas as pd

from nfl_dfs.dashboard.panels import render_build_panel, render_reads_block
from nfl_dfs.tracking.game_reads import question_calibration, resolve_game_reads
from nfl_dfs.tracking.learning import Adjustment, LearningInputs, read_adjustments
from nfl_dfs.tracking.postmortem_renderer import _render_call_ledger, _render_game_reads, _render_learning_loop
from nfl_dfs.tracking.rygl_ledger import LedgerCall, ScoredCall


def _artifact():
    return {
        "season": 2026,
        "week": 7,
        "theses": {
            "BBB@AAA": {
                "headline": "AAA wins and BBB gets sacked",
                "questions": [
                    {"question_id": "q1", "text": "BBB sack rate >= 9%?", "metric": "sack_rate", "source_field": "units.BBB.sack_rate", "threshold": 0.09, "direction": "gte"},
                    {"question_id": "q2", "text": "AAA leads entering Q4?", "metric": "lead_at_q4", "source_field": "units.AAA.lead_at_q4", "threshold": 0.5, "direction": "gte"},
                ],
                "marginals": [{"question_id": "q1", "anchor": 0.25, "adjusted": 0.30}, {"question_id": "q2", "anchor": 0.7, "adjusted": 0.7}],
                "branches": [
                    {"branch_id": "b0", "prob": 0.2, "answers": [["q1", True], ["q2", True]], "description": "sacks and lead"},
                    {"branch_id": "b1", "prob": 0.1, "answers": [["q1", True], ["q2", False]], "description": "sacks, no lead"},
                    {"branch_id": "b2", "prob": 0.5, "answers": [["q1", False], ["q2", True]], "description": "clean and lead"},
                    {"branch_id": "b3", "prob": 0.2, "answers": [["q1", False], ["q2", False]], "description": "clean, no lead"},
                    {"branch_id": "res", "prob": 0.0, "is_residual": True, "answers": [], "description": ""},
                ],
                "player_outcomes": [],
            }
        },
    }


def _tg(sack=0.12, lead=1.0):
    return pd.DataFrame([{"week": 7, "team": "BBB", "sack_rate": sack, "lead_at_q4": float("nan")}, {"week": 7, "team": "AAA", "sack_rate": 0.02, "lead_at_q4": lead}])


def test_questions_resolve_and_the_realized_branch_is_found():
    (g,) = resolve_game_reads(_artifact(), _tg(), week=7, weather_text_by_home={"AAA": "Rain Temp: 52"})
    assert [q.hit for q in g.questions] == [True, True] and g.unresolved_questions == 0
    assert g.realized_prob == 0.2 and [b.branch_id for b in g.branches if b.realized] == ["b0"]
    assert g.actual_weather == "Rain Temp: 52" and g.questions[1].is_lead and not g.questions[0].is_lead


def test_unresolvable_question_means_no_realized_branch_not_a_guess():
    tg = _tg().drop(columns=["lead_at_q4"])
    (g,) = resolve_game_reads(_artifact(), tg, week=7)
    assert len(g.questions) == 1 and g.unresolved_questions == 1 and g.realized_prob is None and not any(b.realized for b in g.branches)


def test_calibration_splits_lead_and_event_questions():
    reads = {7: resolve_game_reads(_artifact(), _tg(), week=7)}
    (row,) = question_calibration(reads)
    assert row["lead_n"] == 1 and row["event_n"] == 1 and row["event_stated"] == 0.30 and row["event_real"] == 1.0
    assert abs(row["brier_adjusted"] - ((0.30 - 1) ** 2 + (0.7 - 1) ** 2) / 2) < 1e-9


def _call(color="green", mult=1.2):
    return LedgerCall(2026, 7, "analyst", "p1", "Alpha", "AAA", "WR", color, mult, 1.4, 10.0, "BBB@AAA", "because script")


def test_postmortem_sections_render_calls_reads_and_the_change_markers(tmp_path):
    reads = {7: resolve_game_reads(_artifact(), _tg(), week=7)}
    sc = ScoredCall(_call(), 8.0, 10.0, 0.8, -2.0, False, False)
    learning = LearningInputs((sc,), reads, tuple(question_calibration(reads)))
    adj = (Adjustment("2026-12-02", 8, "a finding", "we changed X", "PR 1", "watch Y"),)
    assert "Alpha" in _render_call_ledger(learning, 7) and "because script" in _render_call_ledger(learning, 7)
    assert "what happened" in _render_game_reads(reads[7], 7) and "AAA@BBB".split("@")[0] in _render_game_reads(reads[7], 7)
    loop = _render_learning_loop(learning, adj, {7: 123.4})
    assert "we changed X" in loop and "watch Y" in loop and "123.4" in loop and "Week 8 onward" in loop
    assert _render_call_ledger(None, 7) == "" and _render_game_reads(None, 7) == "" and _render_learning_loop(None, (), None) == ""


def test_adjustments_log_file_parses():
    rows = read_adjustments()
    assert rows and all(isinstance(a.effective_week, int) and a.change for a in rows)


def test_pregame_panel_shows_call_chips_weather_and_flags_a_missing_reading():
    build = {**_artifact(), "created_at": "2026-10-25T12:00:00", "snapshot_filename": "x.json", "expert": {"unavailable": {}, "portfolio_notes": ""}, "agents": {},
             "weather": {"BBB@AAA": {"is_indoor": False, "temperature_f": 52.0, "wind_mph": 21.0, "precipitation_band": "heavy_rain", "has_precipitation": True,
                                     "expected_proe_shift": -7.9, "severity": "severe"}}}
    html_ = render_reads_block(build, {"p1": _call()}, {})
    assert "heavy rain" in html_ and "-7.9" in html_ and "severe" in html_ and "Alpha 1.20x" in html_ and "sacks and lead" not in html_.split("<ul>")[0]
    missing = render_reads_block({**build, "weather": {}}, {}, {})
    assert "NOT AVAILABLE" in missing
    assert "Pre-game reads" in render_build_panel(build, {}, None, {"p1": _call()})
