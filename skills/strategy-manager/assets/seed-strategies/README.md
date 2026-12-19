# Seed strategy library

These are draft templates. Only `momentum-breakout-newhigh-swing` has been backtested (below); every other seed's numeric cutoffs are design choices. A seed that parses is not a seed with an edge.

Copy a seed into `finance.paths.state_dir("strategies")` and keep it `draft` until it passes validation.

## Validation by purpose

- **Trading:** most swing seeds only have coarse `compute_filters`, which do not define a retest, a reversal candle, a trendline touch or a Fibonacci impulse. Write an explicit `entry.signal` (and register any missing feature in `compute/ta.py`) before testing the idea; the engine refuses a spec without one. `range_low` and `measured_move` use the engine's lookback range, not a hand-picked candle. Backtest the final rules, with costs and out-of-sample data, before activating. A backtest of the coarse filters does not validate the strategy described.
- **Investment:** validate the Tickertape query, universe, ranking and any gates. `soic-inflection-invest` stacks three gates (RS turning, a recent gap-up on volume, an earnings breakout); expect a short or empty list on most days, and drop the technical gate before loosening the others. Active means the screen runs; it is not a buy recommendation.
- **Funds:** validate the category, scan window, AUM floor and shortlist size against `get_fund_scan`. The scan window is not the investor's holding period.

## Backtested seed

`momentum-breakout-newhigh-swing` (v3) buys a 20-day-high breakout on 1.5x volume above a rising 50-EMA and the 200-SMA, with a swing-low stop, a measured-move target and a 120-session time stop. On 35 NSE large caps over 7 years it returned +0.388R over 171 trades (PF 1.72, +0.211R after a worst-case 20% STCG), with no losing year. Its spec states the test conditions. It stays `draft` until the numeric indicator study is done and a midcap basket confirms the edge, since many configurations were tried on the large-cap basket and the fundamental and regime gates were not tested.

## What each swing seed still needs

| Seed | Idea | Must be defined before activation |
|---|---|---|
| `ema-pullback-swing` | Pullback to a rising moving average | Average period, how close counts as a touch, reversal candle, support and volume rule |
| `breakout-retest-swing` | Retest after a consolidation break | The prior breakout, retest window, pivot tolerance, and separate breakout and retest volume rules |
| `rsi-trendline-reversal-swing` | Reversal near a rising trendline | How the trendline is drawn, touch tolerance, reversal rule and the RSI band |
| `inside-bar-nr7-swing` | Expansion after a squeeze | Whether `coil_breakout` matches the intended squeeze, and the stop and target rule |
| `fibonacci-retracement-swing` | Retracement of a prior impulse | Impulse pivots that use only past bars, the retracement zone and the confirmation candle |

TradingView filters use SMAs and local filters use EMAs, so the local path is a different screen, not an exact fallback.

The Nifty 200-EMA gate is market context, not weekly confirmation for the stock. No seed has a weekly-timeframe rule yet; adding one needs completed weekly bars computed the same way live and in the backtest.
