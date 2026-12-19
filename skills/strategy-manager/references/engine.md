# How `run_backtest` trades a spec

The engine is **strategy-agnostic**: entry, stop, target, time-stop and sizing all come from the
spec. **Backtesting.py** runs the simulation, `finance/compute/strategy.py` turns the spec into
entry/stop/target/size — the *same* module discover's live screen uses, so a stock cannot pass
the live screen on logic the backtest computes differently — and **TA-Lib** (via
`finance/compute/ta.py`) computes the indicators (EMA is SMA-seeded, ATR is Wilder).

```
run_backtest(spec="artifacts/state/strategies/ema-pullback-swing.yml",
             symbols="RELIANCE,TCS,HDFCBANK", years=5, capital=500000)
```

- **spec** — an `artifacts/state/strategies/<name>.yml` or a seed under `assets/seed-strategies/`. The engine reads `entry.signal` (the machine-readable trigger — required; without it the spec is refused before any fetch), `exit.{stop,target,min_rrr,time_stop_sessions}`, and `sizing.risk_per_trade_pct`.
- **symbols** — a comma-separated list, or `"largecap20"` for the built-in basket. `years` defaults to 5; `capital` and `risk_pct` (which overrides the spec's `sizing.risk_per_trade_pct`) size the book; `out` defaults to `paths.backtest_dir(spec, date)`.
- **entry** — next-bar open after `entry.signal` fires; one position at a time per symbol. A signal on the last bar does not fill. Positions still open at the end are counted in `open_trades_at_end` and included in `total_account_pnl`, but not in expectancy or `total_pnl`.
- **stop** — from `exit.stop` (`recent_swing_low` | `ema50_minus_2atr` | `range_low`), floored at the wider of 0.5×ATR14 and 1% of price. A stop wider than 15%, a malformed stop, or a warm-up bar with no ATR14 is skipped, as in the live screen.
- **inputs** — `inputs.series` maps an alias to any yfinance symbol (an index, a sector index, another stock); any expression reads `<alias>.<column>`, with the column computed on that series' own history (`mkt.Close > mkt.sma200` is a market regime filter). Joined as-of, so a bar never sees a later input bar; an input bar older than 7 days counts as missing. An input that fails to load blocks every condition on it and is named in `data_gaps`.
- **groups** — `inputs.groups.<alias>` gives each symbol its group's series: `map` is `nse_industry` (the Nifty 500 constituent CSV's Industry column), an inline `{SYMBOL: group}` or a YAML/JSON file; `series` is `nse_sectors` (NSE industry to the sector index tracking it) or `{group: yfinance symbol}`. Expressions read `<alias>.<column>`. `nse_sectors` covers Financial Services, IT, Healthcare (Nifty Pharma), Auto, FMCG, Metals, Realty, Oil & Gas and Power (Nifty Energy); a stock in any other industry has no sector series, never passes a condition on it, and is named in `data_gaps`. The map is today's constituent list, not a dated history.
- **events** — `inputs.events.<name>` is `nse_results` (results filings from NSE's announcement archive, timestamped) or a YAML/JSON file of `{SYMBOL: [timestamps]}`. The reaction session is the event's own session if it was filed before the 15:30 IST close, otherwise the next session; a bare date counts as after the close. Expressions read `<name>_age` (sessions since the reaction session, 0 on it), `<name>_ret` (its close-to-close % change) and `<name>_volx` (its volume over the prior 20 sessions' average), carried until the next event. An earnings-drift entry is `results_age <= 3`, `results_ret > 4`, `results_volx > 2`, with `exit.time_stop_sessions: 60`. `nse_results` misses a quarter filed only as a bare "Outcome of Board Meeting" and says so in `data_gaps` when a symbol has fewer than four results a year.
- **ranks** — `inputs.ranks.<name>.score` lists `{column, weight}` pairs of `ta` columns. Each day the engine z-scores each column across the symbols in the run that have a bar and every column, sums by weight, and ranks: `<name>` is 1 for the best, `<name>_pct` is the rank over the count ranked that day. `mom_pct <= 0.2` keeps the top fifth. Ranks compare only the symbols you pass. With `over: <group alias>` the rank runs across every series in that group's `series` map instead and reads as `<alias>.<name>`: ranking sector indices by `roc126` and keeping `sector.srs_pct <= 0.34` is the top third on 6-month strength (the same order as relative strength against Nifty on the same day).
- **rotation** — a `rotation: {rank, every, top_k, benchmark}` block switches to one portfolio, simulated by `finance/compute/rotation.py`. Every `every` sessions, at the close, the `top_k` best-ranked symbols whose `entry.signal` holds (optional in rotation) become the book; at the next open, what left is sold and every target is reset to an equal share of equity, in whole shares, with commission per side. Empty slots stay in cash. There is no stop, target or R-multiple, so the summary reports CAGR, drawdown, volatility, calendar-year returns, closed-position win rate and return, and the `benchmark` series' own curve, all measured from the first ranked session so indicator warm-up does not count as idle cash. The expectancy gate in R does not apply; compare the book with its benchmark. Rotation is backtest-only: the live screen refuses it, because a live entry needs a stop and a target.
- **target** — from `exit.target`: `measured_move` uses the prior 20-bar range; `min_rrr` sets the target at the minimum reward:risk; `trailing`, `signal` and `none` have no fixed target. Entries below `min_rrr` are not taken.
- **exit** — stop / target intrabar (stop wins ties), else `exit.time_stop_sessions` time stop. An open that gaps through the stop or target fills at the open and is still labelled SL or TARGET. Commission ~0.25% round trip, charged per side.
- **output** — `summary_path` (JSON summary), `trades_path` (trades) and `equity_path` (daily equity per symbol); the names include a content hash, so use the returned paths. R is measured from the actual fill to the original stop, even after a trailing stop moves. You write the markdown report from these files.

## What a backtest does not test (state it in every report)

- The strategy's **fundamental screen** (the engine does not load dated fundamental screening inputs)
- Discretionary S/R zone quality and candlestick pattern reading (only mechanical triggers are coded)
- Liquidity/impact for position sizes beyond retail scale

**Resuming a crashed run:** reuse a `summary_path` the tool returned, after checking that its spec, parameters, symbols and dates match the run you want. A file that merely exists is not proof the run finished.
