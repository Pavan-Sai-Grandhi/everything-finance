"""The dated inputs a strategy spec reads beyond a symbol's own bars.

A spec's optional `inputs` block names them. `build` loads them and returns, per symbol, a
frame of extra columns on that symbol's sessions, which `strategy.py` joins before it
evaluates any expression, so the grammar reads them like any other column. The live screen
and the backtest both call `build`, so they see the same inputs.

Every join is as-of: a symbol's bar on day t sees an input's latest bar on or before t,
never a later one, and nothing older than `STALE_DAYS`.

    inputs:
      series:              # alias -> yfinance symbol
        mkt: "^CRSLDX"     # expressions read mkt.Close, mkt.sma200, mkt.roc126, ...
"""
from __future__ import annotations

import re

from finance.compute import ta

pd = ta.pd

OHLCV = ("Open", "High", "Low", "Close", "Volume")
STALE_DAYS = 7
_ALIAS_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_DOTTED_RE = re.compile(r"(?<![\w.])([A-Za-z_]\w*)\.([A-Za-z_]\w*)(?![\w.])")


def _mapping(value, label):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a mapping")
    return value


def config(spec):
    """The validated `inputs` block: {series: {alias: ticker}}."""
    block = _mapping(spec.get("inputs"), "inputs")
    unknown = set(block) - {"series"}
    if unknown:
        raise ValueError(f"unknown inputs keys: {sorted(unknown)}")
    series = _mapping(block.get("series"), "inputs.series")
    for alias, ticker in series.items():
        if not isinstance(alias, str) or not _ALIAS_RE.match(alias):
            raise ValueError(f"inputs.series alias {alias!r} must be lower-case letters, digits or _")
        if not isinstance(ticker, str) or not ticker.strip():
            raise ValueError(f"inputs.series.{alias} must name a symbol")
    return {"series": {alias: ticker.strip() for alias, ticker in series.items()}}


def dotted(expressions):
    """{alias: {token}} for every `alias.token` the expressions read."""
    out = {}
    for expr in expressions:
        for alias, token in _DOTTED_RE.findall(expr):
            out.setdefault(alias, set()).add(token)
    return out


def _token_ok(token):
    return token in OHLCV or ta.is_feature(token)


def validate(spec, expressions):
    """Reject an undeclared alias or an unknown column before any fetch."""
    cfg = config(spec)
    for alias, tokens in dotted(expressions).items():
        if alias not in cfg["series"]:
            raise ValueError(f"{alias}.{sorted(tokens)[0]} reads an alias that inputs does not declare")
        bad = sorted(t for t in tokens if not _token_ok(t))
        if bad:
            raise ValueError(f"{alias}.{bad[0]} is not an OHLCV column or a ta feature")
    return cfg


def _columns(frame, tokens):
    """`frame` with each token computed on it, restricted to those tokens."""
    out = ta.materialize(frame, [t for t in tokens if t not in OHLCV])
    return out[sorted(tokens)]


def as_of(frame, index):
    """`frame` on `index`: each row is the latest at or before that date, within STALE_DAYS."""
    frame = frame.sort_index()
    return frame.reindex(index, method="ffill", tolerance=pd.Timedelta(days=STALE_DAYS))


def _prefixed(frame, alias):
    return frame.rename(columns=lambda col: f"{alias}.{col}")


def default_series_loader(ticker, years):
    from finance.sources import prices
    return prices.history_df(ticker, period=f"{years}y", adjusted=True)


def build(frames, spec, expressions, years, series_loader=None):
    """({symbol: extra-columns frame or None}, gaps) for the symbols in `frames`.

    `frames` maps each symbol to its raw OHLCV frame. A symbol gets None when the spec
    reads no inputs. An input that cannot load leaves its columns NaN, so no condition on
    it holds, and names the gap.
    """
    cfg = validate(spec, expressions)
    wanted = dotted(expressions)
    if not wanted:
        return {symbol: None for symbol in frames}, []
    series_loader = series_loader or default_series_loader
    gaps, shared = [], []
    for alias, tokens in sorted(wanted.items()):
        ticker = cfg["series"][alias]
        try:
            raw, source_gaps = series_loader(ticker, years)
        except Exception as exc:  # noqa: BLE001 — a failed input is a gap, never a crash
            raw, source_gaps = None, [str(exc)]
        gaps.extend(f"inputs.series.{alias} ({ticker}): {gap}" for gap in source_gaps)
        if raw is None or not len(raw):
            gaps.append(f"inputs.series.{alias} ({ticker}): no history; conditions on it never hold")
            shared.append(pd.DataFrame(columns=[f"{alias}.{t}" for t in sorted(tokens)], dtype=float))
            continue
        shared.append(_prefixed(_columns(raw, tokens), alias))
    out = {}
    for symbol, frame in frames.items():
        parts = [as_of(part, frame.index) if len(part) else
                 pd.DataFrame(index=frame.index, columns=part.columns, dtype=float)
                 for part in shared]
        out[symbol] = pd.concat(parts, axis=1)
    return out, gaps
