#!/usr/bin/env python3
"""Offline tests for finance/compute/basket.py, its use by spec inputs, technicals and the sector screen."""
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
os.environ["EVERYTHING_FINANCE_ARTIFACTS"] = tempfile.mkdtemp(prefix="ef-basket-")

from finance import paths
from finance.compute import basket, sector_scan, spec_inputs, strategy, ta, technicals
from finance.sources import universe
from finance.tests.harness import check, run
from finance.tests import fixtures

pd = ta.pd
np = ta.np


def frame(closes, start="2024-01-01", spread=0.0):
    idx = pd.date_range(start, periods=len(closes), freq="B")
    close = pd.Series([float(c) for c in closes], index=idx)
    return pd.DataFrame({"Open": close.shift(1).fillna(close.iloc[0]), "High": close + spread,
                         "Low": close - spread, "Close": close, "Volume": 10.0}, index=idx)


MEMBERS = {"A": frame([100, 110, 121]), "B": frame([100, 90, 81]), "C": frame([50, 50, 50]),
           "D": frame([10, 10])}


def loader(symbol, period):
    return (MEMBERS[symbol], []) if symbol in MEMBERS else (None, ["no such symbol"])


def save(name, members):
    folder = paths.state_dir("baskets")
    with open(os.path.join(folder, f"{name}.yml"), "w") as fh:
        fh.write("members: [" + ", ".join(members) + "]\n")


def test_equal_weight_index():
    out, gaps = basket.build(["A", "B", "C"], loader=loader)
    check("each session moves by the mean member change", list(out["Close"].round(6)) == [100.0, 100.0], out)
    check("the first session has no prior close and is left out", len(out) == 2 and out.index[0] == MEMBERS["A"].index[1])
    check("volume is traded value", out["Volume"].iloc[0] == 10 * (110 + 90 + 50))
    out, gaps = basket.build(["A", "B", "C", "D"], loader=loader)
    check("a member with no bar that session is not counted",
          len(out) == 2 and list(out["Close"].round(6)) == [100.0, 100.0], out)
    out, gaps = basket.build(["A", "B", "Z"], loader=loader)
    check("too few priced members is no basket", out is None and any("Z" in g for g in gaps), gaps)


def test_index_uses_only_past_bars():
    long = {s: fixtures.trend_frame(k) for s, k in (("A", "up"), ("B", "down"), ("C", "up"))}
    full, _ = basket.build(list(long), loader=lambda s, p: (long[s], []))
    cut, _ = basket.build(list(long), loader=lambda s, p: (long[s].iloc[:200], []))
    check("appending later bars leaves earlier index values unchanged",
          np.allclose(full["Close"].iloc[:199].to_numpy(), cut["Close"].to_numpy()))


def test_references():
    save("trio", ["a", "B", "c"])
    check("a saved basket lists its members", basket.load_definition("trio")["members"] == ["A", "B", "C"])
    check("saved baskets are listed", "trio" in basket.list_definitions())
    out, gaps = basket.history_df("basket:trio", loader=loader)
    check("basket:<name> builds the saved basket", out is not None and len(out) == 2, gaps)
    out, gaps = basket.history_df("basket:missing", loader=loader)
    check("a missing basket is a gap", out is None and "no basket" in gaps[0], gaps)
    with mock.patch.object(universe, "industries", return_value=({"A": "Pharma", "B": "Pharma", "C": "Pharma", "D": "IT"}, [])):
        check("industry:<name> takes that industry's members",
              basket.members_of("industry:Pharma")[0] == ["A", "B", "C"])
    check("plain symbols are not baskets", not basket.is_basket("^NSEI") and basket.is_basket("industry:IT"))
    save("pair", ["A", "B"])
    try:
        basket.load_definition("pair")
        check("a basket under MIN_MEMBERS is refused", False)
    except ValueError:
        check("a basket under MIN_MEMBERS is refused", True)


def test_technicals_on_a_basket():
    long = {s: fixtures.trend_frame("up") for s in ("A", "B", "C")}
    save("ups", ["A", "B", "C"])
    with mock.patch.object(basket, "default_member_loader", side_effect=lambda s, p: (long[s], [])):
        env = technicals.report("basket:ups", features=["stage150", "ext150"])
    check("get_technicals reads a basket under its reference",
          env["ok"] and env["data"]["symbol"] == "basket:ups" and env["data"]["latest"]["stage150"] == 2.0, env.get("gaps"))


def test_member_baskets_group():
    frames = {s: fixtures.trend_frame("up") for s in ("A", "B", "C", "D")}
    spec = {**fixtures.BACKTEST_SPEC, "inputs": {"groups": {"ind": {
        "map": {"A": "x", "B": "x", "C": "x", "D": "y"}, "series": "member_baskets"}}}}
    spec["entry"] = {"signal": ["ind.Close > 0"]}
    seen = []

    def series_loader(ref, years):
        seen.append(ref)
        return basket.build(list(ref), loader=lambda s, p: (frames[s], []))
    extras, gaps = spec_inputs.build(frames, spec, strategy.expressions(spec), 2, series_loader=series_loader)
    check("each group is an equal-weight basket of its own members", seen == [("A", "B", "C"), ("D",)], seen)
    check("a group too small for a basket is a gap", extras["D"]["ind.Close"].isna().all()
          and any("fewer than" in g for g in gaps), gaps)
    check("member_baskets validates", strategy.validate_spec(spec, 100000)[0] == 100000.0)


def test_ranks_over_baskets_of_different_sizes():
    # Intent: industry groups rank against each other whatever number of members each has.
    groups = {"A": "rising", "B": "rising", "C": "rising",
              "D": "falling", "E": "falling", "F": "falling", "G": "falling"}
    frames = {s: fixtures.trend_frame("up" if g == "rising" else "down") for s, g in groups.items()}
    spec = {**fixtures.BACKTEST_SPEC, "entry": {"signal": ["ind.strength == 1"]},
            "inputs": {"groups": {"ind": {"map": groups, "series": "member_baskets"}},
                       "ranks": {"strength": {"over": "ind", "score": [{"column": "roc126"}]}}}}
    extras, gaps = spec_inputs.build(
        frames, spec, strategy.expressions(spec), 2,
        series_loader=lambda ref, years: basket.build(list(ref), loader=lambda s, p: (frames[s], [])))
    last = {s: extras[s]["ind.strength"].iloc[-1] for s in groups}
    check("three rising stocks outrank four falling ones, each stock reading its own group",
          last == {"A": 1, "B": 1, "C": 1, "D": 2, "E": 2, "F": 2, "G": 2}, (last, gaps))


def _series(n, slope):
    return [100.0 * (1 + slope) ** i for i in range(n)]


def test_sector_screen_universe_and_peaks():
    save("hot", ["A", "B", "C"])
    curves = {sector_scan.NIFTY: [100.0] * 250, "basket:hot": _series(250, 0.012),
              "industry:Capital Goods": _series(250, 0.001)}

    def closes(ticker, fresh=False):
        return curves.get(ticker, [100.0] * 250)
    with mock.patch.object(universe, "industries", return_value=({"X": "Capital Goods"}, [])):
        spec = {"screening": {"metric": "rs_vs_nifty"}, "ranking": {"top_n": 20},
                "universe": {"indices": "none", "baskets": ["hot"], "industries": True}}
        result = sector_scan.scan(spec, closes_fn=closes)
    rows = {r["sector"]: r for r in result["shortlist"]}
    check("baskets and industries are ranked like indices", set(rows) == {"hot", "Capital Goods"}, result)
    check("a row names its kind and reference", rows["hot"]["kind"] == "basket" and rows["hot"]["ticker"] == "basket:hot")
    check("a steep basket is flagged parabolic", "parabolic" in rows["hot"]["peak_flags"] and rows["hot"]["stage"] == 2, rows["hot"])
    check("a gentle one is not", rows["Capital Goods"]["peak_flags"] == [], rows["Capital Goods"])
    default = sector_scan.scan(None, closes_fn=closes)
    check("the default universe is still the index map", all(r["kind"] == "index" for r in default["shortlist"]))
    bad = sector_scan.scan({"universe": {"indices": "bogus"}}, closes_fn=closes)
    check("an invalid universe refuses before fetching", bad["shortlist"] == [] and bad["gaps"], bad)


def test_peak_read():
    down = list(np.linspace(200, 100, 260))
    read = sector_scan.peak_read(down)
    check("a falling series under a falling average with lower highs is stage4",
          read["stage"] == 4 and "stage4" in read["peak_flags"], read)
    flat = sector_scan.peak_read([100.0] * 260)
    check("a flat series has no stage and no flag", flat["stage"] is None and flat["peak_flags"] == [], flat)


if __name__ == "__main__":
    run(globals())
