from nfl_dfs.storage.agent_results_store import AgentResultRow
from nfl_dfs.storage.stack_environment_store import read_stack_environments, save_stack_environments
from nfl_dfs.tracking.stack_environment import analyst_game_read, build_stack_environment_rows, primary_stack_team


def _row(players, agent="chalk_pivot", name="Chalk Pivot"):
    return AgentResultRow(season=2026, week=15, agent_id=agent, strategy_name=name, proj_total=140.0, salary=50000, players=tuple(players))


def _pool():
    mk = lambda t, o, imp: {"team": t, "opponent_team_this_week": o, "implied_total": imp}
    # three games: CAR@CIN 55.5, AAA@BBB 40, CCC@DDD 44
    return [mk("CAR", "CIN", 26.0), mk("CIN", "CAR", 29.5), mk("AAA", "BBB", 20.0), mk("BBB", "AAA", 20.0), mk("CCC", "DDD", 22.0), mk("DDD", "CCC", 22.0)]


def _thesis():
    b = lambda i, p, ts, res=False, d="d": {"branch_id": i, "prob": p, "total_shift": ts, "is_residual": res, "description": d}
    return {"CIN@CAR": {"branches": [b("b0", 0.09, 4.0), b("b1", 0.22, -3.0), b("b2", 0.18, 1.0, d="slow"), b("b3", 0.41, -1.0, d="middling"), b("res", 0.10, 0.0, True)]}}


def test_primary_stack_needs_three_and_ignores_dst_and_breaks_ties_to_the_qb_team():
    assert primary_stack_team(("A (QB-CAR)", "B (WR-CAR)", "C (TE-CAR)", "D (RB-CIN)", "Panthers (DST-CAR)")) == ("CAR", 3)
    assert primary_stack_team(("A (QB-CAR)", "B (WR-CAR)", "D (RB-CIN)", "E (WR-CIN)", "Panthers (DST-CAR)")) == (None, 2)  # DST is not a stack piece
    tie = ("A (QB-ARI)", "B (WR-ARI)", "C (TE-ARI)", "D (RB-NO)", "E (WR-NO)", "F (TE-NO)")
    assert primary_stack_team(tie) == ("ARI", 3)  # tied 3-3: the QB's team


def test_rows_carry_implied_totals_game_total_and_rank_among_slate_games():
    r = _row(["A (QB-CAR)", "B (WR-CAR)", "C (TE-CAR)", "D (RB-CIN)"])
    (e,) = build_stack_environment_rows([r], _pool(), source="build", theses=_thesis())
    assert (e.stack_team, e.opp_team, e.stack_size) == ("CAR", "CIN", 3)
    assert e.stack_implied_total == 26.0 and e.opp_implied_total == 29.5 and e.game_implied_total == 55.5
    assert e.game_total_rank == 1 and e.n_games == 3


def test_analyst_read_is_the_branch_mass_above_the_line_and_by_two_plus_points():
    up, big, top = analyst_game_read(_thesis(), "CAR", "CIN")
    assert up == 0.27 and big == 0.09  # b0 (+4) and b2 (+1) are up; only b0 is up by 2+
    assert top.startswith("b3 41%") and "middling" in top
    assert analyst_game_read(_thesis(), "AAA", "BBB") == (None, None, None)  # no thesis for that game
    assert analyst_game_read(None, "CAR", "CIN") == (None, None, None)


def test_a_lineup_without_a_stack_is_logged_blank_not_dropped():
    (e,) = build_stack_environment_rows([_row(["A (QB-CAR)", "B (WR-CIN)"])], _pool(), source="build")
    assert e.stack_team is None and e.game_implied_total is None and e.stack_size == 1


def test_store_is_idempotent_and_the_first_row_written_wins(tmp_path):
    p = tmp_path / "env.csv"
    r = _row(["A (QB-CAR)", "B (WR-CAR)", "C (TE-CAR)"])
    (build,) = build_stack_environment_rows([r], _pool(), source="build", theses=_thesis())
    (later,) = build_stack_environment_rows([r], _pool(), source="reconstructed")
    save_stack_environments([build], path=p)
    save_stack_environments([later, build], path=p)
    got = read_stack_environments(path=p)
    assert len(got) == 1 and got[0].source == "build" and got[0].analyst_p_total_big_up == 0.09
    assert save_stack_environments([], path=p) is None
