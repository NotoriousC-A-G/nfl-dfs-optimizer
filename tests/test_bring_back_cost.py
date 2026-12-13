from dataclasses import replace

from nfl_dfs.build.pool.contracts import BuildThesis, Pool, PoolEntry, PoolRules
from nfl_dfs.optimizer.bring_back_cost import bring_backs_in, bucket, price_bring_back
from nfl_dfs.optimizer.pool_solve import build_agent_lineups
from tests.test_pool_solve import GAME, OPP, THESIS, _projections, _values


def _pool(projs, rules=PoolRules(min_core=0)):
    return Pool(1, "a", THESIS, tuple(PoolEntry(p.canonical_id, "eligible", "") for p in projs), rules)


def _solve(projs, rules):
    return build_agent_lineups(_pool(projs, rules), projs, _values(projs), n=1, opponent_of=OPP, game_id_by_team=GAME).lineups[0]


def test_buckets_follow_the_article():
    assert [bucket(x) for x in (-1.0, 0.0, 0.5, 1.0, 1.5, 2.5, 3.5)] == [
        "free correlation", "free correlation", "acceptable sacrifice", "acceptable sacrifice",
        "needs a compelling narrative", "probably doing more harm than good", "borderline irrational confidence"]


def test_a_lineup_without_a_bring_back_is_not_priced():
    projs = _projections()
    lu = _solve(projs, PoolRules(min_core=0, forbid_pass_catcher_bring_back=True, forbid_rb_bring_back=True))
    assert bring_backs_in(lu, OPP) == ()
    assert price_bring_back(lu, OPP, lambda: lu) is None


def test_a_projection_dominant_bring_back_is_free_and_a_costly_one_is_priced():
    projs = [replace(p, blended_projection=40.0) if p.canonical_id == "wr2_T2" else replace(p, blended_projection=5.0) if p.canonical_id == "qb_T2" else p for p in _projections()]
    loose = _solve(projs, PoolRules(min_core=0))
    twin = lambda: _solve(projs, PoolRules(min_core=0, forbid_pass_catcher_bring_back=True, forbid_rb_bring_back=True))
    cost = price_bring_back(loose, OPP, twin)
    assert "WR2 T2" in cost.bring_backs
    assert cost.points_sacrificed <= 0 and cost.label == "free correlation"
    # a forced worse twin shows up as a sacrifice
    worse = replace(loose, total_projected_points=loose.total_projected_points + 2.5)
    assert price_bring_back(loose, OPP, lambda: worse).label == "probably doing more harm than good"


def test_a_twin_that_cannot_be_built_is_reported_unknown_never_raised():
    projs = _projections()
    lu = _solve(projs, PoolRules(min_core=0))
    held = next(p for p in projs if p.team == OPP[lu.core_stack_team])
    forced = replace(lu, players=lu.players + (held,)) if not bring_backs_in(lu, OPP) else lu
    def boom():
        raise RuntimeError("infeasible")
    result = price_bring_back(forced, OPP, boom)
    if result is not None:
        assert result.points_sacrificed is None and result.label == "unknown"


def test_a_declared_bring_back_makes_the_twin_infeasible_unless_it_is_dropped_from_the_required_stack():
    import pytest
    from nfl_dfs.optimizer.bring_back_cost import bring_back_ids_in
    from nfl_dfs.optimizer.pool_solve import PoolBuildFailure
    projs = [replace(p, blended_projection=40.0) if p.canonical_id == "wr2_T2" else replace(p, blended_projection=5.0) if p.canonical_id == "qb_T2" else p for p in _projections()]
    strict = PoolRules(min_core=0, forbid_pass_catcher_bring_back=True, forbid_rb_bring_back=True)
    loose = _solve(projs, PoolRules(min_core=0))
    declared = bring_back_ids_in(loose, OPP)
    assert "wr2_T2" in declared
    qb = next(p.canonical_id for p in loose.players if p.position == "QB")
    required = (qb, "wr2_T2")
    with pytest.raises(PoolBuildFailure):  # the old twin: the bet itself is required while bring-backs are forbidden
        build_agent_lineups(_pool(projs, strict), projs, _values(projs), n=1, opponent_of=OPP, game_id_by_team=GAME, required_ids=required)
    twin = build_agent_lineups(_pool(projs, strict), projs, _values(projs), n=1, opponent_of=OPP, game_id_by_team=GAME,
                               required_ids=tuple(c for c in required if c not in declared)).lineups[0]
    cost = price_bring_back(loose, OPP, lambda: twin, declared=("WR2 T2",))
    assert cost.points_sacrificed is not None and "declared bet: WR2 T2" in cost.summary()
