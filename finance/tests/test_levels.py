#!/usr/bin/env python3
"""Offline tests for stored levels read across bonuses and splits.

Intent, as requested: a stored stop, target or price alert is in the prices of the day it was
set, so after a bonus or split it must be restated or held, never reported as hit or fired when
nothing happened.
"""
import contextlib
import os
import sys
import tempfile
import textwrap
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
from finance.compute import alerts, levels, trade_check
from finance.report import hook
from finance.sources import prices
from finance.tests import test_breaks
from finance.tests.harness import check, run

# Yahoo daily bars as downloaded on 2026-12-30, before dividend adjustment:
# (date, open, high, low, close, adjusted close, volume).
BARS = {
    # Bonus 1:1, ex 30 Nov 2026, restated through the whole history.
    "TECHM": [
        ('2026-11-23', 878.5, 904.35, 878.5, 888.75, 888.75, 6361324),
        ('2026-11-25', 900.15, 908.7, 892.05, 900.6, 900.599976, 3042740),
        ('2026-11-26', 905.1, 928.95, 902.5, 927.35, 927.349976, 4286808),
        ('2026-11-27', 931.65, 934.7, 906.95, 906.95, 906.950012, 3977144),
        ('2026-11-30', 911.0, 950.5, 897.9, 950.5, 950.5, 5053512),
        ('2026-12-01', 950.5, 952.45, 910.0, 924.45, 924.450012, 6048428),
        ('2026-12-02', 912.0, 918.0, 900.0, 906.5, 906.5, 3638261),
        ('2026-12-03', 911.0, 914.3, 886.5, 896.0, 896.0, 3686659),
        ('2026-12-04', 907.25, 925.0, 904.0, 913.9, 913.900024, 5691016),
        ('2026-12-07', 919.0, 964.0, 917.0, 963.05, 963.049988, 11016014),
    ],
    # Bonus 2:1, ex 24 Dec 2026, applied from 15 Dec: nine days early.
    "SBCL": test_breaks.YAHOO["SBCL"],
    # Bonus 1:2, ex 4 Jun 2026, applied from 1 Jan 2026.
    "TRENT": test_breaks.YAHOO["TRENT"] + [
        ('2026-06-02', 2703.6, 2830.2, 2703.6, 2806.93, 2802.791748, 1130323),
        ('2026-06-03', 2813.33, 2856.53, 2776.67, 2838.4, 2834.211914, 817263),
        ('2026-06-04', 2830.0, 2849.0, 2751.0, 2837.6, 2833.413086, 1567328),
        ('2026-06-05', 2830.0, 2837.5, 2753.0, 2774.2, 2770.106689, 1346639),
    ],
    # Bonus 1:1 and a split from Rs 2 to Re 1, applied from 1 Jan 2024 as one jump.
    "CGCL": test_breaks.YAHOO["CGCL"] + [
        ('2024-06-14', 214.55, 226.9, 213.01, 224.2, 223.63916, 679031),
        ('2024-06-18', 229.0, 234.0, 220.35, 222.58, 222.023224, 764646),
    ],
    # TMPV's quiet sessions with a 1:10 bonus laid over them, applied from 8 Sep 2025.
    "TMPV": test_breaks._early(test_breaks.TMPV_EARLIER, "2025-09-08", 10 / 11),
}
# Rows of NSE's corporate-action answer.
ACTIONS = [
    test_breaks._nse("TECHM", "30-Nov-2026", "Bonus 1:1"),
    test_breaks._nse("SBCL", "24-Dec-2026", "Bonus 2:1"),
    test_breaks._nse("TRENT", "04-Jun-2026", "Bonus 1:2"),
    # CGCL's bonus and split both went ex on 5 Mar 2024; the split is moved to 14 Jun here, as a company
    # filing them on separate dates would list them.
    test_breaks._nse("CGCL", "05-Mar-2024", "Bonus 1:1"),
    test_breaks._nse("CGCL", "14-Jun-2024", "Face Value Split (Sub-Division) - From Rs 2/- Per Share To Re 1/- Per Share"),
    test_breaks._nse("TMPV", "16-Sep-2025", "Bonus 1:10"),
]
# The day the bars were read; levels are compared as of this day.
TODAY = "2026-12-30"


@contextlib.contextmanager
def market(until=TODAY, nse_gap=None, today=TODAY, actions=ACTIONS, bars=BARS):
    """Yahoo and NSE as read above, on the day `today`."""
    with test_breaks.market(until=until, bars=bars, nse_gap=nse_gap, nse=actions), \
         mock.patch.object(levels, "india_today", return_value=today), \
         mock.patch.object(alerts, "_india_today", return_value=today):
        yield


def _trade(symbol, created, entry_date, fill, stop, target, qty=10, extra="", thesis=None):
    with tempfile.NamedTemporaryFile("w", suffix=".yml", delete=False) as stream:
        stream.write(textwrap.dedent(f"""\
            symbol: {symbol}
            direction: long
            status: open
            created: {created}
            entry_date: {entry_date}
            fill_avg: {fill}
            plan: {{entry: {fill}, stop: {stop}, target: {target}{extra}}}
            sizing: {{qty: {qty}}}
            """))
        if thesis:
            stream.write(f"thesis_invalidation: ['{thesis}']\n")
    return stream.name


def _stored(symbol, level, written, op="<=", legacy=True):
    """An open alert on disk as one written on `written` looks; `legacy` has no level date."""
    alert = alerts.create(created_by="trade-tracker", subject={"type": "stock", "id": symbol},
                          kind="price_cross", trigger={"metric": "close", "op": op, "level": level},
                          action={"text": "stop"}, severity="act")
    alert.update(created_at=written, updated_at=written, log=[{"date": written, "note": "created by trade-tracker"}])
    if legacy:
        del alert["level_date"]
    else:
        alert["level_date"] = written
    return alerts._save(alert)


def test_a_stop_from_before_a_bonus_is_restated_not_hit():
    # Bought 10 at 1800 before the 1:1 bonus: now 20 shares, the stop 1700 is 850.
    trade = _trade("TECHM", "2026-11-23", "2026-11-25", fill=1800, stop=1700, target=2200)
    with market():
        env = trade_check.check(trade)
    data, metrics = env["data"], env["data"]["metrics"]
    check("the bonus alone is not a stop-hit", data["verdict"] == "HOLD", data["reasons"])
    check("levels and fill are in today's share terms",
          (metrics["stop"], metrics["target"], metrics["entry"]) == (850.0, 1100.0, 900.0), metrics)
    check("the quantity doubles", metrics["qty"] == 20, metrics)
    check("each restatement names the action",
          [(r["field"], r["written"], r["now"]) for r in data["restated"]]
          == [("stop", 1700.0, 850.0), ("target", 2200.0, 1100.0), ("fill_avg", 1800.0, 900.0), ("qty", 10.0, 20)]
          and data["restated"][0]["actions"] == [{"ex_date": "2026-11-30", "subject": "Bonus 1:1", "factor": 0.5}],
          data["restated"])
    # (963.05 - 900) * 20 and (963.05 - 900) / (900 - 850)
    check("P&L and R are computed in the same terms",
          (metrics["unrealized_pnl"], metrics["unrealized_R"]) == (1261.0, 1.26), metrics)


def test_a_restated_level_the_price_did_cross_still_exits():
    # 1800 before the bonus is 900 after it; the 3 Dec low was 886.5.
    trade = _trade("TECHM", "2026-11-23", "2026-11-25", fill=1850, stop=1780, target=2600)
    with market():
        data = trade_check.check(trade)["data"]
    check("a real fall through the restated stop exits", data["verdict"] == "EXIT_STOP", data)
    check("the reason gives the level as written and as read", data["reasons"][0] ==
          "STOP breached on 2026-12-03: low 886.50 vs stop 890.00 (written 1780.00, restated for Bonus 1:1, ex "
          "2026-11-30)", data["reasons"])


def test_a_level_written_after_the_bonus_is_left_alone():
    rewritten = _trade("TECHM", "2026-11-23", "2026-11-25", fill=1800, stop=850, target=1100,
                       extra=", set_on: 2026-12-01")
    fresh = _trade("TECHM", "2026-12-01", "2026-12-02", fill=910, stop=850, target=1100)
    with market():
        first, second = trade_check.check(rewritten)["data"], trade_check.check(fresh)["data"]
    check("levels rewritten since, dated by set_on, are not restated again",
          (first["metrics"]["stop"], first["metrics"]["target"], first["metrics"]["entry"]) == (850.0, 1100.0, 900.0), first)
    check("a trade taken after the ex-date is not restated",
          second["restated"] == [] and second["metrics"]["entry"] == 910 and second["verdict"] == "HOLD", second)


def test_a_passed_fill_is_of_its_day_and_a_passed_quantity_is_held_now():
    # The trade tracker passes the order-history execution price and the live quantity.
    trade = _trade("TECHM", "2026-11-23", "2026-11-25", fill=1800, stop=1700, target=2200)
    with market():
        metrics = trade_check.check(trade, entry=1810, qty=25)["data"]["metrics"]
    check("a passed fill is restated from the entry date like the recorded one", metrics["entry"] == 905.0,
          metrics)
    check("a passed quantity is taken as the count held", metrics["qty"] == 25, metrics)
    # (963.05 - 905) against a risk of 905 - 850, on 25 shares.
    check("R and P&L are on one share basis",
          (metrics["unrealized_R"], metrics["unrealized_pnl"]) == (1.06, 1451.25), metrics)


def test_late_and_early_restatements_compare_each_bar_in_its_own_terms():
    # Written 9 Dec 2025 in the old terms: December's bars are still old, so 4400 was not reached
    # there, and January's restated ones meet it as 2933.33, first on the 2nd.
    trent = _trade("TRENT", "2025-12-09", "2025-12-09", fill=4085, stop=3500, target=4400)
    # Written 10 Dec 2026, before Yahoo's early step: 1150 is 383.33 from 15 Dec on.
    sbcl = _trade("SBCL", "2026-12-09", "2026-12-10", fill=1260, stop=1050, target=1500)
    with market():
        first, second = trade_check.check(trent)["data"], trade_check.check(sbcl)["data"]
    check("a bonus applied from 1 January leaves December's bars in the old terms",
          first["verdict"] == "EXIT_TARGET" and first["reasons"][0].startswith(
              "TARGET reached on 2026-01-02: high 2958.60 vs target 2933.33"), first["reasons"])
    # 1050 is 350 in new terms; the low of 22 Dec was 351.9, so it held.
    check("a bonus applied early is not a stop-hit", second["verdict"] == "HOLD" and second["metrics"]["stop"] == 350.0
          and second["metrics"]["entry"] == 420.0, second)


def test_levels_rewritten_after_the_bonus_meet_older_bars_in_their_terms():
    # Yahoo restated TRENT from 1 January only: the bars of 2025 stay near 4000 while a stop and
    # target rewritten after the bonus are in new terms, 2400 (3600 before) and 3000 (4500).
    for set_on in ("2026-06-05", TODAY):
        trade = _trade("TRENT", "2025-12-09", "2025-12-09", fill=4085, stop=2400, target=3000,
                       extra=f", set_on: {set_on}")
        with market():
            data = trade_check.check(trade)["data"]
        check(f"an old bar above the new target is not a hit (set {set_on})", data["verdict"] == "HOLD",
              data["reasons"])
        check(f"only the fill and quantity are restated (set {set_on})",
              [(r["field"], r["now"]) for r in data["restated"]] == [("fill_avg", 2723.33), ("qty", 15)],
              data["restated"])


def test_one_january_jump_for_two_ex_dates_is_a_step_for_both():
    before = _trade("CGCL", "2023-12-27", "2023-12-28", fill=772, stop=700, target=1300)
    # Rewritten between the two ex-dates: the bonus is in these levels, the split is not.
    between = _trade("CGCL", "2023-12-27", "2023-12-28", fill=772, stop=350, target=650,
                     extra=", set_on: 2024-04-01")
    with market():
        readings = [("before both", trade_check.check(before)["data"]),
                    ("between them", trade_check.check(between)["data"])]
    for name, data in readings:
        metrics = data["metrics"]
        check(f"neither the bonus nor the split is a hit (written {name})", data["verdict"] == "HOLD"
              and (metrics["stop"], metrics["target"], metrics["entry"], metrics["qty"]) == (175.0, 325.0, 193.0, 40),
              (data["verdict"], data["reasons"], metrics))


def test_levels_written_between_an_early_step_and_the_ex_date_are_held():
    trade = _trade("SBCL", "2026-12-18", "2026-12-18", fill=1200, stop=1100, target=1500)
    with market():
        env = trade_check.check(trade)
        ahead = levels.read("SBCL", "2026-12-10", "2026-12-18", [r[0] for r in BARS["SBCL"] if r[0] <= "2026-12-18"],
                            prices.history("SBCL")["data"]["breaks"])
    data = env["data"]
    check("they are reviewed, not exited", data["verdict"] == "REVIEW"
          and "so its share terms are unknown" in data["reasons"][0], data)
    check("nothing is shown in a guessed share count",
          (data["metrics"]["stop"], data["metrics"]["target"]) == (None, None), data["metrics"])
    check("before the ex-date, a series already showing the bonus holds the level",
          ahead.held == "Yahoo's prices show Bonus 2:1 (ex 2026-12-24) from 2026-12-15, before the ex-date", ahead)
    # The same early step with the ex-date moved into January, arrived before the series reaches that year.
    with market(actions=[test_breaks._nse("SBCL", "05-Jan-2027", "Bonus 2:1")]):
        later = levels.read("SBCL", "2026-12-18", "2027-01-06", [r[0] for r in BARS["SBCL"]],
                            prices.history("SBCL")["data"]["breaks"])
    check("nor is it guessed once an ex-date arrives in a year the series has not reached",
          later.held == "the level was written after Yahoo's prices moved for Bonus 2:1 (ex 2027-01-05) on "
                        "2026-12-15 and before the ex-date, so its share terms are unknown", later)


def _tmpv(stop=600, target=900, extra="", thesis=None):
    """A TMPV trade taken 29 Aug 2025. Its bars from 8 Sep open 9% lower, about the ratio of the
    1:10 bonus going ex on 16 Sep, so the bars before are in either share terms."""
    return _trade("TMPV", "2025-08-29", "2025-08-29", fill=735, stop=stop, target=target, extra=extra,
                  thesis=thesis)


def test_a_jump_a_move_could_explain_doubts_only_the_bars_before_it():
    rewritten = ", set_on: 2025-09-17"
    with market():
        quiet, certain, stop, target, later_stop, later = (
            trade_check.check(trade)["data"] for trade in (
                _tmpv(stop=720), _tmpv(stop=780), _tmpv(stop=750), _tmpv(target=800),
                _tmpv(stop=690, extra=rewritten), _tmpv(target=800, extra=rewritten)))
    metrics = quiet["metrics"]
    check("a level no reading crosses is read in today's share terms", quiet["verdict"] == "HOLD"
          and (metrics["stop"], metrics["target"], metrics["entry"], metrics["qty"]) == (654.55, 818.18, 668.18, 11),
          quiet)
    check("a stop crossed after the jump still exits", certain["verdict"] == "EXIT_STOP"
          and certain["reasons"][0].startswith("STOP breached on 2025-09-08: low 694.05 vs stop 709.09"),
          certain["reasons"])
    for name, data, said in (
            ("a stop", stop, "STOP not confirmed on 2025-09-01: low 737.61 crosses only one of 750.00 and 681.82"),
            ("a target", target,
             "TARGET not confirmed on 2025-09-01: high 760.65 crosses only one of 800.00 and 727.27"),
            ("a stop written after the ex-date", later_stop,
             "STOP not confirmed on 2025-09-01: low 737.61 crosses only one of 759.00 and 690.00")):
        check(f"{name} crossed in one reading only is reviewed", data["verdict"] == "REVIEW"
              and data["reasons"][0].startswith(said), (data["verdict"], data["reasons"]))
    check("a level written after the ex-date is compared", later["verdict"] == "HOLD"
          and (later["metrics"]["stop"], later["metrics"]["target"]) == (600.0, 800.0), later)


def test_alerts_and_conditions_are_evaluated_beside_such_a_jump():
    with market():
        data = trade_check.check(_tmpv(thesis="close below 785"))["data"]
        doubtful = _stored("TMPV", 750, "2025-08-29", legacy=False)
        crossed = _stored("TMPV", 785, "2025-08-29", legacy=False)
        fired, gaps = alerts.evaluate([doubtful, crossed])
        still = [a["id"] for a in alerts.load_open() if a["status"] == "open"]
    # The last close is 711.2 and 785 is 713.64 now.
    check("a price condition is evaluated", data["verdict"] == "EXIT_THESIS", data)
    check("an alert fires on the first close both readings agree on",
          [(a["id"], a["fired_on"], a["fired_level"]) for a in fired] == [(crossed["id"], "2025-09-10", 713.64)],
          fired)
    check("one crossed in one reading only stays open and says why", doubtful["id"] in still and len(gaps) == 1
          and "not fired: the close 735.9 on 2025-08-29 crosses only one of 750 and 681.82" in gaps[0], gaps)


def test_a_small_early_jump_still_holds_a_level_whose_own_terms_are_unknown():
    with market():
        between = trade_check.check(_tmpv(extra=", set_on: 2025-09-09"))["data"]
    with market(until="2025-09-12", today="2025-09-12"):
        ahead = trade_check.check(_tmpv())["data"]
    with market(until="2025-09-15", today="2025-09-16"):
        due = trade_check.check(_tmpv())["data"]
    for name, data, said in (
            ("written between the jump and the ex-date", between, "so its share terms are unknown"),
            ("read before the ex-date", ahead, "from 2025-09-08, before the ex-date"),
            ("read on the ex-date with no session from it", due, "has no session from the ex-date yet")):
        check(f"a level {name} is held", data["verdict"] == "REVIEW" and said in data["reasons"][0]
              and data["metrics"]["stop"] is None, (data["verdict"], data["reasons"]))


def test_two_such_jumps_doubt_the_bars_before_the_later_one():
    twice = test_breaks._early(test_breaks._early(test_breaks.TMPV_EARLIER, "2025-09-12", 10 / 11),
                               "2025-09-04", 10 / 11)
    with market(bars={**BARS, "TMPV": twice}):
        data = trade_check.check(_tmpv(stop=780))["data"]
    check("a stop crossed after both still exits", data["verdict"] == "EXIT_STOP"
          and data["reasons"][0].startswith("STOP breached on 2025-09-12: low 707.35 vs stop 709.09")
          and data["metrics"]["qty"] == 11, data)


def test_a_price_file_reads_an_early_bonus_like_the_source():
    trade = _trade("SBCL", "2026-12-09", "2026-12-10", fill=1260, stop=1050, target=1500)
    with tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False) as stream:
        stream.write("date,open,high,low,close\n")
        stream.writelines(f"{d},{o},{h},{low},{c}\n" for d, o, h, low, c, _, _ in BARS["SBCL"])
    with market():
        data = trade_check.check(trade, ohlcv=stream.name)["data"]
    check("the file's step is the bonus, not a stop-hit", data["verdict"] == "HOLD"
          and (data["metrics"]["stop"], data["metrics"]["entry"]) == (350.0, 420.0), data)


def test_without_nses_list_a_crossing_is_shown_and_not_confirmed():
    trade = _trade("TECHM", "2026-11-23", "2026-11-25", fill=1800, stop=1700, target=2200)
    with market(nse_gap="www.nseindia.com: HTTP 403"):
        env = trade_check.check(trade)
        alert = _stored("TECHM", 1700, "2026-11-25")
        fired, gaps = alerts.evaluate([alert])
        status = alerts.load_open()[0]["status"]
    check("the trade is reviewed, not exited", env["data"]["verdict"] == "REVIEW"
          and env["data"]["reasons"][0].startswith("STOP breached on 2026-11-26")
          and "HTTP 403" in env["data"]["reasons"][0], env["data"])
    check("and the alert is held open with the crossing named",
          fired == [] and any("is crossed by 900.6 on 2026-11-25" in g and "HTTP 403" in g for g in gaps)
          and status == "open", gaps)


@contextlib.contextmanager
def inbox():
    with tempfile.TemporaryDirectory() as root:
        with market(), mock.patch.dict(os.environ, {"EVERYTHING_FINANCE_ARTIFACTS": os.path.join(root, "artifacts")}):
            yield root


def test_an_alert_from_before_a_bonus_does_not_fire_on_the_ratio():
    with inbox():
        held = _stored("TECHM", 1700, "2026-11-25")
        split = _stored("TECHM", 1800, "2026-11-25")
        env = alerts.manage("evaluate")
        listed = alerts.manage("list")["data"]["alerts"]
    fired = env["data"]["fired"]
    check("only the level the price really crossed fires", [a["id"] for a in fired] == [split["id"]], env)
    check("it fires at the restated level, on the first close under it",
          (fired[0]["fired_on"], fired[0]["fired_close"], fired[0]["fired_level"]) == ("2026-12-03", 896.0, 900.0)
          and fired[0]["trigger"]["level"] == 1800
          and fired[0]["log"][-1]["note"] == "fired: close 896 on 2026-12-03 (<= 900; written 1800, restated for "
                                              "Bonus 1:1, ex 2026-11-30)", fired[0])
    check("evaluate reports what each level is now",
          {(r["id"], r["restated_level"]) for r in env["data"]["restated"]} == {(held["id"], 850.0), (split["id"], 900.0)},
          env["data"]["restated"])
    check("the other stays open, and the list shows its level as read now",
          [(a["status"], a["restated"]["level"]) for a in listed if a["id"] == held["id"]] == [("open", 850.0)], listed)


def test_an_alert_keeps_the_date_its_level_was_written():
    with inbox():
        args = dict(created_by="trade-tracker", subject={"type": "stock", "id": "TECHM"}, kind="price_cross",
                    action={"text": "stop"}, dedup_key="stop-TECHM")
        with mock.patch.object(alerts, "_today", return_value="2026-11-25"):
            alerts.create(trigger={"metric": "close", "op": "<=", "level": 1700}, **args)
        with mock.patch.object(alerts, "_today", return_value="2026-12-01"):
            same = alerts.create(trigger={"metric": "close", "op": "<=", "level": 1700}, **args)
        fired, _ = alerts.evaluate([same])
        with mock.patch.object(alerts, "_today", return_value="2026-12-02"):
            new = alerts.create(trigger={"metric": "close", "op": "<=", "level": 850}, **args)
        restated = []
        alerts.evaluate([new], restated)
    check("re-raising the same level after the bonus does not make it a new-terms one",
          same["level_date"] == "2026-11-25" and fired == [], (same, fired))
    check("a changed level is dated when it changed, and is not restated",
          new["level_date"] == "2026-12-02" and restated == [], (new, restated))


def test_an_undated_alert_refreshed_across_a_bonus_is_held():
    with inbox():
        alert = _stored("TECHM", 1700, "2026-11-25")
        alert["updated_at"] = "2026-12-01"
        alert["log"].append({"date": "2026-12-01", "note": "refreshed"})
        alerts._save(alert)
        fired, gaps = alerts.evaluate([alert])
    check("neither reading is guessed", fired == [] and gaps == [
        f"alert {alert['id']}: TECHM close <= 1700 not evaluated: its level may have been written before or after "
        "Bonus 1:1, ex 2026-11-30; dismiss it and add it again"], gaps)


def test_session_start_says_what_the_level_became():
    with inbox() as root:
        _stored("TECHM", 1800, "2026-11-25", legacy=False)
        with mock.patch.dict(os.environ, {"EVERYTHING_FINANCE_ARTIFACTS": "artifacts"}):
            lines = hook._alert_lines(root)
    check("the fired line carries both levels",
          "- [act] TECHM close 896 on 2026-12-03: stop (level 1800 is 900 after Bonus 1:1, ex 2026-11-30)" in lines,
          lines)


if __name__ == "__main__":
    run(globals())
