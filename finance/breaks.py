"""Price breaks: sessions whose price is not comparable with the close before it.

Yahoo does not adjust for demergers, and applies some bonuses and splits late, from 1 January
of the ex-date's year. Either leaves a jump that no one traded. Where an NSE bonus or split
ratio accounts for the jump, the earlier bars are restated by it and nothing is cut. A demerger
or scheme, an unexplained jump and a ratio too small to tell from a real move stay breaks: no
indicator, trade or return is carried across one.

The one definition. `prices.py` marks the sessions and restates its adjusted series; indicators
and signals, both backtests, basket indices, close series and the trade check's averages cut at
the breaks left. Stored stop, target and alert levels are not cut: `compute/levels.py` reads them
against the unadjusted series, which is not restated. Dependency-free, like `caps.py`.
"""
import math
from datetime import date, timedelta
from itertools import combinations

COLUMN = "Break"

# Opening gap against the previous close. The opening print, not the close: NSE's daily price
# bands let a real session close 20% away, and a corporate action moves the open.
MAX_GAP = 0.25          # a break even with no corporate action to explain it
DEMERGER_GAP = 0.05     # on a demerger or scheme ex-date
ACTION_GAP = 0.04       # a bonus or split the price still shows
ACTION_TOLERANCE = 0.04  # how closely that gap must match the action's factor
# A wrong restatement rewrites every earlier price, so the ratio must move the price further
# than a real opening gap plausibly does; a smaller one is only cut.
RESTATE_GAP = 0.15
# How far before a restated jump to look for bars Yahoo left unadjusted among adjusted ones.
LEFT_SESSIONS = 5


def _first_session(dates, day):
    """Index of the first session on or after `day`, within a week of it."""
    limit = (date.fromisoformat(day) + timedelta(days=7)).isoformat()
    return next((i for i, d in enumerate(dates) if day <= d <= limit), None)


def _match(move, actions):
    """-> (ratio, actions) for the bonuses and splits whose product is nearest `move`, or None
    when none of them accounts for it."""
    if abs(move) <= ACTION_GAP:
        return None
    best = None
    for size in range(1, len(actions) + 1):
        for chosen in combinations(actions, size):
            ratio = math.prod(a["factor"] for a in chosen)
            off = abs((1 + move) / ratio - 1)
            if off < ACTION_TOLERANCE and (best is None or off < best[0]):
                best = off, ratio, chosen
    return best and best[1:]


def late(move, actions, first):
    """`_match` for `first`, a year's first session, where Yahoo puts one jump for every bonus and
    split of that year it applies from there."""
    return _match(move, [a for a in actions
                         if a["factor"] is not None and a["ex_date"][:4] == first[:4] and a["ex_date"] > first])


def _named(actions):
    """One {ex_date, subject} for the actions behind a jump, dated by the last of them."""
    last = max(a["ex_date"] for a in actions)
    return {"ex_date": last, "subject": "; ".join(dict.fromkeys(
        a["subject"] if a["ex_date"] == last else f"{a['subject']} (ex {a['ex_date']})" for a in actions))}


def find(candles, load_actions):
    """-> (breaks, calendar_gap) for one stock's date-sorted candles.

    `load_actions()` -> ([{ex_date, factor, subject}], gap) is called only when some opening
    gap is large enough for the calendar to matter. `factor` is the share of the old price a
    bonus or split leaves, None for a demerger or scheme. Each break is
    {date, gap_pct, action, factor, since}; `action` is None when no corporate action explains
    it, `factor` is the ratio that restates the earlier bars, None where the session stays cut,
    and `since` is the unexplained jump that ratio reaches back to, None for the whole series.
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
    # A demerger or scheme sharing an ex-date keeps that date's bonus or split cut: the jump
    # is not the ratio alone.
    mixed = {day for day, group in by_day.items() if any(a["factor"] is None for a in group)}
    found, ratios, demerged, years = {}, {}, set(), {}
    for ex_date, group in sorted(by_day.items()):
        shares = [a for a in group if a["factor"] is not None]
        years.setdefault(ex_date[:4], []).extend(shares)
        on_day = _first_session(dates, ex_date)
        if not on_day:
            continue
        if ex_date in mixed and abs(moves[on_day]) > DEMERGER_GAP:
            demerged.add(on_day)
            found[on_day] = _named(group)
        matched = _match(moves[on_day], shares)
        if matched:
            found[on_day] = _named(group)
            if ex_date not in mixed:
                ratios[on_day] = matched[0], {ex_date}
    for year, listed in sorted(years.items()):
        first = next((i for i, d in enumerate(dates) if d[:4] == year), None)
        if not first:
            continue
        matched = late(moves[first], listed, dates[first])
        if matched:
            ratio, chosen = matched
            days = {a["ex_date"] for a in chosen}
            found[first] = _named(chosen)
            # One action leaves one jump, so a like gap on its ex-date is a market move.
            ratios = {i: step for i, step in ratios.items() if not step[1] & days}
            if not days & mixed:
                ratios[first] = ratio, days
    for i, move in enumerate(moves):
        if abs(move) > MAX_GAP:
            found.setdefault(i, None)
    restates = {i: ratio for i, (ratio, _) in ratios.items()
                if i not in demerged and abs(1 - ratio) >= RESTATE_GAP}
    # The gap into a left-over bar undoes the ratio, however small: what precedes it is already
    # adjusted and must not be restated again.
    for i, ratio in restates.items():
        for j in range(max(1, i - LEFT_SESSIONS), i):
            if abs((1 + moves[j]) * ratio - 1) < ACTION_TOLERANCE:
                found.setdefault(j, None)
    # A jump nothing explains leaves the share basis of the bars before it unknown.
    out, unexplained = [], None
    for i in sorted(found):
        if not i:
            continue
        if found[i] is None:
            unexplained = dates[i]
        out.append({"date": dates[i], "gap_pct": round(100 * moves[i], 1), "action": found[i],
                    "factor": restates.get(i), "since": unexplained if i in restates else None})
    return out, calendar_gap


def restate(candles, found):
    """`candles` with the bars before each restatable session put on that session's share basis:
    prices times its ratio, volume divided by it."""
    steps = [(row["since"] or "", row["date"], row["factor"]) for row in found if row["factor"]]
    out = []
    for row in candles:
        ratio = math.prod(factor for since, day, factor in steps if since <= row["date"] < day)
        if ratio != 1:
            row = {**row, **{key: row[key] * ratio for key in ("open", "high", "low", "close")},
                   "volume": float(round(row["volume"] / ratio))}
        out.append(row)
    return out


def describe(found, calendar_gap):
    """The labelled gap for one break."""
    side = "below" if found["gap_pct"] < 0 else "above"
    why = ""
    if found["action"]:
        why = f"; NSE: {found['action']['subject']}, ex {found['action']['ex_date']}"
    elif not calendar_gap:
        why = "; no NSE corporate action explains it"
    across = "; the adjusted series is restated across it" if found["factor"] else ""
    return (f"price break on {found['date']} (opened {abs(found['gap_pct']):.1f}% {side} the previous "
            f"close{why}): prices before it are not comparable with later ones{across}")


def describe_restated(found):
    """The labelled gap for one restatement, so a figure that is not the source's says so."""
    back = f", back to {found['since']}," if found["since"] else ""
    return (f"prices before {found['date']}{back} are restated by {found['factor']:.4g} and volume "
            f"divided by it, for NSE: {found['action']['subject']}, ex {found['action']['ex_date']}; "
            f"Yahoo's bars jump {abs(found['gap_pct']):.1f}% there")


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
