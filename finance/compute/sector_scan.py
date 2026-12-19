"""Sector screener — the single definition of sector relative strength.

The invest·sectors screener: rank the sector series by the sector spec's metric
(RS-vs-Nifty windowed + classified by default) and take the top N. The series are the NSE
sectoral indices (`sources/market.py::SECTOR_YF`) by default; a spec's `universe` adds saved
baskets and NSE-industry baskets (`compute/basket.py`). The code definition of sector
relative strength, on the shared primitive in `compute/relative_strength.py`, so a
sector's RS and a stock's RS agree.

Every RS row also carries the price-based sector-peak read `methods/sectors/framework.md`
sets: its Weinstein stage, its extension above the 150-day EMA, and `peak_flags` naming
`parabolic` (extension above PARABOLIC_EXT_PCT) and `stage4` (stage 4 with lower highs).

    universe:
      indices: nse_sectors        # nse_sectors (default) | none
      baskets: [cdmo, cables]     # saved baskets (state/baskets/<name>.yml), or all
      industries: true            # every NSE industry of the Nifty 500 as a basket

The shortlist is written to file; the response carries the spine envelope.

Reached through: run_sector_screen.
"""
from __future__ import annotations

import json
import os
from datetime import date

from finance import paths, spine
from finance.compute import relative_strength as rs
from finance.spine import envelope as _envelope

NIFTY = "^NSEI"

# Default sector spec — makes `discover sectors` work out of the box.
DEFAULT_SPEC = {
    "name": "sector-rs-rotation",
    "purpose": "investment",
    "asset": "sectors",
    "screening": {"metric": "rs_vs_nifty"},
    "ranking": {"top_n": 3},
}

KNOWN_METRICS = ("rs_vs_nifty", "index_valuation_percentile")
PARABOLIC_EXT_PCT = 70.0
PEAK_TOKENS = ("stage150", "ext150", "lh63")

# Ranking order for the RS classes — Improving (early rotation) is the actionable class,
# then Leading; Weakening and Lagging trail. Within a class, higher 1M then 3M RS wins.
_CLASS_ORDER = {"Improving": 0, "Leading": 1, "Weakening": 2, "Lagging": 3,
                "unclassified": 4}


def _spine_closes(ticker, fresh=False):
    from finance.compute import basket
    if not basket.is_basket(ticker):
        from finance.sources import prices
        return prices.close_history(ticker, period="1y", fresh=fresh)
    frame, gaps = basket.history_df(ticker, period="1y", fresh=fresh)
    if frame is None:
        return {"closes": [], "dates": [], "gaps": gaps}
    return {"closes": [float(c) for c in frame["Close"]],
            "dates": [d.date().isoformat() for d in frame.index], "gaps": gaps}


def universe_series(spec):
    """[(name, series reference, kind)] the spec's `universe` names, and gaps."""
    from finance.compute import basket
    from finance.sources import market
    block = spec.get("universe") or {}
    if not isinstance(block, dict) or set(block) - {"indices", "baskets", "industries"}:
        raise ValueError("sector universe takes indices, baskets and industries")
    indices, baskets, industries = block.get("indices", "nse_sectors"), block.get("baskets") or [], block.get("industries", False)
    if indices not in ("nse_sectors", "none") or not isinstance(industries, bool):
        raise ValueError("universe.indices is nse_sectors or none; universe.industries is true or false")
    if baskets != "all" and (not isinstance(baskets, list) or any(not isinstance(b, str) for b in baskets)):
        raise ValueError("universe.baskets is a list of saved basket names, or all")
    out, gaps = [], []
    if indices == "nse_sectors":
        out += [(name, ticker, "index") for name, ticker in market.SECTOR_YF.items()]
    for name in basket.list_definitions() if baskets == "all" else baskets:
        basket.definition_path(name)
        out.append((name, f"basket:{name}", "basket"))
    if industries:
        from finance.sources import universe
        mapping, map_gaps = universe.industries("nifty500")
        gaps += map_gaps
        out += [(industry, f"industry:{industry}", "industry") for industry in sorted(set(mapping.values()))]
    if not out:
        raise ValueError("the sector universe is empty")
    return out, gaps


def peak_read(closes):
    """{stage, ext150_pct, peak_flags} from a close series (a close-only frame)."""
    from finance.compute import ta
    frame = ta.pd.DataFrame({"Close": closes, "High": closes, "Low": closes}, dtype=float)
    last = ta.materialize(frame, PEAK_TOKENS).iloc[-1]
    stage, ext = spine.f(last["stage150"]), spine.f(last["ext150"])
    lower = last["lh63"] is True or last["lh63"] == 1
    flags = []
    if ext is not None and ext > PARABOLIC_EXT_PCT:
        flags.append("parabolic")
    if stage == 4 and lower:
        flags.append("stage4")
    return {"stage": int(stage) if stage is not None else None,
            "ext150_pct": round(ext, 1) if ext is not None else None, "peak_flags": flags}


def _rs_scan(n, fresh, closes_fn, series=None):
    from finance.sources import market
    series = series or [(name, ticker, "index") for name, ticker in market.SECTOR_YF.items()]
    benchmark = rs.load_history(closes_fn, NIFTY, fresh)
    bench = benchmark["closes"]
    rows, gaps = [], [f"Nifty: {gap}" for gap in benchmark["gaps"]]
    if len(bench) < 127:
        gaps.append("Nifty history too short to compute sector RS")
        return [], gaps
    for name, ticker, kind in series:
        history = rs.load_history(closes_fn, ticker, fresh)
        closes = history["closes"]
        gaps.extend(f"{name}: {gap}" for gap in history["gaps"])
        if history["dates"] and history["dates"][-127:] != benchmark["dates"][-127:]:
            gaps.append(f"{name}: sector and benchmark sessions differ, excluded")
            continue
        if len(closes) < 127:
            gaps.append(f"{name} ({ticker}): <6M history, excluded")
            continue
        windows = rs.rs_vs_benchmark(closes, bench)
        rows.append({
            "sector": name, "ticker": ticker, "kind": kind,
            "price_as_of": history["dates"][-1] if history["dates"] else None,
            "rs_vs_nifty": windows,
            "rs_class": rs.classify(windows["1m"], windows["3m"]),
            "returns": rs.window_returns(closes),
            **peak_read(closes),
        })
    rows.sort(key=lambda r: (_CLASS_ORDER[r["rs_class"]],
                             -(r["rs_vs_nifty"]["1m"] if r["rs_vs_nifty"]["1m"] is not None else -1e9),
                             -(r["rs_vs_nifty"]["3m"] if r["rs_vs_nifty"]["3m"] is not None else -1e9)))
    return [{"rank": i + 1, **r} for i, r in enumerate(rows[:n])], gaps


def _valuation_scan(n, fresh):
    """Rank the sectoral indices by cheapness — the lower the P/E percentile, the better."""
    from finance.sources import market
    rows, gaps = [], []
    for name in market.SECTOR_INDICES:
        try:
            env = market.valuation_percentiles(name, fresh=fresh)
            gaps.extend(f"{name}: {gap}" for gap in env.get("gaps", []))
            pe = (env.get("data") or {}).get("pe") or {}
            percentile, current = spine.f(pe.get("percentile")), spine.f(pe.get("current"))
            valid = env.get("ok") is True and percentile is not None and 0 <= percentile <= 100 and current is not None and current > 0
        except Exception:  # one unavailable sector must not abort the remaining sources
            valid = False
        if not valid:
            gaps.append(f"{name}: no valuation percentile")
            continue
        rows.append({"sector": name, "pe": current,
                     "pe_percentile": percentile})
    rows.sort(key=lambda r: r["pe_percentile"])
    return [{"rank": i + 1, **r} for i, r in enumerate(rows[:n])], gaps


def scan(spec=None, top=None, fresh=False, closes_fn=None):
    """The sectoral-index universe → the spec's screening metric → ranked top N."""
    spec = DEFAULT_SPEC if spec is None else spec
    invalid = []
    try:
        if not isinstance(spec, dict) or any(spec.get(key) is not None and not isinstance(spec[key], dict) for key in ("screening", "ranking")):
            raise ValueError("sector spec and its blocks must be mappings")
        metric = (spec.get("screening") or {}).get("metric", "rs_vs_nifty")
        n = top if top is not None else (spec.get("ranking") or {}).get("top_n", 3)
        if type(n) is not int or n <= 0:
            raise ValueError("sector shortlist limit must be a positive integer")
        series, universe_gaps = universe_series(spec)
    except ValueError as exc:
        invalid = [str(exc)]
        spec, metric, n, series, universe_gaps = {}, None, 0, [], []
    closes_fn = closes_fn or _spine_closes

    if invalid:
        shortlist, gaps = [], invalid
    elif metric == "rs_vs_nifty":
        shortlist, gaps = _rs_scan(n, fresh, closes_fn, series)
        gaps = universe_gaps + gaps
    elif metric == "index_valuation_percentile":
        shortlist, gaps = _valuation_scan(n, fresh)
        skipped = [name for name, _, kind in series if kind != "index"]
        if skipped:
            gaps.append(f"no valuation history for baskets, left out: {', '.join(skipped)}")
    else:
        shortlist, gaps = [], [f"sector metric {metric!r} not one of {KNOWN_METRICS}"]

    dates = {row.get("price_as_of") for row in shortlist}
    return {
        "as_of": next(iter(dates)) if len(dates) == 1 else None,
        "generated_on": date.today().isoformat(),
        "purpose": "investment",
        "spec": spec.get("name"),
        "metric": metric,
        "ranking_rule": ("Improving > Leading > Weakening > Lagging, then higher 1M then "
                         "3M RS" if metric == "rs_vs_nifty" else "cheapest P/E percentile first"),
        "shortlist": shortlist,
        "gaps": gaps,
    }


def default_out_path():
    return os.path.join(paths.report_dir("discover"), "sector-scan.json")


def report(spec=None, top=None, fresh=False, out=None, **kw):
    """`scan()` in the spine envelope, shortlist persisted as JSON."""
    result = scan(spec, top=top, fresh=fresh, **kw)
    gaps = list(result.get("gaps") or [])
    path = None
    try:
        target = os.fspath(out or default_out_path())
        os.makedirs(os.path.dirname(os.path.abspath(target)), exist_ok=True)
        prefix = target[:-5] if target.endswith(".json") else target
        path = spine.publish_evidence(prefix, ".json", lambda fh:
            json.dump(result, fh, indent=2, ensure_ascii=False, sort_keys=True, allow_nan=False))
    except (OSError, ValueError, TypeError) as exc:
        gaps.append(f"could not persist sector evidence ({type(exc).__name__})")
    data = {k: v for k, v in result.items() if k != "gaps"}
    data["report_path"] = path
    return _envelope(bool(result["shortlist"]), "finance.compute.sector_scan", data, gaps)
