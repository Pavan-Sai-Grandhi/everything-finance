"""The earnings breakout: a quarter's profit above every earlier quarter on record.

`methods/fundamentals.md` → *Inflection: what is new* reads it. A new earnings level is the
first sign that something in the business changed; whether it lasts is the analyst's
question. Computed here so a breakout is never eyeballed off a 13-column table.

`breakout(quarters)` is pure over the `quarters` table `get_company_fundamentals` returns
(oldest first). `read(symbol)` fetches that table and scores it.

Reached through `get_earnings_breakout` on `finance-company`, and by `stock_scan`'s
earnings-breakout gate.
"""
from __future__ import annotations

from finance import spine
from finance.spine import envelope as _envelope

PROFIT_ROW = "Net Income"
REVENUE_ROW = "Total Revenue"
MIN_PRIOR = 8          # two years of earlier quarters before "a level never seen" means anything


def _series(quarters, row):
    """The row's interim values, oldest first, with their column labels."""
    if not isinstance(quarters, dict):
        return [], []
    cols = quarters.get("columns") or []
    kinds = quarters.get("period_kinds") or ["interim"] * len(cols)
    vals = (quarters.get("rows") or {}).get(row) or []
    pairs = [(c, v) for c, k, v in zip(cols, kinds, vals) if k == "interim"]
    return [c for c, _ in pairs], [round(v, 2) if spine.is_finite(v) else None for _, v in pairs]


def _level(quarters, row):
    """One row read for a new high: status yes/no/unknown plus the numbers that decided it."""
    cols, vals = _series(quarters, row)
    if not vals or vals[-1] is None:
        return {"status": "unknown", "reason": f"latest quarter's {row} not published"}
    prior = [(c, v) for c, v in zip(cols[:-1], vals[:-1]) if v is not None]
    if len(prior) < MIN_PRIOR:
        return {"status": "unknown",
                "reason": f"{len(prior)} earlier quarters of {row}; {MIN_PRIOR} needed"}
    latest = vals[-1]
    high_col, high = max(prior, key=lambda p: p[1])
    year_ago = vals[-5] if len(vals) >= 5 else None
    out = {
        "status": "yes" if latest > 0 and latest > high else "no",
        "quarter": cols[-1], "latest": latest,
        "prior_high": high, "prior_high_quarter": high_col,
        "pct_of_prior_high": round(100.0 * latest / high, 1) if high > 0 else None,
        "quarters_since_prior_high": len(cols) - 1 - cols.index(high_col),
        "yoy_pct": (round(100.0 * (latest / year_ago - 1.0), 1)
                    if year_ago is not None and year_ago > 0 else None),
        "quarters_compared": len(prior),
    }
    return out


def breakout(quarters):
    """`{earnings, revenue}` new-high reads. `earnings.status` is the call; `revenue` says
    whether the top line confirms it. A profit high on flat revenue is margin or other
    income, and check 7 (earnings quality) decides which."""
    return {"earnings": _level(quarters, PROFIT_ROW), "revenue": _level(quarters, REVENUE_ROW)}


def read(symbol, fresh=False, sid=None, fetch=None):
    """Fetch one company's quarters and score the breakout, as an envelope. `sid` skips the
    ticker search when the caller already holds Tickertape's own id (a screen row does)."""
    from finance.sources import fundamentals
    fetch = fetch or (lambda s: fundamentals.fetch(s, sections=["quarters"], fresh=fresh, sid=sid))
    env = fetch(symbol)
    data = (env or {}).get("data") or {}
    gaps = list((env or {}).get("gaps") or [])
    if not (env or {}).get("ok"):
        return _envelope(False, (env or {}).get("source"), {"symbol": data.get("symbol", symbol)},
                         gaps + ["quarterly results unavailable; earnings breakout not computed"])
    scored = breakout(data.get("quarters"))
    gaps += [f"earnings breakout: {r['reason']}" for r in scored.values() if r["status"] == "unknown"]
    return _envelope(True, env.get("source"), {"symbol": data.get("symbol", symbol), **scored}, gaps)
