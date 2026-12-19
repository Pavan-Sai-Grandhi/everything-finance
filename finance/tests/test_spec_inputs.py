#!/usr/bin/env python3
"""Offline tests for finance/compute/spec_inputs.py and its use by the screen and backtest."""
import os
import sys
import tempfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from finance.compute import backtest, screen, spec_inputs, strategy, ta
from finance.tests.harness import check, run
from finance.tests import fixtures

pd = ta.pd
np = ta.np


def index_frame(closes, start="2022-01-03"):
    idx = pd.date_range(start, periods=len(closes), freq="B")
    close = pd.Series([float(c) for c in closes], index=idx)
    return pd.DataFrame({"Open": close, "High": close + 1, "Low": close - 1,
                         "Close": close, "Volume": 0.0}, index=idx)


def regime_spec(**extra):
    spec = {**fixtures.BACKTEST_SPEC, "inputs": {"series": {"mkt": "^CRSLDX"}}}
    spec["entry"] = {"signal": fixtures.BACKTEST_SPEC["entry"]["signal"] + ["mkt.Close > mkt.sma200"]}
    spec.update(extra)
    return spec


def test_validation():
    spec = regime_spec()
    check("a declared alias with a ta token validates",
          strategy.validate_spec(spec, 500000) == (500000.0, 1.0))
    undeclared = {**spec, "inputs": {}}
    try:
        strategy.validate_spec(undeclared, 500000)
        check("an undeclared alias is refused", False)
    except ValueError as exc:
        check("an undeclared alias is refused", "does not declare" in str(exc), str(exc))
    bad = regime_spec()
    bad["entry"] = {"signal": ["mkt.notacolumn > 1"]}
    try:
        strategy.validate_spec(bad, 500000)
        check("an unknown input column is refused", False)
    except ValueError as exc:
        check("an unknown input column is refused", "not an OHLCV column" in str(exc), str(exc))
    check("a dotted token is not a feature of the symbol itself",
          "sma200" not in strategy.referenced_features(regime_spec()))
    check("decimals are not read as aliases", spec_inputs.dotted(["Volume > 1.5 * vol10"]) == {})


def test_as_of_has_no_lookahead():
    ext = index_frame([1, 2, 3, 4, 5])
    target = pd.DatetimeIndex([ext.index[1] + pd.Timedelta(hours=12), ext.index[3], ext.index[-1] + pd.Timedelta(days=30)])
    out = spec_inputs.as_of(ext[["Close"]], target)
    check("a bar between input dates sees the earlier value", out["Close"].iloc[0] == 2.0, out)
    check("a matching date sees that day's value", out["Close"].iloc[1] == 4.0, out)
    check("an input older than STALE_DAYS is missing, not carried", pd.isna(out["Close"].iloc[2]), out)


def test_build_columns_and_failure():
    sym = fixtures.trend_frame("up")
    ext = index_frame(np.linspace(100, 300, 500), start="2021-06-01")
    extras, gaps = spec_inputs.build({"A": sym}, regime_spec(), strategy.expressions(regime_spec()), 5,
                                     series_loader=lambda ticker, years: (ext, []))
    cols = sorted(extras["A"].columns)
    check("only the read columns are built, prefixed", cols == ["mkt.Close", "mkt.sma200"], cols)
    check("input columns sit on the symbol's sessions", extras["A"].index.equals(sym.index))
    expect = spec_inputs.as_of(ta.sma(ext["Close"], 200).to_frame("v"), sym.index)["v"]
    check("input indicators are computed on the input's own history",
          np.allclose(extras["A"]["mkt.sma200"].to_numpy(), expect.to_numpy(), equal_nan=True))
    extras, gaps = spec_inputs.build({"A": sym}, regime_spec(), strategy.expressions(regime_spec()), 5,
                                     series_loader=lambda ticker, years: (None, ["fixture outage"]))
    check("a failed input is a named gap", any("fixture outage" in g for g in gaps) and any("never hold" in g for g in gaps), gaps)
    check("a failed input leaves NaN columns", extras["A"]["mkt.Close"].isna().all())
    extras, gaps = spec_inputs.build({"A": sym}, fixtures.BACKTEST_SPEC, strategy.expressions(fixtures.BACKTEST_SPEC), 5,
                                     series_loader=lambda *a: (_ for _ in ()).throw(AssertionError("fetched")))
    check("a spec without inputs fetches nothing", extras == {"A": None} and gaps == [])


def _run_backtest(spec, ext):
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "spec.yml")
        import yaml
        with open(path, "w") as fh:
            yaml.safe_dump(spec, fh)
        with mock.patch.object(backtest, "load_ohlcv", return_value=(fixtures.trend_frame("up"), [])), \
                mock.patch.object(spec_inputs, "default_series_loader", return_value=(ext, [])):
            return backtest.run(path, "AAA", years=2, out=os.path.join(tmp, "r"))


def test_backtest_regime_gate():
    up = index_frame(np.linspace(100, 300, 1500), start="2020-01-01")
    down = index_frame(np.linspace(300, 100, 1500), start="2020-01-01")
    base = _run_backtest(fixtures.BACKTEST_SPEC, up)
    gated_up = _run_backtest(regime_spec(), up)
    gated_down = _run_backtest(regime_spec(), down)
    check("an index above its 200-SMA leaves the trades untouched",
          gated_up["data"]["trades"] == base["data"]["trades"] > 0,
          (gated_up["data"]["trades"], base["data"]["trades"]))
    check("an index below its 200-SMA blocks every entry", gated_down["data"]["trades"] == 0, gated_down["data"])


def test_screen_reads_inputs():
    spec = {**fixtures.SCREEN_SPEC, "inputs": {"series": {"mkt": "^NSEI"}}}
    spec["entry"] = {"signal": fixtures.SCREEN_SPEC["entry"]["signal"] + ["mkt.Close > mkt.sma200"]}
    loader = lambda sym: fixtures.screen_frame("uptrend")
    up = index_frame(np.linspace(100, 300, 1500), start="2020-01-01")
    down = index_frame(np.linspace(300, 100, 1500), start="2020-01-01")
    with mock.patch.object(spec_inputs, "default_series_loader", return_value=(up, [])):
        passed = screen.screen_compute(["AAA"], spec, 2, 500000, loader=loader)
    with mock.patch.object(spec_inputs, "default_series_loader", return_value=(down, [])):
        blocked = screen.screen_compute(["AAA"], spec, 2, 500000, loader=loader)
    check("the live screen passes when the input condition holds", len(passed["candidates"]) == 1, passed)
    check("the live screen rejects when it fails",
          not blocked["candidates"] and "fail: mkt.Close > mkt.sma200" in blocked["rejected"][0]["why"], blocked)


def test_new_tokens():
    close = pd.Series(np.linspace(100, 200, 300))
    df = pd.DataFrame({"Close": close})
    check("roc126 is the 126-session percent return",
          abs(ta.feature_series(df, "roc126").iloc[-1] - 100 * (close.iloc[-1] / close.iloc[-127] - 1)) < 1e-9)
    rv = ta.feature_series(df, "retvol126")
    vol = np.log(close).diff().rolling(252).std().iloc[-1] * np.sqrt(252)
    check("retvol126 divides the return by annualised 252-session volatility",
          abs(rv.iloc[-1] - (close.iloc[-1] / close.iloc[-127] - 1) / vol) < 1e-9)
    check("retvol is missing before a year of history", pd.isna(rv.iloc[200]))


if __name__ == "__main__":
    run(globals())
