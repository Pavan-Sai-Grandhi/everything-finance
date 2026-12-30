"""Synthetic indices: a named basket of stocks priced as one series.

A basket is reached by a series reference wherever a symbol is accepted (spec inputs, the
sector screen, `get_technicals`):

    basket:<name>        the members listed in state/baskets/<name>.yml
    industry:<Industry>  the Nifty 500 constituents of that NSE industry, as the
                         constituent CSV names it ("industry:Capital Goods")

Any other reference is an exchange symbol and goes to `prices.history_df`.

The index is equal-weight, rebalanced daily: each session's change is the mean of the
members' close-to-close changes, so it uses no information after that session. Open, high and
low are the members' mean ratios to their prior close, applied to the prior index level; volume
is the members' traded value. A member's move into a price break (`breaks.py`) is left out of
that session's mean. A session with fewer than MIN_MEMBERS priced members is left out.
Cap weighting would need each member's dated share count, which no source serves, so the
basket does not offer it. Members are today's list, so a basket carries survivorship bias.

state/baskets/<name>.yml:

    name: cdmo
    description: Indian CDMO and CRAMS companies   # optional
    members: [DIVISLAB, SYNGENE, ...]
"""
from __future__ import annotations

import os
import re

from finance import breaks
from finance import paths
from finance.compute import ta

pd = ta.pd

MIN_MEMBERS = 3
BASE_LEVEL = 100.0
_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def is_basket(ref):
    return isinstance(ref, str) and ref.split(":", 1)[0] in ("basket", "industry") and ":" in ref


def definition_path(name):
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise ValueError(f"basket name {name!r} must be lower-case letters, digits, - or _")
    return os.path.join(paths.state_dir("baskets", create=False), f"{name}.yml")


def load_definition(name):
    """The validated basket file: {name, description, members}."""
    from finance.deps import load_yaml
    path = definition_path(name)
    if not os.path.exists(path):
        raise ValueError(f"no basket {name!r}: write {path}")
    doc = load_yaml(path)
    members = doc.get("members") if isinstance(doc, dict) else None
    if not isinstance(members, list) or any(not isinstance(m, str) or not m.strip() for m in members):
        raise ValueError(f"basket {name!r} needs a members list of NSE symbols")
    members = sorted({m.strip().upper() for m in members})
    if len(members) < MIN_MEMBERS:
        raise ValueError(f"basket {name!r} needs at least {MIN_MEMBERS} members")
    return {"name": name, "description": doc.get("description"), "members": members}


def list_definitions():
    """Names of the saved baskets."""
    folder = paths.state_dir("baskets", create=False)
    if not os.path.isdir(folder):
        return []
    return sorted(f[:-4] for f in os.listdir(folder) if f.endswith(".yml"))


def industry_members(industry, index="nifty500"):
    """(members, gaps) of one NSE industry in a named index."""
    from finance.sources import universe
    mapping, gaps = universe.industries(index)
    return sorted(s for s, ind in mapping.items() if ind == industry), gaps


def members_of(ref):
    """(members, gaps) for a basket reference."""
    kind, name = ref.split(":", 1)
    if kind == "basket":
        return load_definition(name.strip())["members"], []
    return industry_members(name.strip())


def default_member_loader(symbol, period):
    from finance.sources import prices
    return prices.history_df(symbol, period=period, adjusted=True)


def build(members, period="1y", loader=None):
    """(equal-weight OHLCV frame, gaps) for a list of member symbols."""
    loader = loader or default_member_loader
    frames, gaps = {}, []
    for symbol in members:
        try:
            frame, member_gaps = loader(symbol, period)
        except Exception as exc:  # noqa: BLE001 — a member with no data is a gap
            frame, member_gaps = None, [str(exc)]
        gaps.extend(f"{symbol}: {gap}" for gap in member_gaps)
        if frame is None or not len(frame):
            gaps.append(f"{symbol}: no price history, left out of the basket")
            continue
        frames[symbol] = frame
    if len(frames) < MIN_MEMBERS:
        return None, gaps + [f"basket: {len(frames)} members priced, fewer than {MIN_MEMBERS}"]
    panel = {col: pd.DataFrame({s: f[col] for s, f in frames.items()}) for col in ("Open", "High", "Low", "Close", "Volume")}
    prior = panel["Close"].shift(1)
    broken = pd.DataFrame({s: f.get(breaks.COLUMN, pd.Series(False, index=f.index))
                           for s, f in frames.items()}).eq(True)
    ratios = {col: (panel[col] / prior).mask(broken) for col in ("Open", "High", "Low", "Close")}
    counted = ratios["Close"].notna().sum(axis=1)
    keep = counted >= MIN_MEMBERS
    mean = {col: ratios[col].where(ratios["Close"].notna()).mean(axis=1)[keep] for col in ratios}
    level = BASE_LEVEL * mean["Close"].cumprod()
    before = level.shift(1).fillna(BASE_LEVEL)
    out = pd.DataFrame({"Open": before * mean["Open"], "High": before * mean["High"],
                        "Low": before * mean["Low"], "Close": level,
                        "Volume": (panel["Volume"] * panel["Close"]).sum(axis=1, min_count=1)[keep]})
    out["High"] = out[["Open", "High", "Close"]].max(axis=1)
    out["Low"] = out[["Open", "Low", "Close"]].min(axis=1)
    thin = int((~keep).sum()) - 1
    if thin > 0:
        gaps.append(f"basket: {thin} sessions had fewer than {MIN_MEMBERS} priced members and are left out")
    return out, gaps


def history_df(ref, period="1y", fresh=False, loader=None):
    """(OHLCV frame or None, gaps) for any series reference: a basket or an exchange symbol."""
    if not is_basket(ref):
        from finance.sources import prices
        return prices.history_df(ref, period=period, adjusted=True, fresh=fresh)
    try:
        members, gaps = members_of(ref)
    except ValueError as exc:
        return None, [f"{ref}: {exc}"]
    if not members:
        return None, gaps + [f"{ref}: no members"]
    frame, build_gaps = build(members, period, loader)
    return frame, gaps + [f"{ref} {gap}" for gap in build_gaps]
