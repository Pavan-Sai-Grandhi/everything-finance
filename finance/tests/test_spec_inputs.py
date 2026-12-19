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



def sector_spec(signal=None, series=None):
    spec = {**fixtures.BACKTEST_SPEC, "inputs": {
        "groups": {"sector": {"map": {"AAA": "Strong", "BBB": "Weak", "CCC": "Orphan"},
                              "series": series or {"Strong": "^S", "Weak": "^W", "Middle": "^M"}}},
        "ranks": {"srs": {"over": "sector", "score": [{"column": "roc126", "weight": 1}]}}}}
    spec["entry"] = {"signal": fixtures.BACKTEST_SPEC["entry"]["signal"] + (signal or ["sector.srs_pct <= 0.34"])}
    return spec


SECTOR_SERIES = {"^S": index_frame(np.linspace(100, 400, 1500), start="2020-01-01"),
                 "^M": index_frame(np.linspace(100, 200, 1500), start="2020-01-01"),
                 "^W": index_frame(np.linspace(100, 110, 1500), start="2020-01-01")}


def test_groups_and_group_ranks():
    frames = {s: fixtures.trend_frame("up") for s in ("AAA", "BBB", "CCC")}
    spec = sector_spec(signal=["sector.roc126 > 0", "sector.srs_pct <= 0.34"])
    loads = []

    def loader(ticker, years):
        loads.append(ticker)
        return SECTOR_SERIES[ticker], []
    extras, gaps = spec_inputs.build(frames, spec, strategy.expressions(spec), 5, series_loader=loader)
    last = {s: extras[s].iloc[-1].to_dict() for s in frames}
    check("a symbol reads its own group's series",
          abs(last["AAA"]["sector.roc126"] - ta.roc(SECTOR_SERIES["^S"]["Close"], 126).reindex(frames["AAA"].index).iloc[-1]) < 1e-9, last)
    check("the group rank is across every group series, not just the run's groups",
          last["AAA"]["sector.srs_pct"] == 1 / 3 and last["BBB"]["sector.srs_pct"] == 1.0, last)
    check("every mapped series is loaded once for a group rank", sorted(loads) == ["^M", "^S", "^W"], loads)
    check("a symbol whose group has no series gets NaN and a gap",
          pd.isna(last["CCC"]["sector.srs_pct"]) and any("Orphan has no series (CCC)" in g for g in gaps), gaps)
    no_rank = sector_spec(signal=["sector.roc126 > 0"])
    loads.clear()
    spec_inputs.build(frames, no_rank, strategy.expressions(no_rank), 5, series_loader=loader)
    check("without a group rank only the run's groups load", sorted(loads) == ["^S", "^W"], loads)


def test_group_validation():
    for label, spec in [
        ("a rank over an unknown group is refused",
         {**sector_spec(), "inputs": {**sector_spec()["inputs"], "ranks": {"srs": {"over": "nope", "score": [{"column": "roc126"}]}}}}),
        ("a group column must be a feature or one of its ranks", sector_spec(signal=["sector.mom_pct < 1"])),
        ("a group needs map and series",
         {**sector_spec(), "inputs": {"groups": {"sector": {"map": "nse_industry"}}}}),
        ("a rotation cannot rank on a group rank",
         {**sector_spec(), "entry": {}, "exit": None, "rotation": {"rank": "srs", "every": 5, "top_k": 1}}),
    ]:
        try:
            strategy.validate_spec(spec, 500000)
            check(label, False)
        except ValueError:
            check(label, True)


def test_nse_sectors_mapping():
    from finance.sources import market
    mapped = spec_inputs._group_series("nse_sectors", {})
    check("nse_sectors maps NSE industries to the verified sector tickers",
          mapped["Information Technology"] == market.SECTOR_YF["IT"] and set(mapped.values()) <= set(market.SECTOR_YF.values()))


def test_backtest_sector_filter():
    def run_with(spec, symbol):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "spec.yml")
            import yaml
            with open(path, "w") as fh:
                yaml.safe_dump(spec, fh)
            with mock.patch.object(backtest, "load_ohlcv", return_value=(fixtures.trend_frame("up"), [])), \
                    mock.patch.object(spec_inputs, "default_series_loader", side_effect=lambda t, y: (SECTOR_SERIES[t], [])):
                return backtest.run(path, symbol, years=2, out=os.path.join(tmp, "r"))["data"]["trades"]
    check("a symbol in the top-third sector trades", run_with(sector_spec(), "AAA") > 0)
    check("a symbol in a bottom sector does not", run_with(sector_spec(), "BBB") == 0)



def test_reaction_sessions():
    idx = pd.date_range("2024-01-01", periods=10, freq="B")  # Mon 1 Jan .. Fri 12 Jan
    pos = spec_inputs.reaction_positions(idx, [
        "2024-01-02T14:00:00",   # before the close: that session
        "2024-01-03T15:30:00",   # at the close: next session
        "2024-01-06T11:00:00",   # Saturday: Monday
        "2024-01-09",            # no time: next session
        "2024-01-12T16:00:00",   # after the last bar: no session yet
    ])
    check("reaction sessions respect the 15:30 close and weekends", pos == [1, 3, 5, 7], pos)


def test_event_columns():
    idx = pd.date_range("2024-01-01", periods=30, freq="B")
    close = pd.Series(100.0, index=idx)
    close.iloc[25:] = 106.0
    vol = pd.Series(1000.0, index=idx)
    vol.iloc[25] = 3000.0
    frame = pd.DataFrame({"Open": close, "High": close, "Low": close, "Close": close, "Volume": vol})
    cols = spec_inputs.event_columns(frame, [str(idx[24].date()) + "T18:00:00"], "results")
    check("no event value before the first event", cols.iloc[:25].isna().all().all(), cols.iloc[20:27])
    check("age counts sessions from the reaction session",
          cols["results_age"].iloc[25] == 0 and cols["results_age"].iloc[29] == 4)
    check("the reaction-day return is carried", abs(cols["results_ret"].iloc[29] - 6.0) < 1e-9)
    check("the reaction-day volume multiple is carried", abs(cols["results_volx"].iloc[28] - 3.0) < 1e-9)


def drift_frame():
    np_ = np
    idx = pd.date_range("2022-01-03", periods=400, freq="B")
    base = np_.linspace(100, 160, 400) + np_.sin(np_.arange(400) / 7) * 2
    close = pd.Series(base, index=idx)
    close.iloc[300:] += 12   # a gap up on day 300 that holds
    vol = pd.Series(1000.0, index=idx)
    vol.iloc[300] = 4000.0
    return pd.DataFrame({"Open": close.shift(1).fillna(close.iloc[0]), "High": close + 2,
                         "Low": close - 2, "Close": close, "Volume": vol}, index=idx)


def test_backtest_event_entry():
    frame = drift_frame()
    spec = {**fixtures.BACKTEST_SPEC, "inputs": {"events": {"results": "nse_results"}},
            "entry": {"signal": ["results_age <= 2", "results_ret > 3", "results_volx > 2"]},
            "exit": {"stop": "recent_swing_low", "target": "min_rrr", "min_rrr": 2, "time_stop_sessions": 60}}
    stamp = str(frame.index[299].date()) + "T17:00:00"
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "spec.yml")
        import yaml
        with open(path, "w") as fh:
            yaml.safe_dump(spec, fh)
        with mock.patch.object(backtest, "load_ohlcv", return_value=(frame, [])), \
                mock.patch.object(spec_inputs, "default_events_loader", return_value=([stamp], [])):
            env = backtest.run(path, "AAA", years=2, out=os.path.join(tmp, "r"))
        import csv
        with open(env["data"]["trades_path"]) as fh:
            trades = list(csv.DictReader(fh))
    check("the event entry fires once, the session after the reaction day",
          len(trades) == 1 and trades[0]["entry_date"] == str(frame.index[301].date()), trades)


def test_events_file_loader():
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "events.yml")
        with open(path, "w") as fh:
            fh.write("abc: ['2024-01-02T14:00:00', '2024-04-02']\n")
        stamps, gaps = spec_inputs.default_events_loader(path, "ABC", 2)
        check("a file maps symbols to timestamps", stamps == ["2024-01-02T14:00:00", "2024-04-02"] and gaps == [])
        stamps, gaps = spec_inputs.default_events_loader(path, "XYZ", 2)
        check("a symbol absent from the file is a gap", stamps == [] and gaps, gaps)


if __name__ == "__main__":
    run(globals())
