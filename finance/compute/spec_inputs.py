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
      ranks:               # cross-sectional rank across the symbols in the run
        mom:               # expressions read mom (1 = best) and mom_pct (rank / ranked count)
          score:           # weighted sum of each column's cross-sectional z-score
            - {column: retvol126, weight: 0.5}
            - {column: retvol252, weight: 0.5}

A rank on day t uses only the symbols with a bar and a finite score on t.
"""
from __future__ import annotations

import math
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


def _score(value, label):
    if not isinstance(value, list) or not value:
        raise ValueError(f"{label}.score must be a nonempty list of {{column, weight}}")
    out = []
    for item in value:
        if not isinstance(item, dict) or set(item) - {"column", "weight"}:
            raise ValueError(f"{label}.score items take column and weight")
        column, weight = item.get("column"), item.get("weight", 1)
        if not isinstance(column, str) or not ta.is_feature(column):
            raise ValueError(f"{label}.score column {column!r} is not a ta feature")
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(weight) or weight == 0:
            raise ValueError(f"{label}.score weight for {column} must be a finite nonzero number")
        out.append((column, float(weight)))
    return out


def config(spec):
    """The validated `inputs` block: {series: {alias: ticker}, ranks: {name: [(column, weight)]}}."""
    block = _mapping(spec.get("inputs"), "inputs")
    unknown = set(block) - {"series", "ranks"}
    if unknown:
        raise ValueError(f"unknown inputs keys: {sorted(unknown)}")
    series = _mapping(block.get("series"), "inputs.series")
    for alias, ticker in series.items():
        if not isinstance(alias, str) or not _ALIAS_RE.match(alias):
            raise ValueError(f"inputs.series alias {alias!r} must be lower-case letters, digits or _")
        if not isinstance(ticker, str) or not ticker.strip():
            raise ValueError(f"inputs.series.{alias} must name a symbol")
    ranks = {}
    for name, rank in _mapping(block.get("ranks"), "inputs.ranks").items():
        label = f"inputs.ranks.{name}"
        if not isinstance(name, str) or not _ALIAS_RE.match(name) or _token_ok(name) or name in series:
            raise ValueError(f"{label}: a rank name must be lower-case, and not a ta feature or a series alias")
        rank = _mapping(rank, label)
        if set(rank) - {"score"}:
            raise ValueError(f"{label} takes only score")
        ranks[name] = _score(rank.get("score"), label)
    return {"series": {alias: ticker.strip() for alias, ticker in series.items()}, "ranks": ranks}


def rank_columns(cfg):
    return {col for name in cfg["ranks"] for col in (name, f"{name}_pct")}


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


def cross_rank(frames, score):
    """{symbol: frame of rank, pct} on each symbol's sessions.

    On each date, the symbols with a bar and every score column finite are z-scored per
    column, the z-scores summed by weight, and ranked: 1 is the highest score, pct is the
    rank over the count ranked that day. Others are unranked (NaN) that day.
    """
    panels = {column: pd.DataFrame({sym: ta.feature_series(frame, column) for sym, frame in frames.items()})
              for column, _ in score}
    valid = None
    for panel in panels.values():
        finite = panel.notna() & ta.np.isfinite(panel.astype(float))
        valid = finite if valid is None else valid & finite.reindex_like(valid).fillna(False)
    total = None
    for column, weight in score:
        panel = panels[column].reindex_like(valid).where(valid)
        spread = panel.std(axis=1, ddof=0)
        z = panel.sub(panel.mean(axis=1), axis=0).div(spread.where(spread > 0), axis=0)
        z = z.where(spread > 0, 0.0).where(valid)
        total = weight * z if total is None else total + weight * z
    rank = total.rank(axis=1, ascending=False, method="min")
    pct = rank.div(rank.notna().sum(axis=1), axis=0)
    return {sym: pd.DataFrame({"rank": rank[sym], "pct": pct[sym]}).reindex(frame.index)
            for sym, frame in frames.items()}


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
    if not wanted and not cfg["ranks"]:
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
    ranked = {name: cross_rank(frames, score) for name, score in cfg["ranks"].items()} if frames else {}
    out = {}
    for symbol, frame in frames.items():
        parts = [as_of(part, frame.index) if len(part) else
                 pd.DataFrame(index=frame.index, columns=part.columns, dtype=float)
                 for part in shared]
        for name, by_symbol in ranked.items():
            parts.append(by_symbol[symbol].rename(columns={"rank": name, "pct": f"{name}_pct"}))
        out[symbol] = pd.concat(parts, axis=1) if parts else None
    return out, gaps
