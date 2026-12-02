from nfl_dfs.tracking.rygl_ledger import (
    LedgerCall,
    color_for,
    derive_analyst_calls,
    pick_final_artifact,
    rank_by_position,
    read_ledger,
    save_calls,
    score_calls,
    summarize,
)


def _pool():
    def row(cid, name, pos, team, proj):
        return {"identity": {"canonical_id": cid, "display_name": name}, "position": pos, "team": team, "projection": proj}

    return [row("a", "Alpha", "WR", "AAA", 10.0), row("b", "Bravo", "RB", "AAA", 12.0), row("c", "Charlie", "WR", "BBB", 8.0)]


def _artifact():
    return {
        "season": 2026,
        "week": 7,
        "exit_code": 0,
        "created_at": "2026-10-25T00:00:00",
        "theses": {
            "BBB@AAA": {
                "branches": [
                    {"branch_id": "b0", "prob": 0.6, "player_outcomes": [{"canonical_id": "a", "mean_mult": 1.2, "q90_mult": 1.5, "reason": "script"}]},
                    {"branch_id": "b1", "prob": 0.3, "player_outcomes": [{"canonical_id": "a", "mean_mult": 1.0, "q90_mult": 1.1, "reason": "flat"}, {"canonical_id": "c", "mean_mult": 0.9, "q90_mult": 1.0, "reason": "fade"}]},
                    {"branch_id": "res", "prob": 0.1, "is_residual": True, "player_outcomes": []},
                ]
            }
        },
    }


def test_color_thresholds():
    assert color_for(1.2) == "green" and color_for(0.8) == "red" and color_for(1.0) == "yellow"


def test_expected_mult_is_probability_weighted_and_absent_branches_count_as_one():
    calls = {c.canonical_id: c for c in derive_analyst_calls(_artifact(), _pool())}
    assert set(calls) == {"a", "c"}  # b is never mentioned, so no call
    assert abs(calls["a"].expected_mult - (0.6 * 1.2 + 0.3 * 1.0 + 0.1 * 1.0)) < 1e-6  # 1.12
    assert calls["a"].color == "green"
    # c is only in b1 (p=.3, 0.8); the other 0.7 of probability says nothing -> 1.0
    assert abs(calls["c"].expected_mult - (0.3 * 0.9 + 0.7)) < 1e-6  # 0.97
    assert calls["a"].rationale == "script" and calls["a"].vendor_proj == 10.0


def test_pick_final_artifact_prefers_clean_runs_with_most_theses():
    small = {"exit_code": 0, "created_at": "2", "theses": {"x": {}}}
    big = {"exit_code": 0, "created_at": "1", "theses": {"x": {}, "y": {}}}
    failed = {"exit_code": 2, "created_at": "3", "theses": {"x": {}, "y": {}, "z": {}}}
    assert pick_final_artifact([small, big, failed]) is big
    assert pick_final_artifact([failed]) is None


def test_save_is_first_call_wins_and_idempotent(tmp_path):
    path = tmp_path / "ledger.csv"
    calls = derive_analyst_calls(_artifact(), _pool())
    assert len(save_calls(calls, path=path)) == 2
    changed = [LedgerCall(c.season, c.week, c.source, c.canonical_id, c.name, c.team, c.position, "red", 0.5, 0.6, c.vendor_proj, c.game_id, "hindsight") for c in calls]
    assert save_calls(changed, path=path) == []  # re-logging after the games cannot rewrite a call
    stored = read_ledger(path=path)
    assert len(stored) == 2 and all(c.rationale != "hindsight" for c in stored)
    assert read_ledger(path=path, week=99) == []


def test_scoring_excludes_players_without_a_result_instead_of_zeroing_them():
    calls = derive_analyst_calls(_artifact(), _pool())
    actual = {7: {"a": 15.0}}  # c has no settled score
    ranks = {(7, "WR"): rank_by_position(actual[7], _pool())["WR"]}
    scored, missing = score_calls(calls, actual, ranks)
    assert missing == 1 and len(scored) == 1
    s = scored[0]
    assert s.call.canonical_id == "a" and abs(s.ratio - 1.5) < 1e-9 and abs(s.err - 5.0) < 1e-9 and s.top5
    assert s.beat_q90  # 15.0 >= q90 (0.6*1.5+0.3*1.1+0.1*1.0=1.33) * 10 = 13.3


def test_summarize_groups_by_colour():
    calls = derive_analyst_calls(_artifact(), _pool())
    scored, _ = score_calls(calls, {7: {"a": 10.0, "c": 4.0}})
    rows = {r["group"]: r for r in summarize(scored)}
    assert rows["green"]["n"] == 1 and abs(rows["green"]["mean_ratio"] - 1.0) < 1e-9
    assert rows["yellow"]["n"] == 1 and abs(rows["yellow"]["mean_ratio"] - 0.5) < 1e-9
