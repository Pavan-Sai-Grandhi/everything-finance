#!/usr/bin/env python3
"""Offline tests for finance/compute/strategy_library.py: regime-fit selection, the close of a
trade and the execution-verified performance review."""
import os, sys, tempfile, textwrap
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.environ["EVERYTHING_FINANCE_ARTIFACTS"] = tempfile.mkdtemp(prefix="ef-strategy-")
import json  # noqa: E402
from finance.compute import strategy_library as L  # noqa: E402
from finance.sources import filings  # noqa: E402
from finance.tests import test_breaks  # noqa: E402
from finance.tests.harness import check, summary  # noqa: E402

# NSE answers with one action for a stock no test holds; an empty answer would read as a failure.
mock.patch.object(filings, "_nse_json", lambda url, referer: (
    [test_breaks._nse("OTHER", "01-Jan-2020", "Bonus 1:1")], None)).start()


def w(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        f.write(content)


def select(strategies, regime, want=None):
    env = L.select_report(want=want, regime=regime, strategies=strategies)
    return env["data"]


def aggregate(trades, strategies, strategy=None, update_spec=False):
    return L.review_performance(strategy, update_spec, trades=trades, strategies=strategies)


def spec(name, status, trend, exp_R, pf=1.5, vix_max=20, breadth=50, live_R=None):
    live = ""
    if live_R is not None:
        live = f"\nlive_performance:\n  expectancy_R: {live_R}\n  profit_factor: 2.0\n  eligible_for_selection: true\n"
    return textwrap.dedent(f"""\
        name: {name}
        status: {status}
        archetype: test
        regime_required:
          market_trend: {trend}
          nifty_above: ema200
          vix_max: {vix_max}
          breadth_min_pct: {breadth}
        expectancy_assumptions:
          expectancy_R: {exp_R}
          profit_factor: {pf}
          n_trades: 40
        """) + live


# --- selection ------------------------------------------------------------
D = tempfile.mkdtemp()
sdir = os.path.join(D, "strategies")
w(os.path.join(sdir, "A.yml"), spec("A", "active", "up", 0.35))
w(os.path.join(sdir, "B.yml"), spec("B", "active", "up", 0.50))
w(os.path.join(sdir, "C.yml"), spec("C", "active", "range", 0.40))
w(os.path.join(sdir, "D.yml"), spec("D", "draft", "up", 0.99))
w(os.path.join(sdir, "E.yml"), spec("E", "inactive", "up", 0.99))

regime_up = json.dumps({
    "as_of": "2026-06-11", "market_trend": "up",
    "trend_detail": {"above_ema200": True},
    "volatility": {"vix": 12.0, "regime": "low"},
    "breadth": {"pct_sectors_above_ema50": 60.0}, "market_posture": "risk_on"})
rpath = os.path.join(D, "regime_up.json"); w(rpath, regime_up)

out = select(sdir, rpath)
check("active_specs==3 (A,B,C; draft/inactive ignored)", out["active_specs"] == 3, out["active_specs"])
check("selected is B (0.5 > 0.35)", out["selected"]["name"] == "B", out["selected"])
check("outcome selected", out["outcome"] == "selected", out["outcome"])
check("2 fitting (A,B)", len(out["ranked_fitting"]) == 2, out["ranked_fitting"])
check("C rejected as unfit (trend range)",
      any(c["name"] == "C" for c in out["rejected_unfit"]), out["rejected_unfit"])
check("B ranked above A", [c["name"] for c in out["ranked_fitting"]] == ["B", "A"],
      [c["name"] for c in out["ranked_fitting"]])

# live_performance overrides backtest for scoring
w(os.path.join(sdir, "A.yml"), spec("A", "active", "up", 0.35, live_R=0.9))
out = select(sdir, rpath)
check("A wins when live expectancy 0.9 > B backtest 0.5",
      out["selected"]["name"] == "A" and out["selected"]["edge_source"] == "live", out["selected"])

# down regime -> nothing fits
regime_down = json.dumps({"as_of": "x", "market_trend": "down",
                          "trend_detail": {"above_ema200": False},
                          "volatility": {"vix": 26.0}, "breadth": {"pct_sectors_above_ema50": 25.0},
                          "market_posture": "risk_off"})
rd = os.path.join(D, "rd.json"); w(rd, regime_down)
out = select(sdir, rd)
check("none fit in down regime -> selected None", out["selected"] is None, out["selected"])
check("outcome none_fit when none fit", out["outcome"] == "none_fit", out["outcome"])

# evidence missing from the market read refuses selection
missing = os.path.join(D, "missing.json")
for missing_key in ("market_trend", "trend_detail", "volatility", "breadth"):
    partial = json.loads(regime_up)
    partial.pop(missing_key)
    w(missing, json.dumps(partial))
    out = select(sdir, missing)
    check(f"missing required {missing_key} evidence refuses selection",
          out["outcome"] == "none_fit" and out["selected"] is None, out)

# no active specs
empty = os.path.join(D, "empty"); os.makedirs(empty, exist_ok=True)
w(os.path.join(empty, "X.yml"), spec("X", "draft", "up", 0.5))
out = select(empty, rpath)
check("outcome no_active when no active specs", out["outcome"] == "no_active", out["outcome"])

# vix gate: active up spec but vix_max 10 while live vix 12 -> unfit
w(os.path.join(sdir, "A.yml"), spec("A", "active", "up", 0.35, vix_max=10))
out = select(sdir, rpath)
a = next(c for c in (out["ranked_fitting"] + out["rejected_unfit"]) if c["name"] == "A")
check("vix_max gate rejects A", a in out["rejected_unfit"], a)

# purpose filter: an active investment spec sits beside the trading ones
inv = textwrap.dedent("""\
    name: INV
    status: active
    purpose: investment
    regime_required:
      market_trend: up
    universe:
      source: nifty500
    screening:
      fundamental:
        query: "ROCE > 15"
    ranking:
      metric: return_12m
    lifecycle:
      generated_at: 2026-08-01
    """)
w(os.path.join(sdir, "A.yml"), spec("A", "active", "up", 0.35))   # restore A as trading
w(os.path.join(sdir, "INV.yml"), inv)
out = select(sdir, rpath, "investment")
check("purpose investment keeps only the investment spec",
      out["active_specs"] == 1 and out["selected"]["name"] == "INV", out)
out = select(sdir, rpath, "trading")
check("purpose trading excludes the investment spec",
      all(c["name"] != "INV" for c in out["ranked_fitting"] + out["rejected_unfit"]), out)

# --- performance review -----------------------------------------------------
D2 = tempfile.mkdtemp()
tdir = os.path.join(D2, "trades"); sdir2 = os.path.join(D2, "strategies")


def trade(sym, strat, realized_R, reason="EXIT_STOP", status="closed"):
    res = "" if status != "closed" else textwrap.dedent(f"""\
        result:
          exit_date: 2026-07-01
          exit_price: {1000 + realized_R * 100}
          charges: 0
          exit_qty: 50
          execution: {{source: kite, exit_trade_ids: ["fixture-{sym}"]}}
          exit_reason: {reason}
          realized_R: {realized_R}
          realized_pnl: {realized_R * 5000}
          holding_sessions: 10
        """)
    return textwrap.dedent(f"""\
        symbol: {sym}
        strategy: {strat}
        status: {status}
        direction: long
        fill_avg: 1000
        plan: {{stop: 900}}
        entry_date: 2026-06-17
        sizing: {{qty: 50}}
        """) + res


# stratX: 12 trades, net negative expectancy -> DEACTIVATE
xs = [-1, -1, -1, -1, -1, -1, -1, 2, 2, -1, -1, 0.5]
for i, r in enumerate(xs):
    w(os.path.join(tdir, f"X{i}.yml"), trade(f"XX{i}", "stratX", r,
      reason="EXIT_STOP" if r < 0 else "EXIT_TARGET"))
w(os.path.join(sdir2, "stratX.yml"), spec("stratX", "active", "up", 0.35))

# stratY: 12 trades, small positive expectancy well below backtest 0.4 -> OPTIMIZE
ys = [1, -1, 1, -1, 1, -1, 1, -1, 1, -1, 0.2, -0.1]   # mean ~0.1
for i, r in enumerate(ys):
    w(os.path.join(tdir, f"Y{i}.yml"), trade(f"YY{i}", "stratY", r,
      reason="EXIT_TIME" if r <= 0 else "EXIT_TARGET"))
w(os.path.join(sdir2, "stratY.yml"), spec("stratY", "active", "up", 0.40))

# stratZ: 5 trades -> insufficient -> KEEP
for i in range(5):
    w(os.path.join(tdir, f"Z{i}.yml"), trade(f"ZZ{i}", "stratZ", -1))
w(os.path.join(sdir2, "stratZ.yml"), spec("stratZ", "active", "up", 0.30))

# an open (non-closed) trade should be ignored
w(os.path.join(tdir, "open1.yml"), trade("OP", "stratX", 5, status="open"))

out = aggregate(tdir, sdir2)
by = {r["strategy"]: r for r in out["strategies"]}
check("stratX -> DEACTIVATE", by["stratX"]["verdict"] == "DEACTIVATE", by["stratX"])
check("stratX counts 12 closed (open ignored)",
      by["stratX"]["metrics"]["trades_closed"] == 12, by["stratX"]["metrics"])
check("stratX expectancy negative",
      by["stratX"]["metrics"]["expectancy_R"] < 0, by["stratX"]["metrics"]["expectancy_R"])
check("stratY -> OPTIMIZE", by["stratY"]["verdict"] == "OPTIMIZE", by["stratY"])
check("stratZ -> KEEP (insufficient sample)", by["stratZ"]["verdict"] == "KEEP", by["stratZ"])
check("exit_reasons breakdown present",
      sum(by["stratX"]["exit_reasons"].values()) == 12, by["stratX"]["exit_reasons"])

# update_spec deactivates stratX and writes live_performance
out = aggregate(tdir, sdir2, "stratX", True)
import importlib
yaml = importlib.import_module("yaml")
updated = yaml.safe_load(open(os.path.join(sdir2, "stratX.yml")))
check("spec status flipped to inactive", updated["status"] == "inactive", updated["status"])
check("deactivated_reason recorded",
      bool(updated.get("lifecycle", {}).get("deactivated_reason")), updated.get("lifecycle"))
check("live_performance written",
      updated["live_performance"]["trades_closed"] == 12, updated.get("live_performance"))

# Closed status and an unrealized number alone are not proof of execution.
unverified = trade("UNVERIFIED", "stratX", 100).replace('  execution: {source: kite, exit_trade_ids: ["fixture-UNVERIFIED"]}\n', "")
w(os.path.join(tdir, "unverified.yml"), unverified)
out = aggregate(tdir, sdir2)
x = next(row for row in out["strategies"] if row["strategy"] == "stratX")
check("a close without execution evidence is excluded", x["metrics"]["trades_closed"] == 12, x)
check("the excluded close is reported", bool(out.get("gaps")), out)
check("incomplete outcomes cannot optimize/deactivate", x["verdict"] == "REVIEW", x)

# Trade-supplied names must not let an update mutate another directory.
outside = os.path.join(D2, "outside.yml")
w(outside, spec("outside", "active", "up", 0.3))
for i in range(12):
    w(os.path.join(tdir, f"escape{i}.yml"), trade(f"ESC{i}", "../outside", -1))
out = aggregate(tdir, sdir2, update_spec=True)
with open(outside) as stream:
    check("strategy names cannot escape the selected directory", yaml.safe_load(stream)["status"] == "active")

# A live score without eligible_for_selection never outranks the backtest.
w(os.path.join(sdir, "A.yml"), spec("A", "active", "up", 0.35, live_R=9).replace("  eligible_for_selection: true\n", ""))
out = select(sdir, rpath, "trading")
check("an unverified live score cannot override the backtest", out["selected"]["name"] == "B", out["selected"])

import copy
valid = yaml.safe_load(trade("GOOD", "stratZ", -1))
for label, mutate in (
    ("nonfinite R", lambda t: t["result"].update(realized_R=float("nan"))),
    ("wrong result shape", lambda t: t.update(result=[1])),
    ("partial exit", lambda t: t["result"].update(exit_qty=25)),
    ("missing charges", lambda t: t["result"].pop("charges")),
    ("negative charges", lambda t: t["result"].update(charges=-1)),
    ("unrealized substituted for realized", lambda t: t["result"].update(realized_R=2)),
    ("inconsistent PnL", lambda t: t["result"].update(realized_pnl=100)),
    ("reversed dates", lambda t: t["result"].update(exit_date="2026-01-01")),
    ("wrong execution source", lambda t: t["result"]["execution"].update(source="indmoney")),
):
    artifact = copy.deepcopy(valid)
    mutate(artifact)
    try:
        L.closed_result(artifact)
        check(label + " excluded from learning", False)
    except ValueError:
        check(label + " excluded from learning", True)

artifact = copy.deepcopy(valid)
artifact["result"].update(charges=25, realized_pnl=-5025, realized_R=-1.005)
check("learning recomputes net R from actual costs", L.closed_result(artifact)[0] == -1.005)

D3 = tempfile.mkdtemp()
t3, s3 = os.path.join(D3, "trades"), os.path.join(D3, "strategies")
w(os.path.join(s3, "one.yml"), spec("one", "active", "up", 0.3))
w(os.path.join(s3, "two.yml"), spec("two", "active", "up", 0.3))
w(os.path.join(t3, "one.yml"), trade("SAME", "one", -1))
w(os.path.join(t3, "two.yml"), trade("SAME", "two", -1))
out = aggregate(t3, s3, update_spec=True)
check("shared execution IDs require reconciliation for both strategies", len(out["strategies"]) == 2 and all(row["verdict"] == "REVIEW" for row in out["strategies"]), out)
with open(os.path.join(s3, "one.yml")) as stream:
    check("incomplete live sample is ineligible for selection", yaml.safe_load(stream)["live_performance"]["eligible_for_selection"] is False)
link = os.path.join(s3, "linked.yml")
os.symlink(outside, link)
try:
    L.spec_path(s3, "linked")
    check("strategy symlink cannot escape root", False)
except ValueError:
    check("strategy symlink cannot escape root", True)

env = L.select_report(regime=os.path.join(D, "absent.json"), strategies=sdir)
check("selection without a market-context artifact is a labelled gap",
      not env["ok"] and env["data"]["outcome"] == "no_market_context" and env["gaps"], env)
env = L.performance_report(trades=t3, strategies=s3)
check("performance_report carries gaps outside the data block",
      env["ok"] and "gaps" not in env["data"] and env["gaps"], env)

# --- closes across a bonus or split -----------------------------------------
ACTIONS = [
    test_breaks._nse("TECHM", "30-Nov-2026", "Bonus 1:1"),
    test_breaks._nse("TRENT", "04-Jun-2026", "Bonus 1:2"),
    test_breaks._nse("SPLITCO", "10-Mar-2026",
                     "Face Value Split (Sub-Division) - From Rs 10/- Per Share To Rs 2/- Per Share"),
]


def nse(gap=None):
    return test_breaks.market(nse=ACTIONS, nse_gap=gap)


def held(symbol="TECHM", entered="2026-11-25", fill=1800, stop=1700, qty=10, **extra):
    """An open trade idea as the tracker records it. TECHM's 1:1 bonus goes ex on 30 Nov."""
    return {"symbol": symbol, "strategy": "one", "status": "open", "direction": "long",
            "created": "2026-11-23" if symbol == "TECHM" else entered, "entry_date": entered,
            "fill_avg": fill, "plan": {"stop": stop}, "sizing": {"qty": qty}, **extra}


def sold(*fills):
    return [{"trade_id": f"t{i}", "date": day, "quantity": qty, "price": price}
            for i, (day, qty, price) in enumerate(fills)]


def saved(trade, directory=None, name="trade.yml"):
    path = os.path.join(directory or tempfile.mkdtemp(), name)
    w(path, yaml.safe_dump(trade, sort_keys=False))
    return path


def close(trade, *fills, charges=25, source="kite"):
    return L.reconcile_close(saved(trade), sold(*fills), source, charges=charges)


def reviewed(trade, result):
    """The review of `trade` closed with `result`, as the tracker writes it."""
    root = tempfile.mkdtemp()
    saved(dict(trade, status="closed", result=dict(result, exit_reason="MANUAL", holding_sessions=8)),
          os.path.join(root, "trades"))
    w(os.path.join(root, "strategies", "one.yml"), spec("one", "active", "up", 0.3))
    return aggregate(os.path.join(root, "trades"), os.path.join(root, "strategies"))


def figures(env):
    result = env["data"].get("result", {})
    return tuple(result.get(key) for key in ("exit_qty", "exit_price", "realized_pnl", "realized_R"))


def counted(out, r):
    return not out["gaps"] and [row["metrics"]["expectancy_R"] for row in out["strategies"]] == [r]


with nse():
    # 10 bought at 1800, stop 1700: after the 1:1 bonus, 20 shares that cost 900 with the stop at 850.
    env = close(held(), ("2026-12-07", 20, 950))
    check("a close after a bonus takes the broker's new quantity and price",
          env["ok"] and not env["gaps"] and figures(env) == (20, 950.0, 975.0, 0.975), env)
    check("the fill, stop and quantity it was read with are named",
          [(row["field"], row["written"], row["now"]) for row in env["data"]["restated"]]
          == [("fill_avg", 1800.0, 900.0), ("stop", 1700.0, 850.0), ("qty", 10, 20)]
          and env["data"]["restated"][0]["actions"][0]["ex_date"] == "2026-11-30", env["data"])
    out = reviewed(held(), env["data"]["result"])
    check("and the review counts it", counted(out, 0.975), out)

    env = close(held(), ("2026-12-07", 10, 950))
    check("selling the number bought is half the position after a 1:1 bonus",
          not env["ok"] and "10 shares are still open" in env["gaps"][0], env)
    half = {"exit_date": "2026-12-07", "exit_price": 950, "exit_qty": 10, "charges": 25,
            "realized_pnl": -8525, "realized_R": -8.525,
            "execution": {"source": "kite", "exit_trade_ids": ["t0"]}}
    out = reviewed(held(), half)
    check("a record of that half is left out, not counted as a large loss",
          out["strategies"][0]["verdict"] == "REVIEW" and out["strategies"][0]["metrics"]["trades_closed"] == 0
          and "the 10 shares entered are 20 after Bonus 1:1, ex 2026-11-30" in out["gaps"][0], out)

    # 4 sold before the ex-date and the other 6, then 12, after it.
    env = close(held(), ("2026-12-07", 12, 950), ("2026-11-26", 4, 1900))
    check("exits on both sides of the ex-date cover the whole entry in the new shares",
          env["ok"] and figures(env) == (20, 950.0, 975.0, 0.975), env)
    check("and the review counts them", counted(reviewed(held(), env["data"]["result"]), 0.975), env)
    env = close(held(), ("2026-11-26", 4, 1900), ("2026-12-07", 6, 950))
    check("six of the twelve left is not a close", not env["ok"] and "6 shares are still open" in env["gaps"][0], env)
    env = close(held(), ("2026-11-27", 20, 1900))
    check("the new count cannot be sold before the ex-date", not env["ok"] and "with 10 open" in env["gaps"][0], env)

    env = close(held(), ("2026-11-27", 10, 1900), charges=0)
    check("a bonus after the exit changes nothing",
          env["ok"] and figures(env) == (10, 1900.0, 1000.0, 1.0) and env["data"]["restated"] == [], env)
    env = close(held(), ("2026-11-30", 20, 950), charges=0)
    check("an exit on the ex-date is in the new shares", figures(env) == (20, 950.0, 1000.0, 1.0), env)

    rewritten = held(plan={"stop": 850, "set_on": "2026-12-01"})
    env = close(rewritten, ("2026-12-07", 20, 950))
    check("a stop rewritten after the bonus is not scaled again", figures(env) == (20, 950.0, 975.0, 0.975), env)
    check("nor by the review", counted(reviewed(rewritten, env["data"]["result"]), 0.975), env)
    ordered = held(entered="2026-12-02", fill=910)
    env = close(ordered, ("2026-12-07", 10, 950), charges=0)
    check("a stop written before the bonus is scaled for a fill after it",
          figures(env) == (10, 950.0, 400.0, 0.667)
          and [row["field"] for row in env["data"]["restated"]] == ["stop"], env)
    check("in the review too", counted(reviewed(ordered, env["data"]["result"]), 0.667), env)

    short = held(direction="short", stop=1900)
    env = close(short, ("2026-12-07", 20, 850), charges=0)
    check("a short is read the same way", figures(env) == (20, 850.0, 1000.0, 1.0), env)

    # 1:2 on 7 shares: 10 whole ones, and half a share paid in cash.
    odd = held("TRENT", "2026-06-02", fill=3000, stop=2850, qty=7)
    env = close(odd, ("2026-06-08", 10, 2100), charges=0)
    # R stays on the 7 shares' risk, 1050, while P&L covers only the 10 shares sold.
    check("an odd lot takes the whole shares and says what is left out",
          figures(env) == (10, 2100.0, 1000.0, 0.952) and env["data"]["result"].get("costed_qty") == 10
          and "fraction of a share" in env["gaps"][0], env)
    check("and is counted", counted(reviewed(odd, env["data"]["result"]), 0.952), env)
    env = close(odd, ("2026-06-03", 2, 3000), ("2026-06-08", 7, 2100), charges=0)
    check("a fraction is reported when part was sold first",
          figures(env) == (10, 2070.0, 700.0, 0.667) and "fraction of a share" in env["gaps"][0], env)
    # 1 sold first leaves 6, which become 9: nothing is paid out and all 7 bought are accounted for.
    env = close(odd, ("2026-06-03", 1, 3000), ("2026-06-08", 9, 2100), charges=0)
    check("an exit that avoids the fraction costs every share bought",
          env["ok"] and not env["gaps"] and figures(env) == (10, 2085.714286, 900.0, 0.857)
          and env["data"]["result"].get("costed_qty") == 10.5, env)
    check("and the review counts those figures", counted(reviewed(odd, env["data"]["result"]), 0.857), env)
    out = reviewed(odd, dict(env["data"]["result"], costed_qty=12))
    check("a record costing shares the position never had is left out",
          out["strategies"][0]["metrics"]["trades_closed"] == 0 and "costed_qty" in out["gaps"][0], out)

    # A factor of 2/3 leaves a fill with no exact paisa value; many shares must still reconcile.
    big = held("TRENT", "2026-06-02", fill=1000, stop=950, qty=30000)
    env = close(big, ("2026-06-08", 45000, 700), charges=0)
    check("a large position reconciles to the paisa",
          figures(env) == (45000, 700.0, 1500000.0, 1.0)
          and counted(reviewed(big, env["data"]["result"]), 1.0), env)

    split = held("SPLITCO", "2026-03-02", fill=500, stop=450)
    env = close(split, ("2026-03-12", 50, 110), charges=0)
    check("a face value split reads the same way", figures(env) == (50, 110.0, 500.0, 1.0), env)

    env = close(held(), ("2026-12-07", 20, 950), charges=None)
    check("unknown charges leave P&L and R null", env["ok"] and figures(env) == (20, 950.0, None, None)
          and "charges unknown" in env["gaps"][0], env)
    env = close(held(stop=None), ("2026-12-07", 20, 950))
    check("an unknown stop leaves R null", env["ok"] and figures(env) == (20, 950.0, 975.0, None)
          and "stop unknown" in env["gaps"][0], env)

    env = close(held(plan={"stop": 1900, "set_on": "2026-11-27"}), ("2026-12-07", 20, 960))
    check("a stop trailed past the fill still closes, with no R",
          env["ok"] and figures(env) == (20, 960.0, 1175.0, None) and "losing side" in env["gaps"][0], env)

    good = ("2026-12-07", 20, 950)
    for label, env, reason in (
        ("an exit before the entry", close(held(), ("2026-11-24", 10, 1900)), "on or after the entry"),
        ("part of a share", close(held(), ("2026-12-07", 19.5, 950)), "whole quantity"),
        ("no price", close(held(), ("2026-12-07", 20, None)), "a price"),
        ("another source", close(held(), good, source="indmoney"), "kite or upstox"),
        ("negative charges", close(held(), good, charges=-1), "charges"),
        ("no executions", close(held()), "exit executions"),
        ("a repeated execution", L.reconcile_close(saved(held()), sold(good) * 2, "kite", 0), "repeat a trade_id"),
        ("no recorded fill", close(held(fill=None), good), "fill_avg"),
        ("no file", L.reconcile_close("/no/such/trade.yml", sold(good), "kite", 0), "cannot read trade"),
    ):
        check(f"{label} is refused", not env["ok"] and reason in env["gaps"][0], env)

with nse(gap="www.nseindia.com: HTTP 403"):
    env = close(held(), ("2026-12-07", 20, 950))
    check("without NSE's list no close is worked out", not env["ok"] and "HTTP 403" in env["gaps"][0], env)
    env = close(held(created="2026-11-25"), ("2026-11-25", 10, 1850), charges=0)
    check("a same-day close needs no list", env["ok"] and figures(env) == (10, 1850.0, 500.0, 0.5), env)
    root = tempfile.mkdtemp()
    written = dict(held(), status="closed", result={
        "exit_date": "2026-11-27", "exit_price": 1900, "exit_qty": 10, "charges": 0, "realized_pnl": 1000,
        "realized_R": 1.0, "exit_reason": "MANUAL", "execution": {"source": "kite", "exit_trade_ids": ["x"]}})
    saved(written, os.path.join(root, "trades"))
    kept = os.path.join(root, "strategies", "one.yml")
    w(kept, spec("one", "active", "up", 0.3, live_R=0.8))
    before = open(kept).read()
    out = aggregate(os.path.join(root, "trades"), os.path.join(root, "strategies"), update_spec=True)
    check("a close held overnight is left unverified",
          out["strategies"][0]["verdict"] == "REVIEW" and "HTTP 403" in out["gaps"][0], out)
    check("and the outage does not rewrite the strategy",
          open(kept).read() == before and out["strategies"][0]["spec_updated"] is False
          and "left as it was" in out["gaps"][1], out)

summary()
