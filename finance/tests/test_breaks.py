#!/usr/bin/env python3
"""Offline tests for price breaks: which sessions are marked, and what never crosses one.

Intent: the task that asked for this — Yahoo leaves some demergers and bonuses unadjusted, so
the engine must detect or flag such price jumps and not signal across them.
"""
import contextlib
import math
import os
import sys
import tempfile
import types
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from finance.compute import backtest, basket, rotation, spec_inputs, strategy, ta, technicals, trade_check
from finance.sources import filings, prices
from finance.tests.harness import approx, check, run

pd = ta.pd

# Yahoo daily bars as downloaded on 2026-12-30, before dividend adjustment:
# (date, open, high, low, close, adjusted close, volume).
YAHOO = {
    # Bonus 1:2, ex 4 Jun 2026, applied from 1 Jan 2026.
    "TRENT": [
        ('2025-12-08', 4183.1, 4202.0, 4075.1, 4090.5, 4084.464355, 1028704),
        ('2025-12-09', 4049.6, 4118.1, 3988.0, 4085.4, 4079.371826, 1671211),
        ('2025-12-10', 4080.0, 4138.0, 4010.1, 4018.3, 4012.371094, 737740),
        ('2025-12-11', 4022.0, 4060.6, 3930.1, 4047.5, 4041.527832, 1815905),
        ('2025-12-12', 4077.9, 4092.8, 4049.9, 4075.4, 4069.386719, 534723),
        ('2025-12-15', 4067.0, 4129.2, 4012.5, 4109.0, 4102.937012, 459769),
        ('2025-12-16', 4115.0, 4143.7, 4085.5, 4108.7, 4102.637695, 562479),
        ('2025-12-17', 4100.1, 4119.9, 4036.0, 4045.2, 4039.231201, 460320),
        ('2025-12-18', 4050.0, 4056.8, 3993.7, 4030.0, 4024.053711, 614346),
        ('2025-12-19', 4034.0, 4072.0, 4025.0, 4062.2, 4056.206055, 501005),
        ('2025-12-22', 4080.0, 4225.0, 4063.9, 4206.8, 4200.592773, 1316448),
        ('2025-12-23', 4234.0, 4236.1, 4176.6, 4189.4, 4183.218262, 662345),
        ('2025-12-24', 4209.0, 4313.3, 4183.1, 4289.6, 4283.270508, 960632),
        ('2025-12-26', 4290.0, 4338.4, 4263.0, 4285.3, 4278.976562, 1029780),
        ('2025-12-29', 4303.2, 4319.9, 4211.1, 4226.0, 4219.764648, 423139),
        ('2025-12-30', 4226.0, 4257.7, 4187.8, 4207.7, 4201.491699, 670540),
        ('2025-12-31', 4225.0, 4288.1, 4212.0, 4279.0, 4272.686523, 426359),
        ('2026-01-01', 2852.67, 2872.0, 2837.2, 2864.93, 2860.706055, 561898),
        ('2026-01-02', 2866.67, 2958.6, 2859.73, 2939.73, 2935.395752, 1343563),
        ('2026-01-05', 2939.73, 2971.33, 2904.67, 2953.2, 2948.842529, 764686),
        ('2026-01-06', 2805.53, 2805.53, 2662.67, 2698.4, 2694.418457, 9216280),
        ('2026-01-07', 2700.0, 2714.33, 2658.8, 2707.0, 2703.005859, 2216505),
        ('2026-01-08', 2719.2, 2729.67, 2653.33, 2660.27, 2656.341309, 1294783),
        ('2026-01-09', 2653.33, 2672.67, 2634.0, 2648.6, 2644.692139, 1153431),
        ('2026-01-12', 2660.0, 2710.67, 2639.27, 2704.27, 2700.276367, 1362049),
        ('2026-01-13', 2705.33, 2706.67, 2551.87, 2614.6, 2610.742188, 2478213),
        ('2026-01-14', 2604.0, 2633.33, 2590.8, 2621.47, 2617.598633, 1082931),
        ('2026-01-15', 2621.47, 2621.47, 2621.47, 2621.47, 2617.598633, 0),
        ('2026-01-16', 2606.67, 2651.87, 2593.33, 2599.8, 2595.964111, 1300899),
        ('2026-01-19', 2599.73, 2637.27, 2587.33, 2630.4, 2626.518799, 933921),
        ('2026-01-20', 2642.0, 2642.6, 2546.2, 2557.4, 2553.626465, 1369123),
        ('2026-01-21', 2557.33, 2564.07, 2462.07, 2509.6, 2505.897217, 2146752),
        ('2026-01-22', 2516.4, 2565.93, 2511.73, 2535.87, 2532.125, 1749508),
        ('2026-01-23', 2560.0, 2560.0, 2496.0, 2503.93, 2500.23877, 711565),
        ('2026-01-27', 2517.73, 2545.33, 2478.73, 2530.07, 2526.333496, 1495369),
        ('2026-01-28', 2538.67, 2583.0, 2534.07, 2576.0, 2572.198975, 969787),
        ('2026-01-29', 2566.67, 2571.8, 2505.33, 2549.2, 2545.438477, 1154493),
        ('2026-01-30', 2543.33, 2561.2, 2500.73, 2523.67, 2519.943115, 1605357),
    ],
    # Bonus 1:4, ex 4 Jul 2025, applied from 1 Jan 2025: a gap under 25%.
    "CONCOR": [
        ('2024-12-27', 781.0, 787.8, 778.0, 784.15, 759.269653, 729821),
        ('2024-12-30', 785.1, 789.5, 771.6, 779.3, 754.573364, 1350115),
        ('2024-12-31', 779.3, 792.35, 773.0, 788.0, 762.997375, 559314),
        ('2025-01-01', 629.6, 632.32, 620.4, 623.44, 603.658752, 553843),
        ('2025-01-02', 627.2, 632.0, 620.52, 631.76, 611.714783, 450577),
        ('2025-01-03', 631.76, 636.32, 626.4, 628.64, 608.693726, 900001),
    ],
    # Demerger, ex 19 Oct 2022.
    "AARTIIND": [
        ('2022-10-14', 787.0, 792.0, 778.8, 780.5, 771.790833, 604976),
        ('2022-10-17', 778.0, 807.9, 770.0, 788.05, 779.256592, 1918905),
        ('2022-10-18', 792.0, 795.6, 738.0, 744.9, 736.588135, 2022998),
        ('2022-10-19', 650.1, 710.0, 642.3, 683.35, 675.724915, 4050217),
        ('2022-10-20', 684.0, 700.0, 681.25, 686.6, 678.938599, 1583964),
        ('2022-10-21', 692.6, 696.85, 675.0, 677.9, 670.335754, 638757),
    ],
    # A real 22% opening gap.
    "IRFC": [
        ('2024-01-12', 109.0, 114.0, 108.85, 113.4, 107.911362, 199380642),
        ('2024-01-15', 113.4, 113.4, 113.4, 113.4, 107.911362, 0),
        ('2024-01-16', 138.6, 146.8, 136.15, 141.85, 134.98436, 492705331),
        ('2024-01-17', 138.0, 150.7, 133.05, 149.1, 141.883469, 336463589),
        ('2024-01-18', 153.0, 155.0, 136.3, 146.25, 139.171417, 272134347),
    ],
    # A halved price with no NSE action for it.
    "CDSL": [
        ('2017-06-30', 250.0, 269.95, 250.0, 261.75, 236.262619, 49138291),
        ('2017-07-03', 131.0, 132.35, 121.57, 131.07, 118.311836, 28891226),
        ('2017-07-04', 131.75, 135.45, 131.5, 132.65, 119.733459, 8969060),
        ('2017-07-05', 132.95, 133.25, 131.07, 131.98, 119.124214, 3755496),
        ('2017-07-06', 132.2, 149.2, 131.2, 146.95, 132.641037, 34800662),
    ],
}
# The week around TRENT's break, for stocks with none in it.
NEW_YEAR = {
    "IRFC": [
        ('2025-12-29', 135.0, 137.17, 125.75, 126.35, 123.155045, 80360842),
        ('2025-12-30', 126.35, 126.67, 123.66, 124.59, 121.439545, 29253088),
        ('2025-12-31', 124.95, 127.5, 124.39, 124.62, 121.468788, 27013969),
        ('2026-01-01', 125.31, 126.22, 124.01, 125.79, 122.609207, 16340819),
        ('2026-01-02', 126.45, 128.95, 125.59, 128.48, 125.231178, 25385604),
    ],
    "CDSL": [
        ('2025-12-29', 1482.7, 1484.0, 1460.4, 1463.5, 1450.270874, 1145867),
        ('2025-12-30', 1459.0, 1466.9, 1421.0, 1433.9, 1420.938477, 2130446),
        ('2025-12-31', 1436.0, 1456.0, 1435.0, 1443.6, 1430.550781, 1144940),
        ('2026-01-01', 1443.7, 1452.0, 1436.0, 1446.2, 1433.127197, 681478),
        ('2026-01-02', 1446.2, 1467.8, 1440.9, 1466.6, 1453.342896, 1061313),
    ],
    "SIEMENS": [
        ('2025-12-29', 3100.9, 3108.3, 3050.0, 3054.3, 3039.364746, 157194),
        ('2025-12-30', 3056.1, 3063.5, 2993.4, 3029.5, 3014.685791, 406282),
        ('2025-12-31', 3045.0, 3080.0, 3031.6, 3063.3, 3048.320557, 114705),
        ('2026-01-01', 3072.0, 3095.7, 3050.2, 3091.3, 3076.183594, 68164),
        ('2026-01-02', 3094.8, 3117.2, 3058.4, 3097.7, 3082.552246, 283939),
    ],
}


# The sessions before TRENT's readings above: enough for a 20-session volume average before the break.
TRENT_NOVEMBER = [
    ('2025-11-21', 4397.0, 4397.0, 4355.0, 4359.1, 4352.667969, 411274),
    ('2025-11-24', 4370.0, 4370.0, 4299.0, 4310.9, 4304.539062, 1144110),
    ('2025-11-25', 4310.9, 4319.5, 4235.8, 4243.9, 4237.638184, 1019740),
    ('2025-11-26', 4246.5, 4352.6, 4246.5, 4292.4, 4286.066406, 804098),
    ('2025-11-27', 4305.5, 4320.1, 4244.0, 4266.1, 4259.805176, 669342),
    ('2025-11-28', 4276.1, 4283.2, 4236.8, 4250.4, 4244.128418, 549814),
    ('2025-12-01', 4270.0, 4285.0, 4199.9, 4215.9, 4209.679199, 542859),
    ('2025-12-02', 4218.1, 4239.6, 4203.0, 4226.5, 4220.263672, 491997),
    ('2025-12-03', 4226.0, 4226.3, 4158.0, 4188.2, 4182.020508, 709367),
    ('2025-12-04', 4188.1, 4234.8, 4161.1, 4215.8, 4209.579102, 427254),
    ('2025-12-05', 4215.0, 4225.0, 4165.0, 4183.1, 4176.927734, 679735),
]


def _nse(symbol, ex_date, subject):
    return {"symbol": symbol, "exDate": ex_date, "subject": subject, "series": "EQ"}


# Rows of NSE's corporate-action answer.
NSE = [
    _nse("TRENT", "12-Jun-2025", "Dividend - Rs 5 Per Share"),
    _nse("TRENT", "04-Jun-2026", "Bonus 1:2"),
    _nse("CONCOR", "06-Feb-2025", "Interim Dividend - Rs 4.25 Per Share"),
    _nse("CONCOR", "04-Jul-2025", "Bonus 1:4"),
    _nse("AARTIIND", "19-Oct-2022", "Demerger"),
    _nse("IRFC", "22-Aug-2024", "Dividend - Rs 0.70 Per Share"),
    _nse("CDSL", "23-Aug-2024", "Bonus 1:1"),
]


@contextlib.contextmanager
def market(until="9999", bars=YAHOO, nse_gap=None):
    """Yahoo and NSE replaced by the readings above; yields the NSE requests made."""
    asked = []

    def download(ticker, **kwargs):
        rows = [row for row in bars[ticker.removesuffix(".NS")] if row[0] <= until]
        return pd.DataFrame([row[1:] for row in rows], index=pd.to_datetime([row[0] for row in rows]),
                            columns=["Open", "High", "Low", "Close", "Adj Close", "Volume"])

    def nse_json(url, referer):
        asked.append(url)
        return ([], nse_gap) if nse_gap else (list(NSE), None)

    with tempfile.TemporaryDirectory() as root, \
         mock.patch.dict(os.environ, {"EVERYTHING_FINANCE_ARTIFACTS": root}), \
         mock.patch.dict(sys.modules, {"yfinance": types.SimpleNamespace(download=lambda t, *a, **k: download(t))}), \
         mock.patch.object(filings, "_nse_json", nse_json):
        yield asked


def _days(env):
    return [row["date"] for row in env["data"]["breaks"]]


def test_what_is_marked():
    with market():
        history = {symbol: prices.history(symbol) for symbol in YAHOO}
        cached = prices.history("TRENT")
    check("a bonus applied from 1 January is marked there", _days(history["TRENT"]) == ["2026-01-01"],
          history["TRENT"]["data"]["breaks"])
    check("one that moves the price 20% is marked too", _days(history["CONCOR"]) == ["2025-01-01"],
          history["CONCOR"]["data"]["breaks"])
    check("a 13% demerger is marked on its ex-date", _days(history["AARTIIND"]) == ["2022-10-19"],
          history["AARTIIND"]["data"]["breaks"])
    check("a real 22% gap is not a break", _days(history["IRFC"]) == [], history["IRFC"]["data"]["breaks"])
    check("a halving is a break with no action behind it",
          _days(history["CDSL"]) == ["2017-07-03"] and history["CDSL"]["data"]["breaks"][0]["action"] is None,
          history["CDSL"]["data"]["breaks"])
    check("the gap names the action and its ex-date",
          history["CONCOR"]["gaps"] == ["price break on 2025-01-01 (opened 20.1% below the previous close; "
                                        "NSE: Bonus 1:4, ex 2025-07-04): prices before it are not comparable "
                                        "with later ones"], history["CONCOR"]["gaps"])
    check("an unexplained break says so",
          any("no NSE corporate action explains it" in gap for gap in history["CDSL"]["gaps"]),
          history["CDSL"]["gaps"])
    check("a cached series is marked again, once",
          _days(cached) == ["2026-01-01"] and len(cached["gaps"]) == 1, cached["gaps"])


def test_calendar_is_one_request_and_its_failure_is_labelled():
    with market() as asked:
        prices.history("TRENT"), prices.history("CONCOR"), prices.history("AARTIIND")
        check("one market-wide request serves every stock",
              len(asked) == 1 and "symbol=" not in asked[0] and "from_date=01-01-1996" in asked[0], asked)
        filings._actions_memo = None
        prices.history("IRFC")
        check("a later process reads the day's answer from disk", len(asked) == 1, asked)
    with market(nse_gap="www.nseindia.com: HTTP 403") as asked:
        concor, cdsl = prices.history("CONCOR"), prices.history("CDSL")
        check("an unreachable NSE is not asked again for each stock", len(asked) == 1, asked)
    check("the unchecked events are named", any("HTTP 403" in gap and "not checked" in gap
                                                 for gap in concor["gaps"]), concor["gaps"])
    check("a large break is still marked, without claiming no action explains it",
          _days(cdsl) == ["2017-07-03"] and not any("explains" in gap for gap in cdsl["gaps"]), cdsl["gaps"])


def test_what_a_subject_does_to_the_price():
    # NSE subject lines as served, misspellings included.
    for subject, factors in (
            ("Bonus 1:2", [2 / 3]),
            ("Face Value Split From Rs 10/- To Re 1/- Per Share", [0.1]),
            ("Bonus 1:1 And Face Value Split From Rs.2/- To Re.1/-", [0.25]),
            ("Fv Spl-Rs2 To Re1/Bon-1:1", [0.25]),
            ("Sch Of Arngmnt/Div-100%  Purpose Revised", [None]),
            (" Scheme Of Arangement- Bonus - 1 Debenture For 1 Equity Share Held", [None]),
            ("Bonus Ncrps 1:116", [None]),
            ("Dividend - Rs 5 Per Share", [])):
        got = filings._action_factors(subject)
        check(f"{subject!r}", len(got) == len(factors) and all(
            a is None if b is None else approx(a, b, 1e-9) for a, b in zip(got, factors)), got)


def test_backtest_holds_nothing_across_a_break():
    spec = {"name": "hold", "entry": {"signal": ["Close > 0"]},
            "exit": {"stop": "recent_swing_low", "target": "min_rrr", "min_rrr": 3, "time_stop_sessions": 100},
            "sizing": {"risk_per_trade_pct": 1.0}}
    with market():
        frame, _ = prices.history_df("TRENT")
    tested = backtest.run_symbol(frame, spec, "TRENT", 500000, 1.0)
    check("no trade is entered before the break and exited after it",
          not any(t["entry_date"] < "2026-01-01" <= t["exit_date"] for t in tested["trades"]), tested["trades"])
    check("the position open into it is reported", tested["cut"] == ["2026-01-01"], tested["cut"])
    equity = tested["equity"]
    check("every session is still in the account curve", len(equity) == 38, len(equity))
    check("the break moves no money", approx(equity["2026-01-01"], equity["2025-12-31"], 0.01),
          (equity["2025-12-31"], equity["2026-01-01"]))
    # (4279.0 / 4090.5) * (2523.67 / 2864.93) - 1: the two sides of the break chained.
    check("buy and hold counts no loss at the break",
          backtest.buy_and_hold(frame)["total_return_pct"] == -7.9, backtest.buy_and_hold(frame))


def test_backtest_run_names_the_position_it_cut():
    spec_text = ("name: hold\nentry: {signal: ['Close > 0']}\n"
                 "exit: {stop: recent_swing_low, target: min_rrr, min_rrr: 3, time_stop_sessions: 100}\n"
                 "sizing: {risk_per_trade_pct: 1.0}\n")
    with market(), tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "hold.yml")
        with open(path, "w", encoding="utf-8") as stream:
            stream.write(spec_text)
        env = backtest.run(path, ["TRENT"], out=os.path.join(folder, "report"))
    check("the break and the cut position are both gaps",
          any(gap.startswith("TRENT: price break on 2026-01-01") for gap in env["gaps"])
          and any(gap.startswith("TRENT: a position open into the 2026-01-01") for gap in env["gaps"]),
          env["gaps"])


def test_rotation_benchmark_counts_no_move_into_a_break():
    spec_text = ("name: rot\ninputs:\n  series: {bm: TRENT}\n"
                 "  ranks: {mom: {score: [{column: roc6, weight: 1}]}}\n"
                 "rotation: {rank: mom, every: 100, top_k: 1, benchmark: bm}\n")
    with market(), tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "rot.yml")
        with open(path, "w", encoding="utf-8") as stream:
            stream.write(spec_text)
        env = backtest.run(path, ["TRENT"], out=os.path.join(folder, "report"))
    bench = env["data"]["summary"].get("benchmark")
    # From the first ranked session, 16 Dec: (4272.686523 / 4102.637695) * (2519.943115 / 2860.706055) - 1.
    check("the benchmark does not fall with the restated price",
          bench is not None and bench["total_return_pct"] == -8.3, (bench, env["gaps"]))


def test_rotation_neither_holds_nor_buys_across_a_break():
    def book(since):
        spec = {"name": "rot", "inputs": {"ranks": {"mom": {"score": [{"column": "roc6", "weight": 1}]}}},
                "rotation": {"rank": "mom", "every": 100, "top_k": 1}}
        with market():
            frame, _ = prices.history_df("TRENT")
        frames = {"TRENT": frame[frame.index >= since]}
        extras, _ = spec_inputs.build(frames, spec, strategy.expressions(spec), 1)
        return rotation.simulate(frames, spec, extras, 500000, 0.00125)

    held, gaps = book("2025-12-08")
    check("a holding is sold at the close before the break",
          [t["exit_date"] for t in held["trades"]] == ["2025-12-31"] and held["open_positions"] == 0,
          held["trades"])
    curve = held["equity"]
    check("the book does not fall with the restated price", curve["2026-01-01"] / curve["2025-12-31"] > 0.998,
          (curve["2025-12-31"], curve["2026-01-01"]))
    check("the sale is named", any("2026-01-01 price break; sold" in gap for gap in gaps), gaps)
    # Ranked for the first time on 31 Dec, so the fill falls on the break.
    unbought, gaps = book("2025-12-22")
    check("nothing is bought on the break session",
          unbought["open_positions"] == 0 and not unbought["trades"], unbought)
    check("the skipped buy is named", any("not bought" in gap for gap in gaps), gaps)


def test_indicators_restart_after_a_break():
    with market():
        env = technicals.report("TRENT", features=["sma10"])
        frame, _ = prices.history_df("TRENT", fresh=True)
    rows = {row["date"]: row for row in env["data"]["rows"]}
    check("a 10-session average needs 10 sessions after the break",
          rows["2026-01-13"]["sma10"] is None and rows["2026-01-14"]["sma10"] is not None,
          (rows["2026-01-13"]["sma10"], rows["2026-01-14"]["sma10"]))
    check("the bands restart too", rows["2026-01-20"]["bb_mid"] is None and rows["2026-01-30"]["bb_mid"] is not None,
          (rows["2026-01-20"]["bb_mid"], rows["2026-01-30"]["bb_mid"]))
    check("a swing low needs 10 sessions after the break",
          math.isnan(strategy.resolve_stop(frame[:"2026-01-06"], "recent_swing_low")),
          strategy.resolve_stop(frame[:"2026-01-06"], "recent_swing_low"))


def test_an_event_never_borrows_an_older_events_values():
    with market(bars={"TRENT": TRENT_NOVEMBER + YAHOO["TRENT"]}):
        frame, _ = prices.history_df("TRENT")
    # Filed after the close, so the reaction sessions are 22 Dec, 1 Jan (the break) and 6 Jan.
    stamps = ["2025-12-19T16:00:00", "2025-12-31T16:00:00", "2026-01-05T16:00:00"]
    events = spec_inputs.event_columns(frame, stamps, "res")
    older = events.loc["2025-12-22"]
    check("the older event has both values", not older.isna().any(), older)
    on_break = events.loc["2026-01-01":"2026-01-05", "res_ret"]
    check("a reaction on the break session has no return", on_break.isna().all(), on_break)
    after = events.loc["2026-01-06"]
    # 2698.4 / 2953.2 - 1; three sessions after the break, short of a 20-session average.
    check("one soon after the break has its own return and no volume ratio",
          approx(after["res_ret"], -8.628, 0.001) and pd.isna(after["res_volx"]), after)


def test_close_series_and_trade_check_start_at_the_break():
    with market(until="2026-01-08"), tempfile.TemporaryDirectory() as folder:
        closes = prices.close_history("TRENT")
        trade = os.path.join(folder, "trade.yml")
        with open(trade, "w", encoding="utf-8") as stream:
            stream.write("symbol: TRENT\ndirection: long\nthesis_invalidation: ['close below 10 dma']\n")
        verdict = trade_check.check(trade)["data"]
    check("closes start at the break", closes["dates"][0] == "2026-01-01", closes["dates"][:3])
    check("an average over pre-break prices does not fire an exit",
          verdict["verdict"] == "HOLD" and any("not enough bars" in item for item in verdict["manual_review"]),
          verdict)


def test_basket_ignores_a_members_break():
    bars = {**NEW_YEAR, "TRENT": YAHOO["TRENT"]}
    with market(until="2026-01-02", bars=bars):
        def since(symbol, period):
            frame, gaps = prices.history_df(symbol, period)
            return frame[frame.index >= "2025-12-29"], gaps
        index, _ = basket.build(["TRENT", "IRFC", "CDSL", "SIEMENS"], loader=since)
    change = index["Close"]["2026-01-01"] / index["Close"]["2025-12-31"]
    # Mean of the other three members' changes: 125.79/124.62, 1446.2/1443.6, 3091.3/3063.3.
    check("the index moves with the other members only", approx(change, 1.006777, 1e-5), change)


if __name__ == "__main__":
    run(globals())
