"""Backtest the bring-back cost diagnostic on every logged lineup (weeks 2-13, `agent_results.csv`).

    PYTHONPATH=. .venv/bin/python scripts/bring_back_cost_backtest.py

Approximation of `optimizer/bring_back_cost.py` (past build records keep no pools/values, so the real twin cannot be re-solved): the twin is a
ONE-SWAP counterfactual -- keep every other player, replace each bring-back with the best-projected same-position player who is not on the QB's
opponent and fits under the cap. Cost = twin projection - lineup projection (snapshot projections both sides). Compares bring-back vs
non-bring-back lineups on actual DK score and relates cost bucket to the actual-score change. NOT part of `pytest`.
"""
from __future__ import annotations

import glob
import itertools
import json
import re
from collections import defaultdict
from pathlib import Path

import pandas as pd

from nfl_dfs.optimizer.bring_back_cost import bucket

CAP = 50_000


def load_week_pool(week: int) -> list[dict]:
    files = sorted(glob.glob(f"data/snapshots/2026-{week:02d}_*.json"))
    if not files:
        return []
    out = []
    for p in json.loads(Path(files[-1]).read_text())["player_pool"]:
        if p.get("salary") and p.get("projection") is not None:
            out.append({"name": p["identity"]["display_name"], "team": p["team"], "pos": p["position"], "sal": p["salary"],
                        "proj": p["projection"], "opp": p.get("opponent_team_this_week")})
    return out


def parse(players: str) -> list[tuple[str, str, str]]:
    out = []
    for s in players.split("|"):
        m = re.match(r"(.+) \((\w+)-(\w+)\)$", s.strip())
        if m:
            out.append((m.group(1), m.group(2), m.group(3)))  # name, slot, team
    return out


def norm(n: str) -> str:
    return re.sub(r"[^a-z]", "", n.lower().replace("jr.", "").replace("sr.", ""))


def main() -> None:
    res = pd.read_csv("data/agent-performance/agent_results.csv")
    rows = []
    for week, grp in res.groupby("week"):
        pool = load_week_pool(int(week))
        if not pool:
            continue
        idx = {(norm(p["name"]), p["team"]): p for p in pool}
        opp_of = {p["team"]: p["opp"] for p in pool if p["opp"]}
        for _, r in grp.iterrows():
            pl = parse(r.players)
            found = [(idx.get((norm(n), t)), slot, t) for n, slot, t in pl]
            if any(f is None for f, _, _ in found) or len(found) != 9:
                continue
            qb = next((f for f, s, _ in found if s == "QB"), None)
            if qb is None:
                continue
            bbs = [f for f, s, t in found if f["pos"] in ("RB", "WR", "TE") and opp_of.get(qb["team"]) == t]
            proj = sum(f["proj"] for f, _, _ in found)
            cost = None
            if bbs:
                have = {id(f) for f, _, _ in found}
                rest_sal = sum(f["sal"] for f, _, _ in found) - sum(b["sal"] for b in bbs)
                cands = {b["pos"]: [] for b in bbs}
                for p in pool:
                    if p["pos"] in cands and id(p) not in have and p["team"] != opp_of.get(qb["team"]):
                        cands[p["pos"]].append(p)
                best = None
                slots = [sorted(cands[b["pos"]], key=lambda p: -p["proj"])[:40] for b in bbs]
                for combo in itertools.product(*slots):
                    if len({id(c) for c in combo}) < len(combo):
                        continue
                    if rest_sal + sum(c["sal"] for c in combo) <= CAP:
                        v = sum(c["proj"] for c in combo)
                        best = v if best is None or v > best else best
                if best is not None:
                    cost = best - sum(b["proj"] for b in bbs)
            rows.append({"week": int(week), "agent": r.agent_id, "actual": r.total_dk_score, "proj": proj, "n_bb": len(bbs), "cost": cost,
                         "bucket": bucket(cost) if cost is not None else ("no bring-back" if not bbs else "unknown")})
    df = pd.DataFrame(rows)
    print(f"{len(df)} lineups matched to snapshots (weeks {sorted(df.week.unique())})\n")
    df["has_bb"] = df.n_bb > 0
    print("By bring-back presence (all lineups):\n", df.groupby("has_bb").agg(n=("actual", "size"), actual=("actual", "mean"), proj=("proj", "mean")).round(2), "\n")
    print("By source:\n", df.assign(src=df.agent.where(df.agent == "operator", "agents")).groupby(["src", "has_bb"]).agg(
        n=("actual", "size"), actual=("actual", "mean"), proj=("proj", "mean")).round(2), "\n")
    bb = df[df.has_bb & df.cost.notna()].copy()
    bb["actual_vs_proj"] = bb.actual - bb.proj
    print("By cost bucket (bring-back lineups):\n", bb.groupby("bucket").agg(n=("actual", "size"), mean_cost=("cost", "mean"), actual=("actual", "mean"),
          actual_vs_proj=("actual_vs_proj", "mean")).round(2), "\n")
    print("Non-bring-back baseline actual-vs-proj:", round((df[~df.has_bb].actual - df[~df.has_bb].proj).mean(), 2))


if __name__ == "__main__":
    main()
