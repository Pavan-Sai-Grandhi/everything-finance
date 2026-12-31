"""Ranked rotation: one portfolio that holds the top-ranked symbols and rebalances.

A spec with a `rotation` block is backtested here instead of per symbol. Every `every`
sessions, at the close, the symbols with a bar that day, a rank, and `entry.signal` true (when
the spec has one) are sorted by `rotation.rank`; the best `top_k` become the target book. At
the next session's open the book sells what left the target and resets every target to an
equal share of equity, in whole shares, paying commission on each side. Empty slots stay in
cash. Equity is marked at each close. A symbol held into a price break (`breaks.py`) is sold
at the close before it, and none is bought on the break session.

Reached through: run_backtest, when the spec has a `rotation` block.
"""
from __future__ import annotations

import math

from finance import breaks
from finance.compute import spec_inputs, strategy, ta

pd = ta.pd

CAVEATS = [
    "survivorship bias: current symbols only; a momentum rank is most exposed to it because delisted losers are absent",
    "ranks compare only the symbols in this run, not the whole market",
    "in-sample historical test; parameter selection history is unknown; no walk-forward validation",
    "fills at the next session's open in whole shares; a symbol with no bar that day is not bought, and its sale waits for its next bar",
    "commission per side covers charges and slippage; no tax, no impact cost",
    "no R-multiple: positions carry no stop, so judge the book on return and drawdown against the benchmark",
    f"a symbol held into a price break (a bonus or split not restated, a rights issue or special dividend Yahoo left in the price, or any opening gap over {breaks.MAX_GAP:.0%}, which a real move can make) is sold at the close before it; what the holder received in its place is not modelled",
]


def _decision_dates(calendar, ranked, every):
    """Every `every`-th session from the first session with any rank."""
    first = next((i for i, day in enumerate(calendar) if ranked.loc[day].notna().any()), None)
    return set() if first is None else set(calendar[first::every])


def simulate(frames, spec, extras, capital, commission):
    """({equity, trades, rebalances, open_positions}, gaps) for a rotation spec."""
    cfg = strategy.rotation_config(spec, spec_inputs.config(spec))
    gaps = []
    eligible, ranks, opens, closes, broken = {}, {}, {}, {}, {}
    for sym, raw in frames.items():
        try:
            enriched = strategy.enrich(raw, spec, extras.get(sym))
            eligible[sym] = strategy.entry_signal_series(enriched, spec)
            ranks[sym] = enriched[cfg["rank"]]
            opens[sym], closes[sym] = raw["Open"], raw["Close"]
            if breaks.COLUMN in raw:
                broken[sym] = set(raw.index[raw[breaks.COLUMN].eq(True)])
        except Exception as exc:  # noqa: BLE001 — a symbol that cannot be read is a gap
            gaps.append(f"{sym}: cannot rank: {exc}")
    if not ranks:
        return {"equity": pd.Series(dtype=float), "trades": [], "rebalances": 0, "open_positions": 0,
            "decision_dates": 0}, gaps
    ranks = pd.DataFrame(ranks)
    eligible = pd.DataFrame(eligible).reindex(ranks.index).fillna(False).astype(bool)
    opens, closes = pd.DataFrame(opens).reindex(ranks.index), pd.DataFrame(closes).reindex(ranks.index)
    marks = closes.ffill()
    calendar = list(ranks.index)
    decisions = _decision_dates(calendar, ranks, cfg["every"])

    cash, shares, spells, book = float(capital), {}, {}, []
    trades, equity, pending, rebalances, unfilled = [], {}, None, 0, 0
    previous = None

    def close_spell(sym, day):
        spell = spells.pop(sym)
        pnl = spell["cash_in"] - spell["cash_out"]
        trades.append({"symbol": sym, "strategy": spec.get("name"),
                       "entry_date": spell["entry_date"], "exit_date": str(day.date()),
                       "cost": round(spell["cash_out"], 2), "proceeds": round(spell["cash_in"], 2),
                       "pnl": round(pnl, 2), "return_pct": round(100 * pnl / spell["cash_out"], 2),
                       "year": day.year})

    def trade(sym, qty, price, day):
        nonlocal cash
        value = qty * price
        fee = abs(value) * commission
        cash -= value + fee
        shares[sym] = shares.get(sym, 0) + qty
        spell = spells.setdefault(sym, {"entry_date": str(day.date()), "cash_out": 0.0, "cash_in": 0.0})
        if qty > 0:
            spell["cash_out"] += value + fee
        else:
            spell["cash_in"] += -value - fee
        if shares[sym] == 0:
            del shares[sym]
            close_spell(sym, day)

    for day in calendar:
        day_open = opens.loc[day]
        tradeable = {sym for sym in day_open.index if math.isfinite(day_open[sym]) and day_open[sym] > 0}
        cut = {sym for sym, days in broken.items() if day in days}
        for sym in [s for s in shares if s in cut]:
            trade(sym, -shares[sym], float(marks.loc[previous, sym]), previous)
            gaps.append(f"{sym}: held into the {day.date()} price break; sold at the close before it")
        tradeable -= cut
        if pending is not None:
            book = pending
        # A symbol that left the book sells at its first open since; one with no bar waits.
        for sym in [s for s in shares if s not in book and s in tradeable]:
            trade(sym, -shares[sym], float(day_open[sym]), day)
        if pending is not None:
            value = cash + sum(qty * (float(day_open[s]) if s in tradeable else float(marks.loc[day, s]))
                               for s, qty in shares.items())
            slot = value / cfg["top_k"]
            targets = [s for s in pending if s in tradeable]
            unfilled += len([s for s in pending if s not in tradeable and s not in cut])
            gaps.extend(f"{s}: price break on the {day.date()} fill day; not bought" for s in pending if s in cut)
            for sym in sorted(targets, key=lambda s: shares.get(s, 0) * float(day_open[s]) - slot, reverse=True):
                price = float(day_open[sym])
                want = int(slot // (price * (1 + commission)))
                delta = want - shares.get(sym, 0)
                if delta > 0:
                    delta = min(delta, int(max(cash, 0) // (price * (1 + commission))))
                if delta:
                    trade(sym, delta, price, day)
            pending = None
        equity[day] = cash + sum(qty * float(marks.loc[day, s]) for s, qty in shares.items())
        if day in decisions and day != calendar[-1]:
            pool = ranks.loc[day][eligible.loc[day] & ranks.loc[day].notna() & closes.loc[day].notna()]
            pending = list(pool.sort_values(kind="mergesort").index[:cfg["top_k"]])
            rebalances += 1
        previous = day
    if unfilled:
        gaps.append(f"{unfilled} target slots had no open on the fill day and stayed in cash")
    # Before the first decision the book is idle warm-up; the record starts there.
    curve = pd.Series(equity, dtype=float)
    if decisions:
        curve = curve[curve.index >= min(decisions)]
    return {"equity": curve, "trades": trades, "rebalances": rebalances,
            "open_positions": len(shares), "decision_dates": len(decisions)}, gaps


def _curve_stats(equity):
    days = (equity.index[-1] - equity.index[0]).days
    years = days / 365.25
    total = float(equity.iloc[-1] / equity.iloc[0] - 1)
    peak = equity.cummax()
    daily = equity.pct_change().dropna()
    return {
        "start": str(equity.index[0].date()), "end": str(equity.index[-1].date()),
        "total_return_pct": round(100 * total, 1),
        "cagr_pct": round(100 * ((1 + total) ** (1 / years) - 1), 1) if years > 0 and total > -1 else None,
        "max_dd_pct": round(100 * float(((equity - peak) / peak).min()), 1),
        "ann_vol_pct": round(100 * float(daily.std() * math.sqrt(252)), 1) if len(daily) > 1 else None,
    }


def summarize(result, capital, benchmark=None):
    """Book-level statistics, closed-spell statistics and, if given, the benchmark's."""
    equity = result["equity"]
    if not len(equity):
        return {"rebalances": 0, "note": "no session could be ranked"}
    book = _curve_stats(equity)
    by_year = equity.groupby(equity.index.year).last()
    starts = by_year.shift(1).fillna(capital)
    out = {
        **book, "rebalances": result["rebalances"], "open_positions_at_end": result["open_positions"],
        "by_year_return_pct": {str(y): round(float(100 * (by_year[y] / starts[y] - 1)), 1) for y in by_year.index},
        "return_basis": "one portfolio marked at each close from the first ranked session (indicator warm-up excluded); open positions included at their last close",
    }
    trades = result["trades"]
    if trades:
        t = pd.DataFrame(trades)
        out.update({"closed_positions": len(t),
                    "win_rate_pct": round(100 * float((t.pnl > 0).mean()), 1),
                    "avg_return_pct": round(float(t.return_pct.mean()), 2),
                    "median_return_pct": round(float(t.return_pct.median()), 2)})
    if benchmark is not None:
        bench = benchmark.reindex(equity.index).ffill().dropna()
        if len(bench) > 1:
            out["benchmark"] = _curve_stats(bench)
    return out
