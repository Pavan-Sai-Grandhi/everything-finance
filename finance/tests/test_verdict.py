#!/usr/bin/env python3
"""Offline tests for finance/compute/verdict.py: the long-term call ceiling."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from finance.compute.verdict import bound, ceiling  # noqa: E402
from finance.tests.harness import check, summary  # noqa: E402

BEST = dict(integrity_gate="PASS", financials_verdict="investment-grade", value_stance="Undervalued",
            sector_story="structural_growth", dcf_mos=0.05, held="no")


def top(**changes):
    return ceiling(**dict(BEST, **changes))["ceiling"]


check("every requirement met allows BUY", top() == "BUY")
check("BUY needs a complete integrity PASS", top(integrity_gate="FLAG", integrity_flags=1) == "ACCUMULATE"
      and top(integrity_gate="PASS (partial, 5 of 7)") == "ACCUMULATE")
check("BUY needs the business cheap at the method rate, not only against the market",
      top(dcf_mos=-0.2) == "ACCUMULATE" and top(dcf_mos=None) == "ACCUMULATE")
check("BUY is withheld in a cyclical downswing", top(sector_story="cyclical_downswing") == "ACCUMULATE")
check("Fair in a growth-story sector allows ACCUMULATE at most", top(value_stance="Fair") == "ACCUMULATE")
check("Fair in a mature sector allows no buying", top(value_stance="Fair", sector_story="mature") == "HOLD")
check("watch-grade financials allow no buying, however cheap", top(financials_verdict="watch") == "HOLD")
check("Overvalued allows no buying", top(value_stance="Overvalued") == "HOLD")
check("an unknown stance allows no buying", top(value_stance="unknown") == "HOLD")
check("structural decline caps at HOLD", top(sector_story="structural_decline") == "HOLD")
check("financials avoid caps at HOLD", top(financials_verdict="avoid") == "HOLD")
check("two flagged checks still allow ACCUMULATE",
      top(integrity_gate="FLAG", integrity_flags=2) == "ACCUMULATE")
check("three flagged checks are a pattern: no new capital",
      top(integrity_gate="FLAG", integrity_flags=3) == "HOLD"
      and ceiling(**dict(BEST, integrity_gate="FLAG", integrity_flags=3))["allowed"] == ["AVOID"])
uncounted = ceiling(**dict(BEST, integrity_gate="FLAG"))
check("an uncounted FLAG is treated as a pattern and reported missing",
      uncounted["ceiling"] == "HOLD" and "integrity_flags" in uncounted["missing"], uncounted)
check("integrity FAIL forces the exit whatever else is true", top(integrity_gate="FAIL") == "EXIT")

missing = ceiling(None, None, None, None, None, "unknown")
check("missing inputs fail the requirements, never pass them",
      missing["ceiling"] == "HOLD" and set(missing["missing"]) ==
      {"integrity_gate", "financials_verdict", "sector_story", "value_stance"}, missing)

check("a non-holder chooses among buying and AVOID",
      ceiling(**BEST)["allowed"] == ["BUY", "ACCUMULATE", "AVOID"])
check("a holder at a HOLD ceiling may hold, trim or exit",
      ceiling(**dict(BEST, financials_verdict="watch", held="yes"))["allowed"] == ["HOLD", "TRIM", "EXIT"])
check("integrity FAIL leaves a holder only EXIT and a non-holder only AVOID",
      ceiling(**dict(BEST, integrity_gate="FAIL", held="yes"))["allowed"] == ["EXIT"]
      and ceiling(**dict(BEST, integrity_gate="FAIL"))["allowed"] == ["AVOID"])

over = bound(**dict(BEST, financials_verdict="watch"), call="BUY")
check("a call above the ceiling is reported, not accepted",
      over["ok"] and over["data"]["call_ok"] is False and any("outside" in g for g in over["gaps"]), over)
within = bound(**BEST, call="ACCUMULATE")
check("a call below the ceiling is always allowed", within["data"]["call_ok"] is True, within)
check("an unknown holding state is a labelled refusal",
      bound(**dict(BEST, held="maybe"))["ok"] is False)

summary()
