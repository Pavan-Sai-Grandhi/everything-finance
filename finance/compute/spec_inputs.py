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
      groups:              # alias -> symbol-to-group map + group-to-series map
        sector:            # expressions read sector.Close, sector.roc126, sector.srs_pct, ...
          map: nse_industry          # nse_industry | {SYMBOL: group} | path to a YAML/JSON mapping
          series: nse_sectors        # nse_sectors | member_baskets | {group: series reference}
      ranks:               # cross-sectional ranks
        mom:               # over the run's symbols: read as mom (1 = best) and mom_pct
          score:           # weighted sum of each column's cross-sectional z-score
            - {column: retvol126, weight: 0.5}
            - {column: retvol252, weight: 0.5}
        srs:               # over a group alias's series: read as sector.srs, sector.srs_pct
          over: sector
          score: [{column: roc126, weight: 1}]
      events:              # name -> dated per-symbol events: nse_results | path to {SYMBOL: [timestamps]}
        results: nse_results   # read as results_age, results_ret, results_volx

A rank on day t uses only the members with a bar and a finite score on t. An event's reaction
session is the session of its timestamp when filed before the 15:30 IST close, else the next
session; a date with no time counts as after the close.
"""
from __future__ import annotations

import math
import re
from datetime import time

from finance import breaks
from finance.compute import ta

pd = ta.pd

OHLCV = ("Open", "High", "Low", "Close", "Volume")
STALE_DAYS = 7
MARKET_CLOSE = time(15, 30)
EVENT_COLUMNS = ("age", "ret", "volx")
_ALIAS_RE = re.compile(r"^[a-z][a-z0-9_]*$")
_DOTTED_RE = re.compile(r"(?<![\w.])([A-Za-z_]\w*)\.([A-Za-z_]\w*)(?![\w.])")


def _mapping(value, label):
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be a mapping")
    return value


def _token_ok(token):
    return token in OHLCV or ta.is_feature(token)


def _name(name, label, taken):
    if not isinstance(name, str) or not _ALIAS_RE.match(name) or _token_ok(name) or name in taken:
        raise ValueError(f"{label}: names are lower-case letters, digits or _, unique, and not a ta feature")
    return name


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


def _group(value, label):
    block = _mapping(value, label)
    if set(block) != {"map", "series"}:
        raise ValueError(f"{label} takes map and series")
    gmap, series = block["map"], block["series"]
    if not (gmap == "nse_industry" or isinstance(gmap, dict) or (isinstance(gmap, str) and gmap.strip())):
        raise ValueError(f"{label}.map must be nse_industry, a mapping or a file path")
    if isinstance(gmap, dict) and any(not isinstance(k, str) or not isinstance(v, str) for k, v in gmap.items()):
        raise ValueError(f"{label}.map maps symbols to group names")
    if not (series in ("nse_sectors", "member_baskets") or (isinstance(series, dict) and series
                                         and all(isinstance(k, str) and isinstance(v, str) and v.strip()
                                                 for k, v in series.items()))):
        raise ValueError(f"{label}.series must be nse_sectors, member_baskets or a mapping of group to symbol")
    return {"map": gmap, "series": series}


def config(spec):
    """The validated `inputs` block: {series, groups, ranks}."""
    block = _mapping(spec.get("inputs"), "inputs")
    unknown = set(block) - {"series", "groups", "ranks", "events"}
    if unknown:
        raise ValueError(f"unknown inputs keys: {sorted(unknown)}")
    taken = set()
    series = {}
    for alias, ticker in _mapping(block.get("series"), "inputs.series").items():
        taken.add(_name(alias, f"inputs.series.{alias}", taken))
        if not isinstance(ticker, str) or not ticker.strip():
            raise ValueError(f"inputs.series.{alias} must name a symbol")
        series[alias] = ticker.strip()
    groups = {}
    for alias, group in _mapping(block.get("groups"), "inputs.groups").items():
        taken.add(_name(alias, f"inputs.groups.{alias}", taken))
        groups[alias] = _group(group, f"inputs.groups.{alias}")
    ranks = {}
    for name, rank in _mapping(block.get("ranks"), "inputs.ranks").items():
        label = f"inputs.ranks.{name}"
        taken.add(_name(name, label, taken))
        rank = _mapping(rank, label)
        if set(rank) - {"score", "over"}:
            raise ValueError(f"{label} takes score and over")
        over = rank.get("over")
        if over is not None and over not in groups:
            raise ValueError(f"{label}.over must name an inputs.groups alias")
        ranks[name] = {"score": _score(rank.get("score"), label), "over": over}
    events = {}
    for name, source in _mapping(block.get("events"), "inputs.events").items():
        taken.add(_name(name, f"inputs.events.{name}", taken))
        if not isinstance(source, str) or not source.strip():
            raise ValueError(f"inputs.events.{name} must be nse_results or a file path")
        events[name] = source.strip()
    return {"series": series, "groups": groups, "ranks": ranks, "events": events}


def symbol_ranks(cfg):
    """The ranks over the run's symbols (read as bare columns)."""
    return {name: rank["score"] for name, rank in cfg["ranks"].items() if rank["over"] is None}


def _group_ranks(cfg, alias):
    return {name: rank["score"] for name, rank in cfg["ranks"].items() if rank["over"] == alias}


def dotted(expressions):
    """{alias: {token}} for every `alias.token` the expressions read."""
    out = {}
    for expr in expressions:
        for alias, token in _DOTTED_RE.findall(expr):
            out.setdefault(alias, set()).add(token)
    return out


def validate(spec, expressions):
    """Reject an undeclared alias or an unknown column before any fetch."""
    cfg = config(spec)
    for alias, tokens in dotted(expressions).items():
        if alias in cfg["series"]:
            allowed = set()
        elif alias in cfg["groups"]:
            allowed = {col for name in _group_ranks(cfg, alias) for col in (name, f"{name}_pct")}
        else:
            raise ValueError(f"{alias}.{sorted(tokens)[0]} reads an alias that inputs does not declare")
        bad = sorted(t for t in tokens if not _token_ok(t) and t not in allowed)
        if bad:
            raise ValueError(f"{alias}.{bad[0]} is not an OHLCV column, a ta feature or a rank over {alias}")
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
    """{key: frame of rank, pct} on each member's own sessions.

    On each date, the members with a bar and every score column finite are z-scored per
    column, the z-scores summed by weight, and ranked: 1 is the highest score, pct is the
    rank over the count ranked that day. Others are unranked (NaN) that day.
    """
    # Panel columns are positions: pandas reads tuple keys (member baskets) as MultiIndex
    # levels, and tuples of unequal length then stop naming one column each.
    panels = {column: pd.DataFrame({i: ta.feature_series(frame, column) for i, frame in enumerate(frames.values())})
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
    return {key: pd.DataFrame({"rank": rank[i], "pct": pct[i]}).reindex(frame.index)
            for i, (key, frame) in enumerate(frames.items())}


def default_series_loader(ticker, years):
    """Any series reference: an exchange symbol, basket:<name> or industry:<Industry>."""
    from finance.compute import basket
    if isinstance(ticker, tuple):
        return basket.build(list(ticker), period=f"{years}y")
    return basket.history_df(ticker, period=f"{years}y")


def default_group_map_loader(spec_map):
    """{symbol: group} for a `map` value: nse_industry, an inline mapping or a file path."""
    if isinstance(spec_map, dict):
        return {k.strip().upper(): v for k, v in spec_map.items()}, []
    if spec_map == "nse_industry":
        from finance.sources import universe
        return universe.industries("nifty500")
    from finance.deps import load_yaml
    loaded = load_yaml(spec_map)
    if not isinstance(loaded, dict):
        raise ValueError(f"{spec_map} must hold a mapping of symbol to group")
    return {str(k).strip().upper(): str(v) for k, v in loaded.items()}, []


def default_events_loader(source, symbol, years):
    """(timestamps, gaps) of one symbol's events from an `inputs.events` source."""
    if source == "nse_results":
        from finance.sources import filings
        env = filings.results_dates(symbol, years)
        return (env.get("data") or {}).get("events") or [], list(env.get("gaps") or [])
    from finance.deps import load_yaml
    loaded = load_yaml(source)
    if not isinstance(loaded, dict):
        raise ValueError(f"{source} must hold a mapping of symbol to timestamps")
    stamps = {str(k).strip().upper(): v for k, v in loaded.items()}.get(symbol, [])
    if not isinstance(stamps, list):
        raise ValueError(f"{source}: {symbol} must map to a list of timestamps")
    return [str(stamp) for stamp in stamps], [] if stamps else [f"{source}: no events for {symbol}"]


def reaction_positions(index, stamps):
    """Sorted positions in `index` of each event's reaction session; later events only."""
    out = set()
    sessions = index.normalize()
    for raw in stamps:
        stamp = pd.Timestamp(raw)
        timed = len(str(raw).strip()) > 10
        day = stamp.normalize()
        after_close = not timed or stamp.time() >= MARKET_CLOSE
        pos = sessions.searchsorted(day, side="right" if after_close else "left")
        if pos < len(index):
            out.add(int(pos))
    return sorted(out)


def event_columns(frame, stamps, name):
    """`<name>_age` (sessions since the latest reaction session, 0 on it), `<name>_ret` (that
    session's close-to-close % change) and `<name>_volx` (its volume over the prior 20
    sessions' average), carried until the next event; NaN before the first."""
    marks = pd.Series(ta.np.nan, index=frame.index)
    positions = reaction_positions(frame.index, stamps)
    marks.iloc[positions] = positions
    latest = marks.ffill()
    order = pd.Series(range(len(frame)), index=frame.index, dtype=float)
    ret = breaks.per_segment(frame, lambda part: 100.0 * part["Close"].pct_change())
    volx = breaks.per_segment(frame, lambda part: part["Volume"] / part["Volume"].shift(1).rolling(20).mean())
    on_event = marks.notna()
    events = on_event.cumsum()

    def carried(values):
        # Filled within one event only: a value a price break withholds is not the previous event's.
        return values.where(on_event).groupby(events).ffill()

    return pd.DataFrame({f"{name}_age": order - latest,
                         f"{name}_ret": carried(ret),
                         f"{name}_volx": carried(volx)},
                        index=frame.index)


def _group_series(series, membership):
    """{group: series reference}. member_baskets prices each group as an equal-weight
    basket of its own members (a tuple reference)."""
    if series == "member_baskets":
        groups = {}
        for symbol, group in membership.items():
            groups.setdefault(group, []).append(symbol)
        return {group: tuple(sorted(members)) for group, members in groups.items()}
    if series != "nse_sectors":
        return dict(series)
    from finance.sources import market
    return {industry: market.SECTOR_YF[sector] for industry, sector in market.INDUSTRY_SECTOR.items()}


def _load(loader, ticker, years, label, gaps):
    try:
        raw, source_gaps = loader(ticker, years)
    except Exception as exc:  # noqa: BLE001 — a failed input is a gap, never a crash
        raw, source_gaps = None, [str(exc)]
    name = f"basket of {len(ticker)}" if isinstance(ticker, tuple) else ticker
    gaps.extend(f"{label} ({name}): {gap}" for gap in source_gaps)
    if raw is None or not len(raw):
        gaps.append(f"{label} ({name}): no history; conditions on it never hold")
        return None
    return raw


def _empty(index, columns):
    return pd.DataFrame(index=index, columns=sorted(columns), dtype=float)


def _group_columns(alias, group_cfg, cfg, tokens, frames, years, series_loader, map_loader, gaps):
    """{symbol: alias-prefixed frame} for one group alias."""
    ranks = {name: score for name, score in _group_ranks(cfg, alias).items()
             if {name, f"{name}_pct"} & tokens}
    rank_cols = {col for name in ranks for col in (name, f"{name}_pct")}
    plain = {t for t in tokens if t not in rank_cols}
    columns = {f"{alias}.{t}" for t in tokens}
    try:
        membership, map_gaps = map_loader(group_cfg["map"])
    except Exception as exc:  # noqa: BLE001
        membership, map_gaps = {}, [str(exc)]
    gaps.extend(f"inputs.groups.{alias}.map: {gap}" for gap in map_gaps)
    by_group = _group_series(group_cfg["series"], membership)
    needed = set(by_group.values()) if ranks else {by_group[membership[s]] for s in frames
                                                   if membership.get(s) in by_group}
    loaded = {}
    for ticker in sorted(needed):
        raw = _load(series_loader, ticker, years, f"inputs.groups.{alias}", gaps)
        if raw is not None:
            loaded[ticker] = raw
    built = {ticker: _columns(raw, plain) if plain else pd.DataFrame(index=raw.index)
             for ticker, raw in loaded.items()}
    for name, score in ranks.items():
        for ticker, ranked in cross_rank(loaded, score).items():
            built[ticker][name], built[ticker][f"{name}_pct"] = ranked["rank"], ranked["pct"]
    out, ungrouped = {}, {}
    for symbol, frame in frames.items():
        group = membership.get(symbol)
        ticker = by_group.get(group)
        if ticker in built:
            out[symbol] = _prefixed(as_of(built[ticker][sorted(tokens)], frame.index), alias)
        else:
            out[symbol] = _empty(frame.index, columns)
            if ticker is None:
                ungrouped.setdefault(group or "no group", []).append(symbol)
    for group, symbols in sorted(ungrouped.items()):
        gaps.append(f"inputs.groups.{alias}: {group} has no series ({', '.join(sorted(symbols))}); "
                    "conditions on it never hold")
    return out


def build(frames, spec, expressions, years, series_loader=None, group_map_loader=None,
          events_loader=None):
    """({symbol: extra-columns frame or None}, gaps) for the symbols in `frames`.

    `frames` maps each symbol to its raw OHLCV frame. A symbol gets None when the spec
    reads no inputs. An input that cannot load leaves its columns NaN, so no condition on
    it holds, and names the gap.
    """
    cfg = validate(spec, expressions)
    wanted = dotted(expressions)
    own_ranks = symbol_ranks(cfg)
    if not wanted and not own_ranks and not cfg["events"]:
        return {symbol: None for symbol in frames}, []
    series_loader = series_loader or default_series_loader
    group_map_loader = group_map_loader or default_group_map_loader
    events_loader = events_loader or default_events_loader
    gaps, parts = [], {symbol: [] for symbol in frames}
    for alias, tokens in sorted(wanted.items()):
        if alias in cfg["groups"]:
            built = _group_columns(alias, cfg["groups"][alias], cfg, tokens, frames, years,
                                   series_loader, group_map_loader, gaps)
            for symbol in frames:
                parts[symbol].append(built[symbol])
            continue
        raw = _load(series_loader, cfg["series"][alias], years, f"inputs.series.{alias}", gaps)
        shared = _prefixed(_columns(raw, tokens), alias) if raw is not None else None
        for symbol, frame in frames.items():
            parts[symbol].append(as_of(shared, frame.index) if shared is not None
                                 else _empty(frame.index, {f"{alias}.{t}" for t in tokens}))
    for name, score in own_ranks.items():
        for symbol, ranked in (cross_rank(frames, score) if frames else {}).items():
            parts[symbol].append(ranked.rename(columns={"rank": name, "pct": f"{name}_pct"}))
    for name, source in cfg["events"].items():
        for symbol, frame in frames.items():
            try:
                stamps, event_gaps = events_loader(source, symbol, years)
            except Exception as exc:  # noqa: BLE001
                stamps, event_gaps = [], [str(exc)]
            gaps.extend(f"inputs.events.{name} {symbol}: {gap}" for gap in event_gaps)
            parts[symbol].append(event_columns(frame, stamps, name))
    return {symbol: pd.concat(p, axis=1) if p else None for symbol, p in parts.items()}, gaps
