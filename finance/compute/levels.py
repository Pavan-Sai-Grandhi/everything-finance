"""A stored price level read in the share terms of the bars it is compared with.

A stop, target, alert level or fill price is written in the share terms of its day. From the
ex-date of an NSE bonus or split the price is lower by that ratio with nothing traded, and Yahoo
restates its history for it: usually all of it, sometimes only from a later date, now and then
from before the ex-date. So each bar is in the old terms or the new, and the level has to match
the bar it meets, whichever side of the ex-date the level was written. Where an early jump may
be a market move instead, the bars before it are read both ways and only a crossing under both
counts.

The one definition, read by the trade check, the alerts and the close of a trade. A stored value
is never rewritten. Demergers are not restated, because NSE states no ratio for them.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

from finance import breaks, spine
from finance.sources import filings, prices

def india_today():
    return datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()


@dataclass(frozen=True)
class Reading:
    """How one level is to be read. `held` says why it cannot be compared at all, `unverified`
    that NSE's list could not be read, so a crossing is not yet evidence."""

    # (ex_date, subject, factor, step, stepped, doubted): `factor` takes the level to the newest
    # terms, 1 when it was written in them. Bars before `step` are still in the old ones, `stepped`
    # of the factor away; "" means every bar is in the newest. `doubted` means the step may be a
    # market move, which leaves the bars before it in the newest terms too.
    changes: tuple = ()
    held: str | None = None
    unverified: str | None = None

    def factor(self, day=None, as_move=False):
        """What to multiply the level by for the bar of `day`; None is the newest terms.
        `as_move` reads a doubted step as a market move."""
        out = 1.0
        for _, _, factor, step, stepped, doubted in self.changes:
            old = day and step and day < step and not (as_move and doubted)
            out *= factor / stepped if old else factor
        return out

    def at(self, level, day=None, as_move=False):
        factor = self.factor(day, as_move)
        # To the paisa, as Yahoo rounds its restated prices, so an exact touch stays one.
        return level if factor == 1 else round(level * factor, 2)

    def after(self, day):
        """The factor of the changes that take effect after `day`."""
        return math.prod(factor for ex, _, factor, *_ in self.changes if ex > day)

    def count(self, shares, after="", until=None):
        """`shares` as held once the changes after `after`, up to `until`, have applied."""
        for ex, _, factor, *_ in self.changes:
            if factor != 1 and after < ex and (until is None or ex <= until):
                # Each action pays its own fraction of a share out in cash.
                shares = int(shares / factor + 1e-6)
        return shares

    def first_crossing(self, level, bars, crossed):
        """-> (hit, doubt), each a (day, price) of the date-ordered `bars` or None: the first that
        `crossed(price, level)` however its share terms read, and failing that the first that
        crosses in only one reading."""
        doubt = None
        for day, price in bars:
            readings = [crossed(price, self.at(level, day, as_move)) for as_move in (False, True)]
            if all(readings):
                return (day, price), None
            if any(readings) and doubt is None:
                doubt = day, price
        return None, doubt

    @property
    def unsure(self):
        """Why the bars before an early jump may be in either share terms."""
        return "; ".join(
            f"the price jumps on {step}, before the ex-date, by about the ratio of {subject} (ex {ex}): "
            "Yahoo applying it early and a real move cannot be told apart"
            for ex, subject, _, step, _, doubted in self.changes if doubted)

    @property
    def actions(self):
        """The actions that change the level as written."""
        return [{"ex_date": ex, "subject": subject, "factor": round(factor, 6)}
                for ex, subject, factor, *_ in self.changes if factor != 1]

    @property
    def note(self):
        return "; ".join(f"{subject}, ex {ex}" for ex, subject, *_ in self.changes)


def plan_written(trade):
    """The day a trade idea's stop and target were written: `plan.set_on`, else `created`, else
    the day of the fill."""
    return (spine.iso_date((trade.get("plan") or {}).get("set_on")) or spine.iso_date(trade.get("created"))
            or spine.iso_date(trade.get("entry_date")))


def _shared_jumps(found, dates, actions):
    """-> {ex_date: (step, stepped)} where one jump on a year's first session carries several
    ex-dates, of which the break names only the last."""
    out = {}
    for brk in found:
        day = brk["date"]
        if not brk["action"] or day != next((d for d in dates if d[:4] == day[:4]), None):
            continue
        matched = breaks.late(brk["gap_pct"] / 100, actions, day)
        shares = {}
        for action in matched[1] if matched else ():
            shares[action["ex_date"]] = shares.get(action["ex_date"], 1.0) * action["factor"]
        if len(shares) > 1:
            out.update({ex: (day, stepped) for ex, stepped in shares.items()})
    return out


def read(symbol, set_on, today, dates=None, found=()):
    """The reading of a level written on `set_on` (ISO, None if unknown) for `symbol`.

    `dates` are the sorted sessions of the series it will be compared with and `found` that
    series' price breaks, or None when the series cannot show them. Without `dates` only the
    share terms of `today` are read, for showing a level or settling a close dated `today`.
    """
    # No action can have followed a level written today, but older bars may still be in old terms.
    current = bool(set_on) and set_on >= today
    symbol = spine.norm_symbol(symbol)
    if (current and not dates) or prices.yf_ticker(symbol) != f"{symbol}.NS":
        return Reading()
    listed, gap = filings.price_actions()
    if gap:
        if current:
            return Reading()
        return Reading(unverified=f"NSE's list of bonuses and splits could not be read ({gap})")
    # Actions since the level was written, and any that older bars of the series may predate.
    start = min(filter(None, (set_on, dates[0] if dates else None)), default=today)
    by_day = {}
    for action in listed.get(symbol, []):
        if action["factor"] is not None and action["ex_date"] > start:
            by_day.setdefault(action["ex_date"], []).append(action)
    shared = _shared_jumps(found, dates, listed.get(symbol, [])) if dates and found is not None else {}
    changes = []
    for ex, group in sorted(by_day.items()):
        factor = math.prod(a["factor"] for a in group)
        subject = "; ".join(dict.fromkeys(a["subject"] for a in group))
        name = f"{subject} (ex {ex})"
        if set_on is None:
            return Reading(held=f"the date this level was written is unknown, and {name} falls after the "
                                "price history starts")
        if not dates:
            if ex <= today:
                changes.append((ex, subject, factor, "", factor, False))
            continue
        ex_session = next((d for d in dates if d >= ex), None)
        if found is None:
            if ex <= set_on:  # written in the new terms, and nothing shows the bars are not
                continue
            if dates[0] < ex:
                return Reading(held=f"the price file has no open column, so it cannot show which bars "
                                    f"already carry {name}")
            changes.append((ex, subject, factor, "", factor, False))
            continue
        # A bonus and a split sharing an ex-date move the price by their product, and Yahoo can
        # have restated only one of them.
        candidates = {factor, *(a["factor"] for a in group)}
        early = (date.fromisoformat(ex) - timedelta(days=breaks.EARLY_DAYS)).isoformat()
        steps, stray = [shared[ex]] if ex in shared else [], []
        for brk in found:
            action = brk["action"]
            if (any(brk["date"] == day for day, _ in shared.values())
                    or brk["date"] > (ex_session or dates[-1])
                    or (action["ex_date"] != ex if action else brk["date"] < early)):
                continue
            ratio = 1 + brk["gap_pct"] / 100
            nearest = min(candidates, key=lambda c: abs(ratio / c - 1))
            if abs(ratio / nearest - 1) < breaks.ACTION_TOLERANCE:
                steps.append((brk["date"], nearest))
            elif brk["date"] > set_on:
                stray.append(brk["date"])
        if stray:
            return Reading(held=f"the price jumps on {stray[0]} by an amount that {name} does not explain")
        year_first = next((d for d in dates if d[:4] == ex[:4]), None)
        # A real gap can be the size of a ratio this small, so none of these need be Yahoo's.
        doubted = bool(steps) and all(
            day < ex and day != year_first and abs(1 - stepped) < breaks.RESTATE_GAP for day, stepped in steps)
        if len(steps) > 1 and not doubted:
            return Reading(held=f"the price steps more than once for {name}")
        if ex_session is None:
            if ex > today:
                if steps:
                    return Reading(held=f"Yahoo's prices show {name} from {steps[0][0]}, before the ex-date")
                continue
            if not steps or doubted:
                return Reading(held=f"{name} is effective, and the price history has no session from "
                                    "the ex-date yet")
        step, stepped = max(steps, default=("", factor))
        # From 1 January is Yahoo's late application, made after the ex-date; any other early
        # date may already have been on screen when the level was written.
        first_step = min(steps, default=("",))[0]
        if first_step and first_step <= set_on < ex and first_step != year_first:
            return Reading(held=f"the level was written after Yahoo's prices moved for {name} on {first_step} "
                                "and before the ex-date, so its share terms are unknown")
        written = factor if set_on < ex else 1.0
        if written != 1 or step:
            changes.append((ex, subject, written, step, stepped, doubted))
    return Reading(changes=tuple(changes))
