#!/usr/bin/env python3
"""Offline tests for finance/compute/inflection.py — the earnings breakout."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))

from finance.compute import inflection as inf
from finance.tests.harness import check, run


def table(profit, revenue=None):
    n = len(profit)
    rows = {"Net Income": profit}
    if revenue is not None:
        rows["Total Revenue"] = revenue
    return {"columns": [f"Q{i}" for i in range(n)], "period_kinds": ["interim"] * n, "rows": rows}


FLAT = [10, 12, 11, 9, 13, 12, 10, 11, 12, 13, 11, 12]


def test_new_high_is_yes():
    r = inf.breakout(table(FLAT + [20], [100] * 12 + [140]))
    e = r["earnings"]
    check("a profit above every earlier quarter is a breakout", e["status"] == "yes", e)
    check("the prior high and its quarter are named",
          e["prior_high"] == 13 and e["prior_high_quarter"] == "Q4", e)
    check("the base length counts quarters since that high", e["quarters_since_prior_high"] == 8, e)
    check("yoy compares with four quarters back", e["yoy_pct"] == round(100 * (20 / 12 - 1), 1), e)
    check("revenue confirms", r["revenue"]["status"] == "yes", r["revenue"])


def test_below_high_is_no():
    e = inf.breakout(table(FLAT + [12.5]))["earnings"]
    check("a quarter under the prior high is no", e["status"] == "no", e)
    check("the distance to the high is given", e["pct_of_prior_high"] == round(100 * 12.5 / 13, 1), e)


def test_equal_or_loss_is_no():
    check("matching the prior high is not a new level",
          inf.breakout(table(FLAT + [13]))["earnings"]["status"] == "no")
    check("a loss is never a breakout, even above a run of deeper losses",
          inf.breakout(table([-50] * 12 + [-5]))["earnings"]["status"] == "no")


def test_short_history_is_unknown():
    e = inf.breakout(table([1, 2, 3, 4, 5, 6, 7, 9]))["earnings"]
    check("fewer than eight earlier quarters is unknown, not no", e["status"] == "unknown", e)
    e = inf.breakout(table(FLAT + [None]))["earnings"]
    check("an unpublished latest quarter is unknown", e["status"] == "unknown", e)
    check("a missing row is unknown", inf.breakout(table(FLAT + [20]))["revenue"]["status"] == "unknown")
    check("a malformed table is unknown", inf.breakout(None)["earnings"]["status"] == "unknown")


def test_gaps_in_history_are_skipped():
    e = inf.breakout(table([None] + FLAT[1:] + [20]))["earnings"]
    check("a blank quarter is left out of the comparison, not read as zero",
          e["status"] == "yes" and e["quarters_compared"] == 11, e)


def test_read_envelope():
    ok = {"ok": True, "source": "Tickertape", "gaps": [],
          "data": {"symbol": "ABC", "quarters": table(FLAT + [20])}}
    env = inf.read("ABC", fetch=lambda s: ok)
    check("read returns the envelope with both reads",
          env["ok"] and env["data"]["earnings"]["status"] == "yes" and "revenue" in env["data"], env)
    check("an unknown read surfaces as a gap", any("Total Revenue" in g for g in env["gaps"]), env["gaps"])
    bad = inf.read("ABC", fetch=lambda s: {"ok": False, "source": None, "gaps": ["down"], "data": {}})
    check("a failed fetch is ok:false with the reason", not bad["ok"] and "down" in bad["gaps"], bad)


run(globals())
