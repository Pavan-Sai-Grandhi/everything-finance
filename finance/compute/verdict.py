"""The strongest call the lens evidence permits for a long-term investment verdict.

The portfolio-manager weighs the debate and may always call lower; it may never call above
this ceiling. Each positive call has to be earned on every requirement: a missing or
unreadable input fails it, because uncertainty is never neutrality. Rules:
`methods/verdict.md` → *The call ceiling*.
"""
from finance import spine

_SOURCE = "finance.compute.verdict"

CALLS = ("BUY", "ACCUMULATE", "HOLD", "TRIM", "AVOID", "EXIT")
HELD_STATES = ("yes", "no", "unknown")
STANCES = ("Undervalued", "Fair", "Overvalued", "unknown")
SECTOR_STORIES = ("structural_growth", "cyclical_upswing", "mature", "cyclical_downswing",
                  "structural_decline")
FINANCIALS = ("investment-grade", "watch", "avoid")
# A positive industry story lets a fairly priced, investment-grade business be accumulated.
_GROWTH_STORIES = ("structural_growth", "cyclical_upswing")
# Flagged integrity checks (of seven) that read as a pattern rather than a lapse.
FLAG_PATTERN = 3

# Rank of the most positive action each ceiling allows; lower calls are always allowed.
_RANK = {"BUY": 5, "ACCUMULATE": 4, "HOLD": 3, "AVOID": 3, "TRIM": 2, "EXIT": 1}


def _integrity(gate):
    text = str(gate or "").strip().upper()
    if text.startswith("FAIL"):
        return "FAIL"
    if text.startswith("FLAG"):
        return "FLAG"
    if text.startswith("PASS"):
        return "PASS" if text == "PASS" else "PARTIAL"
    return "UNKNOWN"


def ceiling(integrity_gate, financials_verdict, value_stance, sector_story, dcf_mos, held,
            integrity_flags=None):
    """-> {ceiling, allowed, reasons, missing}. `dcf_mos` is the method-rate margin of safety as
    a fraction; BUY needs the business cheap at the build-up's own rate, not only against a
    dear market. `integrity_flags` counts the FLAG checks; a FLAG gate without it counts as a
    pattern."""
    if held not in HELD_STATES:
        raise ValueError(f"held must be one of {HELD_STATES}")
    integrity = _integrity(integrity_gate)
    fin = financials_verdict if financials_verdict in FINANCIALS else None
    stance = value_stance if value_stance in STANCES else "unknown"
    story = sector_story if sector_story in SECTOR_STORIES else None
    mos = spine.f(dcf_mos)
    flags = spine.f(integrity_flags)
    missing = [name for name, value in (("integrity_gate", integrity != "UNKNOWN"),
                                        ("integrity_flags", integrity != "FLAG" or flags is not None),
                                        ("financials_verdict", fin), ("sector_story", story),
                                        ("value_stance", stance != "unknown"))
               if not value]
    reasons = []

    if integrity == "FAIL":
        top = "EXIT"
        reasons.append("management integrity FAIL: no position is held through it")
    elif integrity == "FLAG" and (flags is None or flags >= FLAG_PATTERN):
        top = "HOLD"
        count = "an uncounted number of" if flags is None else f"{int(flags)} of 7"
        reasons.append(f"integrity FLAG on {count} checks: a pattern, so no new capital")
    elif fin == "avoid":
        top = "HOLD"
        reasons.append("financials verdict avoid: no new capital")
    elif story == "structural_decline":
        top = "HOLD"
        reasons.append("structural_decline sector: a cheap stock in a shrinking industry stays cheap")
    elif (integrity == "PASS" and fin == "investment-grade" and stance == "Undervalued"
          and story is not None and story != "cyclical_downswing" and mos is not None and mos >= 0):
        top = "BUY"
        reasons.append("clean integrity, investment-grade financials, undervalued on the combined "
                       "read and cheap at the method rate")
    elif (integrity in ("PASS", "PARTIAL", "FLAG") and fin == "investment-grade"
          and (stance == "Undervalued" or stance == "Fair" and story in _GROWTH_STORIES)):
        top = "ACCUMULATE"
        why = ["investment-grade financials"]
        why.append("undervalued" if stance == "Undervalued" else f"fairly priced in a {story} sector")
        reasons.append(", ".join(why))
        if integrity != "PASS":
            reasons.append(f"BUY withheld: integrity is {integrity}, not a complete PASS")
        elif stance == "Undervalued" and (mos is None or mos < 0):
            reasons.append("BUY withheld: not cheap at the method rate (only against the market)")
        elif story == "cyclical_downswing":
            reasons.append("BUY withheld: the sector is in a cyclical downswing")
    else:
        top = "HOLD"
        if fin != "investment-grade":
            reasons.append(f"no buy: financials are {fin or 'unknown'}, not investment-grade")
        if stance == "Overvalued":
            reasons.append("no buy: valuation is Overvalued")
        elif stance == "unknown":
            reasons.append("no buy: valuation stance unknown")
        elif stance == "Fair" and story not in _GROWTH_STORIES:
            reasons.append("no buy: fairly priced without a growth-story sector")
        if integrity == "UNKNOWN":
            reasons.append("no buy: integrity gate unknown")

    if top == "EXIT":
        allowed = ["EXIT"] if held == "yes" else ["AVOID"] if held == "no" else ["AVOID", "EXIT"]
    else:
        allowed = [c for c in CALLS if _RANK[c] <= _RANK[top]]
        if held == "no":
            allowed = [c for c in allowed if c not in ("HOLD", "TRIM", "EXIT")]
        elif held == "yes":
            allowed = [c for c in allowed if c != "AVOID"]
    return {"ceiling": top, "allowed": allowed, "reasons": reasons, "missing": missing}


def bound(integrity_gate, financials_verdict, value_stance, sector_story, dcf_mos, held,
          integrity_flags=None, call=None):
    """The ceiling as an envelope; with `call`, also whether that call is within it."""
    try:
        data = ceiling(integrity_gate, financials_verdict, value_stance, sector_story, dcf_mos, held,
                       integrity_flags)
    except ValueError as exc:
        return spine.envelope(False, _SOURCE, {}, [f"call ceiling rejected: {exc}"])
    gaps = [f"{name} missing or unreadable: treated as not met" for name in data["missing"]]
    if call is not None:
        data["call"] = call
        data["call_ok"] = call in data["allowed"]
        if not data["call_ok"]:
            gaps.append(f"call {call} is outside the allowed calls {data['allowed']}")
    return spine.envelope(True, _SOURCE, data, gaps)
