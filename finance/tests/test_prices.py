#!/usr/bin/env python3
"""Offline unit tests for finance/sources/prices.py (data-spine prices fetcher)."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from finance.compute import ta
from finance.sources import filings, prices
from finance.tests.harness import check, rel_approx, run


SCAN_FIXTURE = {
    "totalCount": 2,
    "data": [
        {"s": "NSE:RELIANCE", "d": ["RELIANCE", 2951.25, 1.23, 35.8, 6543210, 1.99e13]},
        {"s": "NSE:TCS", "d": ["TCS", 3890.0, -0.45, -17.6, 1234567, 1.41e13]},
    ],
}

def _no_corporate_actions():
    """NSE's corporate-action list, offline, with nothing listed for the stock under test."""
    from unittest import mock
    return mock.patch.multiple(filings, price_actions=lambda: ({}, None), other_actions=lambda: ({}, None))


def _ohlcv_frame():
    import pandas as pd
    idx = pd.to_datetime(["2026-06-17", "2026-06-18", "2026-06-19"])
    return pd.DataFrame(
        {"Open": [2900.0, 2920.0, 2945.0], "High": [2935.0, 2950.0, 2960.0],
         "Low": [2890.0, 2915.0, 2940.0], "Close": [2925.0, 2948.0, 2951.0],
         "Volume": [5_000_000, 5_500_000, 6_543_210]},
        index=idx,
    )


# Yahoo daily bars as downloaded on 2026-12-30, before dividend adjustment:
# (date, open, high, low, close, adjusted close, volume).
# KPIL closed at 312.45 on 25 Nov 2020, exactly its 18 Nov high.
KPIL_TIE = [
    ('2020-10-28', 250.0, 251.5, 240.0, 249.3, 230.157181, 96065),
    ('2020-10-29', 245.0, 252.0, 243.0, 250.75, 231.495834, 119100),
    ('2020-10-30', 250.95, 253.25, 245.0, 249.9, 230.711075, 173170),
    ('2020-11-02', 249.9, 252.45, 247.05, 249.85, 230.664932, 172430),
    ('2020-11-03', 252.0, 255.7, 250.35, 253.1, 233.66539, 144041),
    ('2020-11-04', 252.5, 254.9, 246.0, 250.1, 230.895752, 164672),
    ('2020-11-05', 253.5, 254.3, 248.25, 250.85, 231.588165, 753439),
    ('2020-11-06', 250.0, 262.7, 250.0, 254.6, 235.050201, 557013),
    ('2020-11-09', 259.9, 261.5, 255.0, 257.95, 238.14299, 183419),
    ('2020-11-10', 261.0, 261.0, 253.05, 256.8, 237.081253, 234777),
    ('2020-11-11', 258.0, 261.0, 250.4, 255.25, 235.650284, 1600826),
    ('2020-11-12', 256.55, 258.0, 245.25, 249.45, 230.295654, 865714),
    ('2020-11-13', 250.3, 257.5, 249.0, 256.1, 236.435028, 375199),
    ('2020-11-14', 265.0, 304.8, 261.0, 279.0, 257.576599, 695499),
    ('2020-11-17', 288.0, 299.0, 285.0, 296.95, 274.148285, 1012709),
    ('2020-11-18', 297.0, 312.45, 292.5, 301.1, 277.979645, 676904),
    ('2020-11-19', 300.0, 306.0, 296.0, 302.95, 279.687592, 516383),
    ('2020-11-20', 305.0, 311.25, 305.0, 307.65, 284.026703, 383463),
    ('2020-11-23', 310.0, 311.0, 294.0, 298.95, 275.994751, 375250),
    ('2020-11-24', 302.9, 302.9, 289.15, 291.3, 268.932129, 245000),
    ('2020-11-25', 295.8, 315.95, 295.3, 312.45, 288.45813, 1238702),
    ('2020-11-26', 316.0, 323.4, 313.0, 316.3, 292.012482, 518905),
]
# TCS went ex a 5 rupee dividend on 16 Jul 2020.
TCS_DIVIDEND = [
    ('2020-07-14', 2210.0, 2239.0, 2165.0, 2171.95, 1848.00769, 2976738),
    ('2020-07-15', 2185.0, 2260.0, 2181.1, 2233.9, 1900.71814, 5569321),
    ('2020-07-16', 2244.0, 2333.0, 2220.1, 2234.75, 1905.706665, 8582118),
    ('2020-07-17', 2237.0, 2243.9, 2190.05, 2200.75, 1876.712891, 4509135),
]


def _adjusted_history(rows):
    """`history_df` of a Yahoo reading, with the download replaced by that reading."""
    from unittest import mock
    import tempfile
    import types
    import pandas as pd
    frame = pd.DataFrame([r[1:] for r in rows], index=pd.to_datetime([r[0] for r in rows]),
                         columns=["Open", "High", "Low", "Close", "Adj Close", "Volume"])
    fake = types.SimpleNamespace(download=lambda *args, **kwargs: frame)
    with tempfile.TemporaryDirectory() as root, \
            mock.patch.dict(os.environ, {"EVERYTHING_FINANCE_ARTIFACTS": root}), \
            mock.patch.dict(sys.modules, {"yfinance": fake}), _no_corporate_actions():
        return prices.history_df("KPIL", "1y", adjusted=True)[0]


def test_parse_scan():
    rows = prices._parse_scan(SCAN_FIXTURE, prices.QUOTE_COLUMNS)
    check("parse_scan returns one row per data entry", len(rows) == 2)
    r0 = rows[0]
    check("parse_scan strips the NSE: prefix to a bare symbol", r0["symbol"] == "RELIANCE")
    check("parse_scan records the exchange", r0["exchange"] == "NSE")
    check("parse_scan aligns close to the column order", r0["close"] == 2951.25, r0)
    check("parse_scan coerces numerics to float", isinstance(r0["volume"], float))
    check("parse_scan keeps name as text", r0["name"] == "RELIANCE")


def test_parse_scan_empty():
    check("parse_scan of an empty payload is []", prices._parse_scan({}, prices.QUOTE_COLUMNS) == [])
    check("parse_scan of None is []", prices._parse_scan(None, prices.QUOTE_COLUMNS) == [])


def test_quote_body_no_auth():
    body = prices._quote_body("reliance", prices.QUOTE_COLUMNS)
    check("quote_body targets the NSE ticker", body["symbols"]["tickers"] == ["NSE:RELIANCE"])
    check("quote_body carries the requested columns", body["columns"] == prices.QUOTE_COLUMNS)
    check("quote_body has no auth field", "auth" not in body and "session" not in body)


def test_screen_body_india_params():
    body = prices._screen_body([{"left": "close", "operation": "greater", "right": 100}],
                               prices.SCREEN_COLUMNS, limit=25)
    check("screen_body sets the India market (A2)", body["markets"] == ["india"])
    check("screen_body keeps the filter rows", body["filter"][0]["left"] == "close")
    check("screen_body honors the limit range", body["range"] == [0, 25])
    ready = prices._screen_body({"filter": [], "sort": {"sortBy": "name", "sortOrder": "asc"}},
                                prices.SCREEN_COLUMNS)
    check("screen_body passes a ready payload's sort through", ready["sort"]["sortBy"] == "name")
    basket = {"symbols": {"tickers": ["NSE:TCS"]}}
    body = prices._screen_body(basket, prices.SCREEN_COLUMNS)
    check("a basket-only payload stays a basket", body["symbols"] == basket["symbols"], body)
    check("payload keys never become filter strings", body.get("filter", []) == [{"left":"exchange","operation":"equal","right":"NSE"}], body)



def test_df_to_candles():
    candles = prices._df_to_candles(_ohlcv_frame())
    check("df_to_candles emits one candle per bar", len(candles) == 3)
    check("df_to_candles dates are ISO", candles[0]["date"] == "2026-06-17")
    check("df_to_candles last close is right", candles[-1]["close"] == 2951.0)
    check("df_to_candles ohlcv are floats", all(isinstance(candles[0][k], float)
          for k in ("open", "high", "low", "close", "volume")))
    check("df_to_candles of an empty frame is []", prices._df_to_candles(None) == [])


def test_df_to_candles_multiindex():
    import pandas as pd
    df = _ohlcv_frame()
    df.columns = pd.MultiIndex.from_product([df.columns, ["RELIANCE"]])
    candles = prices._df_to_candles(df)
    check("df_to_candles flattens yfinance MultiIndex columns", len(candles) == 3 and candles[-1]["close"] == 2951.0)


def test_a_close_equal_to_the_20_day_high_is_no_breakout():
    # Intent: a close that only ties the 20-day high must not count as a breakout.
    df = _adjusted_history(KPIL_TIE)
    above = ta.feature_series(df, "new_high_20")
    check("a tie with the 20-day high is not a new high", not above.loc["2020-11-25"], df.tail(8))
    check("the next close, 0.35 above the 20-day high, is one", above.loc["2020-11-26"], df.tail(8))


def test_adjusted_closes_are_yahoos():
    # Intent: evening out Yahoo's rounding must leave the dividend adjustment itself alone.
    for name, rows in (("between dividends", KPIL_TIE), ("across a dividend", TCS_DIVIDEND)):
        df = _adjusted_history(rows)
        check(f"adjusted closes match Yahoo's {name}",
              len(df) == len(rows) and all(rel_approx(c, r[5]) for c, r in zip(df["Close"], rows)), df)


def test_reconcile_decision():
    diverged, pct = prices._diverges(2951.0, 2950.0, 0.01)
    check("reconcile agrees within tolerance", diverged is False and pct < 0.01)
    diverged, pct = prices._diverges(3100.0, 2950.0, 0.01)
    check("reconcile flags a >tolerance divergence (A5)", diverged is True and pct > 0.01)
    diverged, pct = prices._diverges(None, 2950.0, 0.01)
    check("reconcile is None when a close is missing", diverged is None)
    diverged, pct = prices._diverges(2950.0, 0, 0.01)
    check("reconcile is None on a zero denominator", diverged is None)


def test_envelope_shape():
    env = prices._envelope(True, "TradingView", {"x": 1}, [])
    for k in ("ok", "source", "fetched_at", "data", "gaps"):
        check(f"envelope has {k}", k in env)
    check("envelope ok is a bool", isinstance(env["ok"], bool))
    check("envelope gaps is a list", isinstance(env["gaps"], list))


def test_norm():
    check("norm strips .NS", prices._norm("reliance.ns") == "RELIANCE")
    check("norm strips an exchange prefix", prices._norm("NSE:TCS") == "TCS")


def test_quote_uses_requested_issuer_and_rejects_bad_quotes():
    from unittest import mock
    from copy import deepcopy
    import tempfile
    with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, {"EVERYTHING_FINANCE_ARTIFACTS": root}):
        with mock.patch.object(prices, "_scan_post", return_value=(SCAN_FIXTURE, None)):
            result = prices.quote("TCS", fresh=True)
        check("quote selects requested issuer instead of first row", result["ok"] and result["data"]["symbol"] == "TCS" and result["data"]["close"] == 3890, result)
        for payload in ({"data":[SCAN_FIXTURE["data"][0]]}, {"data":"bad"},
                        {"data":[SCAN_FIXTURE["data"][1],SCAN_FIXTURE["data"][1]]},
                        {"data":[{"s":7,"d":[1]}]}, {"data":[{"s":"NSE:TCS","d":"bad"}]}):
            with mock.patch.object(prices, "_scan_post", return_value=(payload, None)):
                result = prices.quote("TCS", fresh=True)
            check("wrong or malformed quote is a gap", not result["ok"] and bool(result["gaps"]), result)
        for close in (None, True, -1, 0, float("inf")):
            payload=deepcopy(SCAN_FIXTURE)
            payload["data"][1]["d"][1]=close
            with mock.patch.object(prices, "_scan_post", return_value=(payload, None)):
                result=prices.quote("TCS", fresh=True)
            check("unusable close cannot become a successful quote", not result["ok"], result)
        wrong = prices._envelope(True, "TradingView", {"symbol":"RELIANCE", "exchange":"NSE", "close":100}, [])
        with mock.patch.object(prices, "_read_cache", return_value=wrong), mock.patch.object(prices, "_scan_post", return_value=(SCAN_FIXTURE,None)) as fetch:
            result=prices.quote("TCS")
        check("wrong cached identity is refetched", fetch.called and result["data"]["symbol"]=="TCS", result)


def test_price_cache_identity_is_contained_and_distinct():
    from pathlib import Path
    from unittest import mock
    import tempfile
    with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, {"EVERYTHING_FINANCE_ARTIFACTS": root}):
        first = Path(prices._cache_path("history", "../../escape", "../../period", False))
        check("untrusted cache identity remains inside price cache", first.parent == Path(root)/"cache"/"prices")
        check("adjustment has distinct cache identity", prices._cache_path("history", "TCS", "1y", False) != prices._cache_path("history", "TCS", "1y", True))
        check("cache identity stable for same request", first == Path(prices._cache_path("history", "../../escape", "../../period", False)))


def test_history_validates_actual_download_and_reports_drops():
    from unittest import mock
    import tempfile
    import types
    frame = _ohlcv_frame()
    frame.loc[frame.index[1], "Close"] = float("nan")
    fake = types.SimpleNamespace(download=mock.Mock(return_value=frame))
    with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, {"EVERYTHING_FINANCE_ARTIFACTS":root}), mock.patch.dict(sys.modules, {"yfinance":fake}), _no_corporate_actions():
        result=prices.history("RELIANCE", fresh=True)
    check("valid candles remain usable", result["ok"] and result["data"]["bars"]==2, result)
    check("missing historical close is a visible gap", bool(result["gaps"]), result)
    check("invalid candle count describes missing data honestly", result["data"].get("bars_dropped_invalid")==1, result)
    check("finite close does not claim settlement", "bars_dropped_unsettled" not in result["data"], result)


def test_history_rejects_invalid_geometry_and_duplicate_dates():
    from unittest import mock
    import tempfile
    import types
    import pandas as pd
    for column, value in (("High",1), ("Low",9999), ("Open",0), ("Volume",-1)):
        frame=_ohlcv_frame();frame.loc[frame.index[1],column]=value
        fake=types.SimpleNamespace(download=mock.Mock(return_value=frame))
        with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, {"EVERYTHING_FINANCE_ARTIFACTS":root}), mock.patch.dict(sys.modules, {"yfinance":fake}), _no_corporate_actions():
            result=prices.history("RELIANCE",fresh=True)
        check("invalid OHLCV excluded with gap",result["data"]["bars"]==2 and bool(result["gaps"]),(column,result))
    frame=_ohlcv_frame();frame=pd.concat([frame,frame.iloc[[1]]])
    fake=types.SimpleNamespace(download=mock.Mock(return_value=frame))
    with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, {"EVERYTHING_FINANCE_ARTIFACTS":root}), mock.patch.dict(sys.modules, {"yfinance":fake}), _no_corporate_actions():
        result=prices.history("RELIANCE",fresh=True)
    check("ambiguous duplicate session excluded entirely", result["data"]["bars"]==2 and all(c["date"]!="2026-06-18" for c in result["data"]["candles"]), result)


def test_history_cache_checks_identity_and_today_is_unverified():
    from unittest import mock
    from datetime import date
    import tempfile
    import types
    fake=types.SimpleNamespace(download=mock.Mock(return_value=_ohlcv_frame()))
    bad=prices._envelope(True,"yfinance",{"symbol":"OTHER","period":"1y","adjusted":False,"candles":[]},[])
    with tempfile.TemporaryDirectory() as root, mock.patch.dict(os.environ, {"EVERYTHING_FINANCE_ARTIFACTS":root}), mock.patch.dict(sys.modules, {"yfinance":fake}), _no_corporate_actions():
        with mock.patch.object(prices,"_read_cache",return_value=bad):
            result=prices.history("RELIANCE")
        check("wrong history cache refetched", fake.download.called and result["data"]["bars"]==3,result)
        fake.download.reset_mock()
        cached=prices.history("RELIANCE")
        check("validated history cache reused",not fake.download.called and cached["data"]==result["data"])
        frame=_ohlcv_frame().iloc[[-1]].copy()
        import pandas as pd
        frame.index=pd.to_datetime([date.today().isoformat()])
        fake.download.return_value=frame
        result=prices.history("RELIANCE",fresh=True)
        check("finite current-day close is explicitly unverified",result["ok"] and any("completion is not verified" in gap for gap in result["gaps"]),result)


def test_screen_input_errors_stop_before_fetch():
    from unittest import mock
    for kwargs in ({"limit":0},{"limit":True},{"limit":1.5},{"columns":"close"},
                   {"columns":["close","close"]},{"filters":"close > 100"}):
        args={"filters":[],**kwargs}
        with mock.patch.object(prices,"_scan_post") as fetch:
            result=prices.screen(**args)
        check("invalid scanner inputs rejected locally",not fetch.called and not result["ok"] and bool(result["gaps"]),args)


def test_screen_bad_rows_are_visible_and_candidates_are_unique_nse():
    from unittest import mock
    payload={"data":[{"s":"NSE:TCS","d":[100]}, {"s":"NSE:TCS","d":[100]},
                     {"s":"BSE:TCS","d":[100]}, {"s":"NSE:BAD","d":"bad"},
                     {"s":"NSE:ZERO","d":[0]}]}
    with mock.patch.object(prices,"_scan_post",return_value=(payload,None)):
        result=prices.screen([],columns=["close"],limit=10)
    check("unique usable NSE candidates only",result["data"]["candidates"]==["TCS"],result)
    check("excluded screen rows produce gaps",bool(result["gaps"]),result)
    with mock.patch.object(prices,"_scan_post",return_value=({"error":"fixture"},None)):
        result=prices.screen([])
    check("malformed response not described as no matches", not result["ok"] and any("malformed" in gap for gap in result["gaps"]),result)


if __name__ == "__main__":
    run(globals())
