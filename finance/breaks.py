"""Price breaks: sessions whose price is not comparable with the close before it.

Yahoo does not adjust for every demerger or scheme, and applies some bonuses and splits late,
from 1 January of the ex-date's year, or early, from a session in the weeks before the ex-date.
Each leaves a jump that no one traded. On the adjusted series the earlier bars are restated and
nothing is cut: by the NSE ratio where a bonus or split accounts for the jump, and on a demerger
or scheme ex-date by the ex-date open over the close before it, an estimate that includes that
day's market move. An unexplained jump, a ratio too small to tell from a real move, and a rights
issue or missed special dividend that opens the price far lower stay breaks: no indicator, trade
or return is carried across one. Every NSE corporate action within a series, or behind a jump
within it, is listed with what was done about it.

The one definition. `prices.py` marks the sessions and restates its adjusted series; indicators
and signals, both backtests, basket indices, close series and the trade check's averages cut at
the breaks left. Stored stop, target and alert levels are not cut: `compute/levels.py` reads them
against the unadjusted series, which is not restated. Dependency-free, like `caps.py`.
"""
import math
from bisect import bisect_left
from datetime import date, timedelta
from itertools import combinations

COLUMN = "Break"

# Opening gap against the previous close. The opening print, not the close: NSE's daily price
# bands let a real session close 20% away, and a corporate action moves the open.
MAX_GAP = 0.25          # a break even with no corporate action to explain it
DEMERGER_GAP = 0.05     # a larger jump on an ex-date is the action's, not a session's
FLAT_GAP = 0.0005       # a smaller gap on a demerger ex-date leaves nothing to restate
ACTION_GAP = 0.04       # a bonus or split the price still shows
ACTION_TOLERANCE = 0.04  # how closely that gap must match the action's factor
# A wrong restatement rewrites every earlier price, so the ratio must move the price further
# than a real opening gap plausibly does; a smaller one is only cut.
RESTATE_GAP = 0.15
# How far before a restated jump to look for bars Yahoo left unadjusted among adjusted ones.
LEFT_SESSIONS = 5
# How long before an ex-date Yahoo can apply a bonus or split; a like jump further back is a
# market move. The earliest seen is ten days.
EARLY_DAYS = 30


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


def _stays_across(previous, row, ratio):
    """Whether all of `row`'s session trades past halfway from `previous` to `previous * ratio`,
    as a restated bar does. A real gap that size often trades back over it: KTKBANK's did on
    13 Mar 2020, days before a 1:10 bonus it looked like."""
    halfway = previous * (1 + ratio) / 2
    return row["high"] < halfway if ratio < 1 else row["low"] > halfway


def _named(actions):
    """One {ex_date, subject} for the actions behind a jump, dated by the last of them."""
    last = max(a["ex_date"] for a in actions)
    return {"ex_date": last, "subject": "; ".join(dict.fromkeys(
        a["subject"] if a["ex_date"] == last else f"{a['subject']} (ex {a['ex_date']})" for a in actions))}


def find(candles, actions, others, adjusted=False, dividends=()):
    """-> (restated, breaks, listed) for one stock's date-sorted candles.

    `actions` are NSE's [{ex_date, factor, subject}], `factor` the share of the old price a bonus
    or split leaves and None for a demerger or scheme; `others` its [{ex_date, kind, subject}];
    `dividends` the sessions where the source's dividend adjustment steps.

    `restated` is empty unless `adjusted`; `restate` applies it. Each row of both lists is
    {date, gap_pct, action, factor, since, estimate, volume_divisor}: `action` is None when no
    corporate action explains the jump, `factor` restates the earlier bars and is None where the
    session stays cut, `since` is the unexplained jump that factor reaches back to, None for the
    whole series. `volume_divisor` is the change in share count: 1 for a demerger alone, None
    when a bonus or split of that date cannot be told apart from it.
    `listed` is {ex_date, kind, subject, treatment} for every action within the candles, with
    `gap_pct` on a flagged special dividend whose session the source's adjustment steps on.
    """
    if len(candles) < 2:
        return [], [], []
    moves = [row["open"] / prev["close"] - 1 for prev, row in zip(candles, candles[1:])]
    moves = [0.0, *moves]
    dates = [row["date"] for row in candles]
    by_day = {}
    for action in actions:
        by_day.setdefault(action["ex_date"], []).append(action)
    # Ex-dates with a demerger or scheme: a bonus or split there is not alone in the jump.
    mixed = {day for day, group in by_day.items() if any(a["factor"] is None for a in group)}
    found, ratios, estimates, years, handled = {}, {}, {}, {}, {}
    explained = set()  # ex-dates whose jump is on the ex-date or on 1 January
    for ex_date, group in sorted(by_day.items()):
        shares = [a for a in group if a["factor"] is not None]
        years.setdefault(ex_date[:4], []).extend(shares)
        on_day = _first_session(dates, ex_date)
        if not on_day:
            continue
        matched = _match(moves[on_day], shares)
        if ex_date in mixed and abs(moves[on_day]) >= FLAT_GAP:
            # The open prices everything that happened that day; only the share count needs the ratio.
            estimates[on_day] = 1 + moves[on_day], matched[0] if matched else (None if shares else 1.0)
        elif matched:
            ratios[on_day] = matched[0], {ex_date}
            explained.add(ex_date)
        else:
            continue
        found[on_day] = _named(group)
        handled[ex_date] = on_day
    for year, listed in sorted(years.items()):
        first = next((i for i, d in enumerate(dates) if d[:4] == year), None)
        if not first:
            continue
        matched = late(moves[first], listed, dates[first])
        if matched:
            ratio, chosen = matched
            days = {a["ex_date"] for a in chosen}
            found[first] = _named(chosen)
            handled.update(dict.fromkeys(days - mixed, first))
            explained |= days
            # One action leaves one jump, so a like gap on its ex-date is a market move.
            ratios = {i: step for i, step in ratios.items() if not step[1] & days}
            if not days & mixed:
                ratios[first] = ratio, days
    # A rights issue, and a special dividend the source did not adjust for, take value out of the
    # price. No amount is read from the subject, so a fall this size can only be cut.
    for other in others:
        on_day = _first_session(dates, other["ex_date"])
        if on_day and moves[on_day] < -DEMERGER_GAP and (
                other["kind"] == "rights"
                or other["kind"] == "special_dividend" and adjusted and dates[on_day] not in dividends):
            found.setdefault(on_day, _named([other]))
    # Any other may be applied early, whether or not the series has reached the ex-date.
    early = {}
    for ex_date, group in sorted(by_day.items()):
        shares = [a for a in group if a["factor"] is not None]
        if not shares or ex_date in explained:
            continue
        earliest = (date.fromisoformat(ex_date) - timedelta(days=EARLY_DAYS)).isoformat()
        jumps = {}
        for i in range(max(1, bisect_left(dates, earliest)), bisect_left(dates, ex_date)):
            matched = i not in found and _match(moves[i], shares)
            if matched and _stays_across(candles[i - 1]["close"], candles[i], matched[0]):
                jumps[i] = matched
        for i, (ratio, chosen) in jumps.items():
            found[i] = _named(chosen)
            early[ex_date] = i
            # One action leaves one jump, so of two like it neither can be taken for Yahoo's.
            if len(jumps) == 1 and ex_date not in mixed:
                ratios[i] = ratio, {ex_date}
    for i, move in enumerate(moves):
        if abs(move) > MAX_GAP:
            found.setdefault(i, None)
    ratios = {i: ratio for i, (ratio, _) in ratios.items()
              if i not in estimates and abs(1 - ratio) >= RESTATE_GAP}
    # The gap into a left-over bar undoes the ratio, however small: what precedes it is already
    # adjusted and must not be restated again.
    for i, ratio in ratios.items():
        for j in range(max(1, i - LEFT_SESSIONS), i):
            if abs((1 + moves[j]) * ratio - 1) < ACTION_TOLERANCE:
                found.setdefault(j, None)
    # A jump nothing explains leaves the share basis of the bars before it unknown.
    rows, unexplained = [], None
    for i in sorted(found):
        if not i:
            continue
        if found[i] is None:
            unexplained = dates[i]
        factor, divisor = estimates.get(i) or (ratios.get(i), ratios.get(i))
        rows.append({"date": dates[i], "gap_pct": round(100 * moves[i], 1), "action": found[i],
                     "factor": factor, "since": unexplained if factor else None,
                     "estimate": i in estimates, "volume_divisor": divisor})
    # The unadjusted series is what stored rupee levels are read against, so it stays the source's.
    restated = [row for row in rows if row["factor"]] if adjusted else []
    # A demerger that moves the price no more than a session does is never a break.
    quiet = {dates[i] for i in estimates if abs(moves[i]) <= DEMERGER_GAP}
    breaks = [row for row in rows if row not in restated and row["date"] not in quiet]
    return restated, breaks, _listed(dates, moves, actions, others, handled, early, restated, breaks,
                                     dividends if adjusted else ())


def _in_source(kind, action, day, move, dividends):
    """Whether the open on an action's session shows the source's prices already carry it."""
    if kind == "demerger_or_scheme":
        return abs(move) < FLAT_GAP
    if abs(move) > DEMERGER_GAP:
        return False
    if kind == "bonus_or_split":
        # A ratio too small to match as a jump can still be what the open shows.
        return abs(move) < abs((1 + move) / action["factor"] - 1)
    return kind == "special_dividend" and day in dividends


def _listed(dates, moves, actions, others, handled, early, restated, breaks, dividends):
    """Every action within the dates, or behind a jump within them, with its treatment."""
    estimated = {row["date"] for row in restated if row["estimate"]}
    restated = {row["date"] for row in restated}
    cut = {row["date"] for row in breaks}
    out = []
    for action in [*actions, *others]:
        kind = action.get("kind") or ("demerger_or_scheme" if action["factor"] is None else "bonus_or_split")
        # A demerger sharing the ex-date stays on its own session.
        i = early.get(action["ex_date"]) if kind == "bonus_or_split" else None
        if i is None and "factor" in action:
            i = handled.get(action["ex_date"])
        if i is None:
            if not dates[0] < action["ex_date"] <= dates[-1]:
                continue
            i = _first_session(dates, action["ex_date"])
        day = dates[i] if i else None
        # A ratio restates its own bonus or split only; an estimate prices all that happened that day.
        if day in (restated if kind == "bonus_or_split" else estimated):
            treatment = "restated"
        elif day in cut:
            treatment = "break"
        elif kind == "buyback":
            treatment = "none"
        elif day and _in_source(kind, action, day, moves[i], dividends):
            treatment = "source"
        else:
            treatment = "flagged"
        row = {"ex_date": action["ex_date"], "kind": kind, "subject": action["subject"], "treatment": treatment}
        if treatment == "flagged" and kind == "special_dividend" and day in dividends:
            row["gap_pct"] = round(100 * moves[i], 1)
        out.append(row)
    return sorted(out, key=lambda row: row["ex_date"])


def restate(candles, restated):
    """`candles` with the bars before each restated session put on that session's basis: prices
    times its factor, volume divided by its `volume_divisor`."""
    out = []
    for row in candles:
        steps = [step for step in restated if (step["since"] or "") <= row["date"] < step["date"]]
        if steps:
            factor = math.prod(step["factor"] for step in steps)
            divisor = math.prod(step["volume_divisor"] or 1.0 for step in steps)
            row = {**row, **{key: row[key] * factor for key in ("open", "high", "low", "close")},
                   "volume": float(round(row["volume"] / divisor))}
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
    action = f"for NSE: {found['action']['subject']}, ex {found['action']['ex_date']}"
    jump = f"Yahoo's bars jump {abs(found['gap_pct']):.1f}% there"
    if not found["estimate"]:
        return (f"prices before {found['date']}{back} are restated by {found['factor']:.4g} and volume "
                f"divided by it, {action}; {jump}")
    if found["volume_divisor"] is None:
        volume = ("; earlier volume is left as Yahoo gives it, and whether that reflects the bonus or split of "
                  "that date is not verified")
    elif found["volume_divisor"] != 1:
        volume = f"; earlier volume is divided by {found['volume_divisor']:.4g}"
    else:
        volume = ""
    return (f"prices before {found['date']}{back} are restated by {found['factor']:.4g}, an estimate from "
            f"the ex-date opening price that includes that day's market move, {action}; {jump}{volume}")


def describe_flagged(entry, adjusted):
    """The labelled gap for a listed action that is neither restated nor cut."""
    if "gap_pct" in entry:
        dividend = (f"Yahoo's dividend adjustment steps there but the price still opens "
                    f"{abs(entry['gap_pct']):.1f}% from the previous close, so whether it covers this one is not "
                    "verified")
    elif adjusted:
        dividend = "Yahoo's dividend adjustment does not show it, so earlier prices are not adjusted for it"
    else:
        dividend = "the unadjusted series is not adjusted for dividends"
    why = {
        "rights": "rights issue, not restated here; whether Yahoo's prices account for it is not verified",
        "special_dividend": dividend,
        "merger": "a merger or amalgamation states no price factor",
        "demerger_or_scheme": ("no session within a week of its ex-date gives a factor" if adjusted
                               else "the unadjusted series is not restated"),
        "bonus_or_split": "its ex-date price does not show that Yahoo's prices account for it",
    }[entry["kind"]]
    return f"corporate action not adjusted (NSE: {entry['subject']}, ex {entry['ex_date']}): {why}"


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
