# Leaderboard Overtake + Gap

The engine watches Nifty 50 stocks for a change of leader at either end of the intraday percentage-change ranking. **The overtake selects the stock. The gap selects the option side.** A stock can become the strongest performer while still trading below yesterday’s close. In that case the gap rule selects a put.

> **Checked-in state.** The [strategy configuration](../Backend/source/strategy_configs.json) enables the leaderboard as a data service. The `leaderboard_overtake` strategy is disabled and set to paper. Only `nd_threshold` is enabled, also in paper mode. The rules below describe the overtake profile when enabled. Its direction, strike, size and exit settings take precedence over the legacy global sections.

## Session clock

These are the normal IST times in the [system configuration](../Backend/source/system_configs.json). The [daily scheduler](../Backend/services/daily_scheduler.py) uses the trading calendar and can take the open and close from Upstox. Snapshot times and strategy cutoffs have their own settings.

| IST | Action |
| --- | --- |
| 08:00 | [Phase 1](../Backend/modules/utils/premarket_checks.py) authenticates, checks the trading day, loads the constituent list and instrument master, builds maps and checks API access. A critical failure blocks the session. |
| 08:45 | [Phase 2](../Backend/services/orchestrator.py) starts 30 minutes before the open. It restores session state, starts the feed and launches the ranking, signal, position and snapshot workers. |
| 08:55 and 09:09 | The [snapshot service](../Backend/services/snapshot_service.py) captures pre-market and settlement views. The latter stores option premiums and the largest and smallest stock changes for optional filters. A late restart can capture settlement data during market hours. |
| 09:15 | Market gates open. The opening snapshot waits for post-open trade times and positive opening prices across the stocks, up to 60 seconds. Ranking can run before the snapshot is ready. |
| 15:26 | The entry filter rejects new overtake evaluations with 120 seconds or less remaining until square-off. |
| 15:28 | Per-position EOD exits and a separate daily square-off pass become due. |
| 15:30 onward | Normal close at 15:30, EOD snapshot scheduled at 15:30:15 and automatic session shutdown at 15:45. |

## 1. Rank the field and detect a change

The [feed processor](../Backend/modules/data_management/websocket_data.py) stores `change_pct = round(100 × (LTP − previous_close) / previous_close, 2)` when the stock’s previous close is positive. LTP means last traded price.

1. The [ranker](../Backend/modules/data_management/leaderboard.py) checks market activity and the global leaderboard switch. It skips nonpositive LTPs, zero volume and absolute moves of at least 20% when a positive previous close is available. Missing previous close alone does not exclude a row.
2. Fewer than 30 valid stocks leaves the prior board in place. Otherwise all valid rows are stably sorted by stored percentage change, descending. Equal changes keep input order. Reversing the full list produces the losers, including the reverse tie order. Neither end requires a particular sign.
3. The [overtake tracker](../Backend/modules/data_management/overtake_tracker.py) compares each end with its own previous ranking. Both lists must exist, the leader must change and the new leader must previously have held rank 2 or lower on that list. First observations, unchanged leaders and newly visible names produce no event.
4. Each qualifying change creates a pending event with the old rank, previous leader, category, price and detection time. The [signal generator](../Backend/modules/strategy/signal_generator.py) consumes pending events when trading is active and both switches are on. Ranking and signal loops each sleep 50 ms between cycles by default.

A pause stops signal generation while ranking continues. Pending events can survive a pause. Evaluation checks the event’s recorded rank and reads current prices without rechecking who leads now. The separate bootstrap strategy can act on initial leaders without a rank change.

## 2. Evaluate the event and choose a side

[Entry filters](../Backend/modules/strategy/entry_filters.py) stop at the first rejection. The table follows execution order.

| Gate | Overtake profile |
| --- | --- |
| Time and validity | Require more than 120 seconds until square-off, a positive stock LTP and event rank 1. |
| Churn | Reject an immediate A → B → A reversal within one category. The tracker records even rejected reversals. Symbol and unordered-pair cooldowns are both zero seconds. |
| Minimum move | Disabled. If enabled, compare the absolute stock move with a fixed threshold or the corresponding absolute settlement leader move. Missing settlement data falls back to 0.5%. |
| Gap direction | Compute the current signed stock move from previous close. Apply the side rule below. |
| Flow agreement | Net delta, velocity and acceleration checks are disabled. When enabled, each requires a positive reading for calls, negative for puts and its configured minimum magnitude. |
| Contract | Resolve a strike, require a positive option LTP and an instrument key. The optional premium range of ₹40–₹450 is disabled. |
| Quote sanity | The [stale-tick guard](../Backend/modules/strategy/strategy_utils.py) is disabled, so positive option LTP suffices here. Enabling it adds trade-age, two-sided book, spread and LTP consistency checks. |

[Gap direction](../Backend/modules/strategy/direction_logic.py) uses the **current stock LTP**, even later in the session. It computes the unrounded percentage move relative to the previous close. A positive move at or above the threshold buys a call (CE). A negative move of at least that magnitude buys a put (PE). The threshold is 0%. A flat, sub-threshold or unavailable gap falls back to CE for the gainer and PE for the loser. This branch falls back even with `allow_neutral: false`.

## 3. Select a strike and price the order

The [instrument map](../Backend/modules/data_management/instruments_manager.py) uses the nearest unexpired chain per stock. The default band is eight estimated strike steps either side of the initial ATM. The initial spot source is stock LTP, then previous close, then the median strike. Dynamic subscription is disabled.

At evaluation, [strike selection](../Backend/modules/strategy/instrument_selection.py) sorts the available strikes for the chosen side. The nearest to current stock LTP is ATM, with ties going to the lower strike. Offsets count list positions.

| Reference | Call | Put |
| --- | --- | --- |
| ATM | Move up by the offset | Move down by the offset |
| ITM | Move down by 1 + offset | Move up by 1 + offset |
| OTM | Move up by 1 + offset | Move down by 1 + offset |

Out-of-range indices fall back to ATM. **This profile uses ITM with offset 1**, two steps from ATM. For example, a stock rises from rank 3 to the highest rank at ₹101 against a ₹100 previous close. Its +1% gap selects CE. With strikes ₹90, ₹95, ₹100, ₹105 and ₹110, ATM is ₹100 and the chosen call is ₹90.

The [worker pool](../Backend/services/strategy_service.py) has ten slots. Each worker prioritizes resumed positions, checks the trading and market gates for a new signal and skips symbols already marked active across strategies. The 15:26 cutoff runs at signal evaluation. Queued orders have no second cutoff check. Size is one contract lot.

[Order management](../Backend/modules/strategy/order_management.py) re-reads the chosen contract. The profile uses BUY LIMIT IOC at ask × 1.005, falling back to LTP × 1.005. Ordinary SELL LIMIT DAY uses bid × 0.995, falling back to LTP. The buy ceiling is 110% of fair value and the buffered sell floor is 90%. Fair value uses a valid two-sided midpoint or LTP. The initial EOD sell bypasses the floor.

- **Paper.** The [fill model](../Backend/modules/strategy/scoring.py) applies 0.05% adverse slippage to ask for buys and bid for sells, falling back to LTP without a usable book. With a valid book, an unreachable limit gives no fill and simulated fills cannot cross the limit.
- **Live.** Entry allows an initial attempt and two repriced retries after placement failure or timeout. It polls for completion for up to three seconds per placed order. Explicit rejection ends the loop. A partial fill alone does not count as complete, and retries use the requested quantity.

## 4. Monitor and close

The [position monitor](../Backend/modules/strategy/position_evaluation.py) sleeps 25 ms between checks. Ordinary exits require two successful price updates, which can read the same cached quote. With positive option LTP, the monitor marks at the midpoint when both quotes are positive, otherwise at LTP. It calculates `P&L % = 100 × (mark − entry fill) / entry fill`, rounded to four decimals.

The [exit evaluator](../Backend/modules/strategy/exit_condition.py) takes the first matching rule in this order.

| Priority | Condition |
| --- | --- |
| 1 · Stop loss | P&L ≤ −5%. |
| 2 · Target | P&L ≥ +30%. With trailing target enabled, this uses the maximum extension ceiling. Otherwise it uses the fixed target. Both are 30% here. |
| 3 · Trailing target | Arm at +10% P&L. Exit when option LTP falls to or below 95% of the tracked LTP peak. |
| 4 · Trailing stop | Arm at +5% P&L. Exit when option LTP falls to or below 97% of its tracked LTP peak. |
| 5 · Time | Holding time strictly exceeds 4,800 seconds from entry fill. |
| 6 · EOD | Clock reaches 15:28 IST. |
| 7 · Dynamic | Disabled. The implementation always returns false. |

Each trail updates its peak only while P&L meets its activation threshold. Once armed, it remains eligible on pullbacks. The levels use LTP and round to four decimals. With the same peak of ₹120, the stop level is ₹116.40 and the target trail is ₹114. A jump straight to ₹113 meets both, so the trailing target wins if no earlier rule applies.

### Operator controls and confirmation limits

- The [single and bulk exit endpoints](../Backend/services/api_server.py) mark positions `MANUAL`. Workers handle these before the price-update gate. [Broker sync](../Backend/services/background_service.py) can identify an external close from a matching zero-quantity row without a pending exit. Its polling thread requires **global** live mode and enabled sync.
- **Kill switch limitation.** `POST /control/kill_switch` pauses entries and stamps `KILL_SWITCH`. The monitor’s immediate-exit list omits this label. Its response counts marked positions and cannot confirm a flatten.
- **Live exit limitation.** The DAY order confirmation path can return success on acceptance or partial execution. Local cleanup can therefore mark a position closed before a complete fill.
- **Daily square-off limitation.** The [schedule service](../Backend/services/schedule_service.py) also invokes [bulk EOD cleanup](../Backend/modules/utils/eod_exit.py). With live positions it requests broker exit-all, then records local closure at LTP even if the request failed. Broker exposure can differ from local state.

## Related code and checks

See the [cutoff tests](../Backend/tests/test_eod_entry_cutoff.py) and [limit-price tests](../Backend/tests/test_limit_price_guard.py) for boundary cases. The [strategy registry](../Backend/modules/strategy/strategy_registry.py) also supports separate paths for Bootstrap, Net Delta Threshold, [ODC](../Backend/modules/strategy/odc.py) and [TRIAD](../Backend/modules/strategy/triad.py). The [archived experiments](../Backend/modules/strategy/experimental/README.md) are isolated from this signal path.
