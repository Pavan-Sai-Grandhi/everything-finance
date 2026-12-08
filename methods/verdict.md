# From lenses to a verdict

**Consumers:** deep-analysis, the debate agents (debate-researcher, contest-researcher) and the
portfolio-manager. **Sources, in priority order:** `varsity-fa`,
`damodaran`, `moneypurse`, `plugin`.

This file owns what belongs to no single lens: how the lenses combine into one call, and how the
debate runs. Each lens's own method lives in its topic file.

## What each lens decides

| Lens | The question it answers | Method |
|---|---|---|
| Financials | Do the numbers hold up, and what is this business? | `fundamentals.md` |
| Valuation | What is it worth, and what does today's price assume? | `valuation.md` |
| Management | Can the people running it be trusted with either? | `management.md` |
| News | What is being said, and does a filing stand behind it? | `news.md` |
| Sector | Will the industry be bigger and as profitable in five years, and does the stock swim with it? | `sectors/framework.md` and the sector file |

A lens that could not run is uncertainty, never neutrality: name it in the gaps and price it as risk.

The chart is not a lens of a long-term verdict. Where the price sits in its own structure says
nothing about what the business will earn over years, and a nearby swing low makes a poor test of a
thesis. Entry timing is the separate `technical-analysis` skill; it never changes the call.

## Combining the lenses [plugin]

- **Integrity is a gate, not a weight.** A management integrity FAIL makes the call AVOID whatever
  the numbers, the chart or the valuation say. FLAG is a concern short of disqualifying, and
  "PASS (partial, k of 7)" is uncertainty; neither is a clean pass.
- **The valuation stance is computed, then carried unchanged.** `reconcile_valuation` combines the
  DCF and the multiples by DCF confidence [damodaran] (`methods/valuation.md` → *Reconcile and
  grade confidence*). `dcf_mos_market`, at the Indian market's own implied return, carries the
  stance; `dcf_mos`, at the build-up's rate, is the absolute read, and BUY needs it non-negative
  too. Their difference is how dear the market is, a sizing input.
- **The sector's growth story bounds the call; its relative strength times it.**
  `structural_decline` caps the call at HOLD for a holder and AVOID for a new buyer, however cheap
  the stock: a cheap stock in a shrinking industry usually stays cheap. `structural_growth` with
  weak relative strength is a timing question for size and entry, not a reason to reject.
- **Agreement across independent lenses is the strongest signal**, in either direction. A number
  is corroborated only when another leg reports the same metric from an independent source: the
  same metric, not similar digits, and not the same article read by two legs.
- **Valuation is a fifth to a third of the decision** [moneypurse:aDxVzunmnxg@01:27]. The
  business, its industry, its financials and its management carry the rest; a call whose only
  driver is valuation says so and caps conviction at med.
- **Market context governs sizing only.** `risk_off` or a wide volatility band tightens the
  allocation cap and the risk per trade; it never changes the call.

## The call [plugin]

The action is one of BUY, ACCUMULATE, HOLD, TRIM, AVOID, EXIT, with conviction low, med or high.

- **It names the action.** HOLD sells no share unless the thesis breaks. A plan that sells any
  shares as the base case, now or on a bounce or breakdown short of invalidation, is TRIM,
  however small the sale. EXIT sells everything.
- **For a holder the question is hold, trim or exit**, not whether to enter. Give that call with
  the quantity reasoning and what would take the rest off. An unknown holding status means the
  guidance is entry-framed; say why. Never infer a holding from the report's tone.
- **The call rests on the thesis, not the position.** Position size, an unrealized loss or gain,
  tax and "selling at the low" set the quantity and the trigger levels; they never move the call.
- **What the business is worth and what to do are separate.** An "overvalued but held, chart
  intact" HOLD is a different object from a "we could not see enough" HOLD.
- **Disagreement is the product.** If both sides still sound right after the debate, the call is
  usually HOLD or AVOID with the controlling uncertainty named, not a split-the-difference
  ACCUMULATE. The reverse failure is a HOLD that rests on comfort: when the business evidence,
  valuation and the debate's landing point agree, the call follows them.
- **Conviction caps size**: a low-conviction BUY is a starter allocation only.
- Every BUY or ACCUMULATE carries an **entry zone** (the price range over which the valuation
  stance holds, from the valuation leg's grid), an **allocation cap** as % of the portfolio, and
  how to build it: ACCUMULATE in tranches across results, a low-conviction BUY as a starter. A
  long-term holding has no stop or target; it is sold when its thesis breaks.
- Every call carries its **invalidation** as a checkable business event: a margin, cash-flow,
  debt, order-book or governance condition at a named filing. A price level may be a **review
  trigger**, never the invalidation. Every call also carries its **review trigger**, normally the
  next results.

## The call ceiling [plugin]

`bound_call` (`finance/compute/verdict.py`) turns the legs into the strongest call they permit, and
the verdict may not exceed it. Each positive call is earned on every requirement, and a missing or
unreadable input fails it:

- **BUY**: integrity a complete PASS, financials investment-grade, valuation Undervalued, cheap at
  the method rate as well (`dcf_mos` ≥ 0), and a sector not in decline or a cyclical downswing.
- **ACCUMULATE**: integrity PASS, partial PASS, or FLAG on at most two of the seven checks;
  financials investment-grade; valuation
  Undervalued, or Fair in a `structural_growth` or `cyclical_upswing` sector.
- Otherwise no new capital: HOLD for a holder, AVOID for anyone else. Three or more flagged checks
  are a pattern, not a lapse, and allow no new capital however good the rest looks
  (`methods/management.md`: a pattern disqualifies even when no single number looks extreme).
  Integrity FAIL leaves only EXIT or AVOID.

The ceiling is a bound, not a target. The debate, conviction and the controlling uncertainty may
put the call anywhere below it, and reaching the ceiling still needs the debate to land there.

## The prior call [plugin]

On a re-run, grade the prior verdict before making a new one: did its invalidation or its weakest
load-bearing input resolve at the filing it named, and which way. A broken thesis is reported as
broken; it is not repaired by moving its trigger. A thesis that held is evidence for conviction, a
price move alone is not evidence either way.

## The debate [plugin]

The verdict-relevant axes are `valuation`, `growth_durability`, `balance_sheet_risk` and
`governance`.

- **Round 1**: each side makes its three strongest arguments, every one tied to a specific figure,
  level or citation in a leg report, plus what would change its mind. No outside facts and no
  generic narrative ("the sector is exciting", "markets are risky").
- **A later round is a turn, not a restatement.** Given the other side's previous round and the
  round's directive, a side either adds new load-bearing evidence, concedes explicitly, or
  reports `new_evidence: false`, which is an honest, debate-ending answer.
  - **cross-examine**: the sides argued different axes and neither case has been tested. Answer
    the opponent's axis directly and on its own terms before returning to your own.
  - **rebut**: both are on the same axis. Attack the evidence under the opposing claim: the
    source, the period, the basis, the arithmetic.
- **What ends a debate** is a concession, both sides restating one claim, no new evidence from
  either side after round 1, or round 3 (`decide_debate_round` applies this). Never
  non-engagement: arguments that never met have not survived scrutiny, and that caps conviction.
- **Missing evidence is uncertainty**, which either side may cite; it is not proof of
  concealment, and it weakens any argument that leans on it.
- **A concession is not a proof.** Before a conceded point decides the verdict, re-derive it from
  the leg report it cites; a forked agent arguing an assigned side conceding shows the argument
  was persuasive, not that the number is right.
- Weigh the debate by where it landed: the strongest surviving points after rebuttal, not the
  opening ones.

Side-specific weights: valuation alone is a weak lead bear argument unless extreme (a
low-confidence, terminal-heavy DCF is itself a bear point), so pair it with a deterioration. A
management integrity FAIL is near-fatal to a bull case: engage it or concede, never wave it away.
