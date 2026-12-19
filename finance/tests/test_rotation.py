#!/usr/bin/env python3
"""Offline tests for cross-sectional ranks (spec_inputs.cross_rank) and the rotation book."""
import json
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from finance.compute import backtest, rotation, screen, spec_inputs, strategy, ta
from finance.tests.harness import check, run

pd = ta.pd
np = ta.np
FEE = 0.00125


def path_frame(closes, start="2022-01-03"):
    idx = pd.date_range(start, periods=len(closes), freq="B")
    close = pd.Series([float(c) for c in closes], index=idx)
    return pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close,
                         "Volume": 1000.0}, index=idx)


def rot_spec(top_k=1, every=20, signal=None, **rotation_extra):
    spec = {"name": "rot", "inputs": {"ranks": {"mom": {"score": [{"column": "roc20", "weight": 1}]}}},
            "rotation": {"rank": "mom", "every": every, "top_k": top_k, **rotation_extra}}
    if signal:
        spec["entry"] = {"signal": signal}
    return spec


def simulate(frames, spec, capital=100000):
    extras, gaps = spec_inputs.build(frames, spec, strategy.expressions(spec), 2)
    return rotation.simulate(frames, spec, extras, capital, FEE)


def test_cross_rank():
    n = 60
    frames = {"FAST": path_frame(np.linspace(100, 200, n)), "MID": path_frame(np.linspace(100, 150, n)),
              "SLOW": path_frame(np.linspace(100, 110, n))}
    ranks = spec_inputs.cross_rank(frames, [("roc20", 1.0)])
    last = {s: (r["rank"].iloc[-1], r["pct"].iloc[-1]) for s, r in ranks.items()}
    check("the highest score ranks 1", last["FAST"] == (1.0, 1 / 3), last)
    check("the lowest ranks last with pct 1", last["SLOW"] == (3.0, 1.0), last)
    check("no rank before the score has history", pd.isna(ranks["FAST"]["rank"].iloc[10]))
    flipped = spec_inputs.cross_rank(frames, [("roc20", -1.0)])
    check("a negative weight ranks low scores first", flipped["SLOW"]["rank"].iloc[-1] == 1.0)
    short = {**frames, "NEW": path_frame(np.linspace(100, 400, 30), start=str(frames["FAST"].index[30].date()))}
    ranks = spec_inputs.cross_rank(short, [("roc20", 1.0)])
    check("a symbol joins the ranking once it has history",
          pd.isna(ranks["NEW"]["rank"].iloc[5]) and ranks["NEW"]["rank"].iloc[-1] == 1.0)
    check("pct counts only the symbols ranked that day",
          ranks["SLOW"]["pct"].iloc[-1] == 1.0 and ranks["SLOW"]["rank"].iloc[-1] == 4.0)
    a = path_frame(np.r_[np.linspace(100, 130, 30), np.linspace(130, 131, 30)])
    b = path_frame(np.r_[np.linspace(100, 101, 30), np.linspace(101, 160, 30)])
    both = spec_inputs.cross_rank({"A": a, "B": b}, [("roc20", 0.5), ("roc5", 0.5)])
    check("several columns combine by weighted z-score", both["B"]["rank"].iloc[-1] == 1.0 and both["A"]["rank"].iloc[25] == 1.0)


def test_validation():
    check("a rotation spec needs no entry.signal", strategy.validate_spec(rot_spec(), 100000)[0] == 100000.0)
    for label, spec in [
        ("an unknown rank is refused", {**rot_spec(), "rotation": {"rank": "nope", "every": 5, "top_k": 1}}),
        ("an exit block is refused", {**rot_spec(), "exit": {"stop": "range_low"}}),
        ("a zero top_k is refused", rot_spec(top_k=0)),
        ("an undeclared benchmark is refused", rot_spec(benchmark="mkt")),
        ("a rank named like a feature is refused",
         {**rot_spec(), "inputs": {"ranks": {"roc20": {"score": [{"column": "roc20"}]}}}}),
        ("a score column must be a ta feature",
         {**rot_spec(), "inputs": {"ranks": {"mom": {"score": [{"column": "nope"}]}}}}),
    ]:
        try:
            strategy.validate_spec(spec, 100000)
            check(label, False)
        except ValueError:
            check(label, True)
    res = screen.screen_compute(["A"], rot_spec(), 2, 100000, loader=lambda s: path_frame(range(100, 400)))
    check("the live screen refuses a rotation spec",
          not res["candidates"] and "backtest-only" in res["data_gaps"][0], res)


def test_rotation_follows_the_rank_without_lookahead():
    n = 120
    a = path_frame(np.r_[np.linspace(100, 160, 60), np.linspace(160, 150, 60)])
    b = path_frame(np.r_[np.linspace(100, 105, 60), np.linspace(105, 200, 60)])
    result, gaps = simulate({"A": a, "B": b}, rot_spec(top_k=1, every=20))
    t = result["trades"]
    check("the first decision is the first ranked session", result["rebalances"] == 5, result["rebalances"])
    check("the first fill is the session after the decision",
          t[0]["symbol"] == "A" and t[0]["entry_date"] == str(a.index[21].date()), t[0])
    check("the book switches when the rank does", result["open_positions"] == 1 and t[0]["exit_date"] > "2022-03-28", t)
    check("A was sold at a profit", t[0]["pnl"] > 0, t[0])
    check("the book ends holding the leader with a gain", result["equity"].iloc[-1] > 100000, result["equity"].iloc[-1])
    check("no gaps on clean data", gaps == [], gaps)
    check("decision count is reported", result["decision_dates"] == 5)


def test_equal_weight_and_costs():
    flat = {s: path_frame([100.0] * 80) for s in ("A", "B", "C")}
    result, _ = simulate(flat, rot_spec(top_k=2, every=20))
    equity = result["equity"]
    check("a flat market loses only commission", 99000 < equity.iloc[-1] < 100000, equity.iloc[-1])
    spent = 100000 - equity.iloc[-1]
    check("cost matches one side of commission on the deployed capital, give or take",
          abs(spent - 100000 * FEE) < 100000 * FEE * 0.2, spent)
    one_day = equity.index[25]
    check("equity is marked every session from the first decision, warm-up excluded",
          len(equity) == 60 and equity.index[0] == flat["A"].index[20] and equity.iloc[0] == 100000
          and equity.loc[one_day] > 0, (len(equity), equity.index[0]))


def test_eligibility_filter():
    frames = {"A": path_frame(np.linspace(100, 200, 80)), "B": path_frame(np.linspace(100, 150, 80))}
    result, _ = simulate(frames, rot_spec(signal=["Close > 1000"]))
    check("nothing eligible keeps the book in cash",
          result["trades"] == [] and result["open_positions"] == 0 and result["equity"].iloc[-1] == 100000)
    result, _ = simulate(frames, rot_spec(signal=["Close < 120"]))
    check("eligibility filters the ranked pool before top_k",
          result["trades"] and all(t["symbol"] == "B" for t in result["trades"]), result["trades"])


def test_backtest_rotation_envelope():
    frames = {"A": path_frame(np.r_[np.linspace(100, 160, 60), np.linspace(160, 150, 60)]),
              "B": path_frame(np.r_[np.linspace(100, 105, 60), np.linspace(105, 200, 60)])}
    spec = rot_spec(benchmark="mkt")
    spec["inputs"]["series"] = {"mkt": "^NSEI"}
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "rot.yml")
        import yaml
        with open(path, "w") as fh:
            yaml.safe_dump(spec, fh)
        with mock.patch.object(backtest, "load_ohlcv", side_effect=lambda s, y: (frames[s], [])), \
                mock.patch.object(spec_inputs, "default_series_loader",
                                  return_value=(path_frame(np.linspace(100, 120, 120)), [])):
            env = backtest.run(path, "A,B", years=2, capital=100000, out=os.path.join(tmp, "r"))
        data = env["data"]
        check("a rotation backtest succeeds", env["ok"] is True, env)
        check("it reports the rotation mode", data["config"]["mode"] == "rotation")
        check("the summary carries the book and the benchmark",
              {"cagr_pct", "max_dd_pct", "rebalances", "benchmark", "by_year_return_pct"} <= set(data["summary"]), data["summary"])
        check("rotation caveats replace the per-symbol ones", data["caveats"] == rotation.CAVEATS)
        with open(data["summary_path"]) as fh:
            check("evidence is persisted", json.load(fh)["config"]["mode"] == "rotation")
        check("the equity file is written", os.path.exists(data["equity_path"]))


if __name__ == "__main__":
    run(globals())
