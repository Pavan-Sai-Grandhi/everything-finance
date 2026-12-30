"""Price breaks: sessions whose price is not comparable with the close before it.

Yahoo does not adjust for demergers, and applies some bonuses and splits late, from 1 January
of the ex-date's year. Either leaves a jump that no one traded. Nothing here restates a price:
a break is named, and no indicator, trade or return is carried across it.

The one definition. `prices.py` marks the sessions; indicators and signals, both backtests,
basket indices, close series and the trade check's averages cut at them. Stored stop, target
and alert levels are compared as they were set. Dependency-free, like `caps.py`.
"""
import math
from datetime import date, timedelta

COLUMN = "Break"

# Opening gap against the previous close. The opening print, not the close: NSE's daily price
# bands let a real session close 20% away, and a corporate action moves the open.
MAX_GAP = 0.25          # a break even with no corporate action to explain it
DEMERGER_GAP = 0.05     # on a demerger or scheme ex-date
ACTION_GAP = 0.04       # a bonus or split the price still shows
ACTION_TOLERANCE = 0.04  # how closely that gap must match the action's factor


def _first_session(dates, day):
    """Index of the first session on or after `day`, within a week of it."""
    limit = (date.fromisoformat(day) + timedelta(days=7)).isoformat()
    return next((i for i, d in enumerate(dates) if day <= d <= limit), None)


def find(candles, load_actions):
    """-> (breaks, calendar_gap) for one stock's date-sorted candles.

    `load_actions()` -> ([{ex_date, factor, subject}], gap) is called only when some opening
    gap is large enough for the calendar to matter. `factor` is the share of the old price a
    bonus or split leaves, None for a demerger or scheme. Each break is
    {date, gap_pct, action}; `action` is None when no corporate action explains it.
    """
    moves = [row["open"] / prev["close"] - 1 for prev, row in zip(candles, candles[1:])]
    moves = [0.0, *moves]
    if not any(abs(move) > ACTION_GAP for move in moves):
        return [], None
    actions, calendar_gap = load_actions()
    dates = [row["date"] for row in candles]
    by_day = {}
    for action in actions:
        by_day.setdefault(action["ex_date"], []).append(action)
    found = {}
    for ex_date, group in sorted(by_day.items()):
        subject = "; ".join(dict.fromkeys(a["subject"] for a in group))
        explained = set()
        on_day = _first_session(dates, ex_date)
        if on_day is not None and any(a["factor"] is None for a in group):
            if abs(moves[on_day]) > DEMERGER_GAP:
                explained.add(on_day)
        factors = [a["factor"] for a in group if a["factor"] is not None]
        if factors:
            # A bonus and a split sharing an ex-date move the price by their product.
            expected = {*factors, math.prod(factors)}
            new_year = next((i for i, d in enumerate(dates) if d[:4] == ex_date[:4]), None)
            for i in (on_day, new_year):
                if (i and abs(moves[i]) > ACTION_GAP
                        and any(abs((1 + moves[i]) / f - 1) < ACTION_TOLERANCE for f in expected)):
                    explained.add(i)
        for i in explained:
            found[i] = {"ex_date": ex_date, "subject": subject}
    for i, move in enumerate(moves):
        if abs(move) > MAX_GAP:
            found.setdefault(i, None)
    return [{"date": dates[i], "gap_pct": round(100 * moves[i], 1), "action": found[i]}
            for i in sorted(found) if i], calendar_gap


def describe(found, calendar_gap):
    """The labelled gap for one break."""
    side = "below" if found["gap_pct"] < 0 else "above"
    why = ""
    if found["action"]:
        why = f"; NSE: {found['action']['subject']}, ex {found['action']['ex_date']}"
    elif not calendar_gap:
        why = "; no NSE corporate action explains it"
    return (f"price break on {found['date']} (opened {abs(found['gap_pct']):.1f}% {side} the previous "
            f"close{why}): prices before it are not comparable with later ones")


def comparable_from(found):
    """The date from which prices are comparable with the newest; "" without a break."""
    return found[-1]["date"] if found else ""


def segments(frame):
    """`frame` cut before every session its `Break` column marks."""
    if COLUMN not in frame:
        return [frame]
    cuts = [i for i, marked in enumerate(frame[COLUMN].eq(True)) if marked and i]
    return [frame.iloc[a:b] for a, b in zip([0, *cuts], [*cuts, len(frame)])]


def per_segment(frame, compute):
    """`compute(part)` joined over the unbroken parts, so no window spans a break."""
    parts = segments(frame)
    if len(parts) == 1:
        return compute(frame)
    import pandas as pd  # noqa: PLC0415 — the module stays importable without pandas
    return pd.concat([compute(part) for part in parts])
