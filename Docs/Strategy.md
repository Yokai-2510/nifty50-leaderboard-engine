
# Strategy Documentation
## Rank Momentum v3 — HFT Options Strategy

---

## 1. Strategy Overview

### Core Hypothesis

When a Nifty 50 stock displaces another stock from the **#1 rank** on the live daily movers list — either the top gainer or the top loser — it signals strong short-term momentum that is likely to carry into its options premium in the seconds and minutes that follow.

The premise is structural: a stock that just pushed past every other constituent to claim the #1 spot is experiencing concentrated, in-progress buying or selling pressure. That pressure is not yet fully priced into its near-term options. The system enters at the moment of rank change and exits while the momentum is still intact.

### Trade Logic

| Overtake event | Direction | Instrument |
|---|---|---|
| Stock claims #1 gainer position | BULLISH | Buy ATM Call (CE) |
| Stock claims #1 loser position | BEARISH | Buy ATM Put (PE) |

Positions are held for seconds to minutes and exited via one of six configurable exit conditions (detailed in Section 8).

### Why It Works

**High gamma on strongly-moving stocks.** ATM options on a stock making large intraday moves have elevated gamma. A modest additional move in the spot price translates into a large percentage change in the option premium.

**First-mover advantage.** The leaderboard update cycle is 50 ms. Entry fires immediately when the rank changes, before the broader market has reacted to the overtake.

**Tight exit discipline.** Losses are capped by a configurable hard stop loss. Gains are extended by a trailing target mechanism. The time exit prevents capital from being locked in stalled trades.

**No directional market bias required.** The strategy profits from momentum in either direction — it trades CE on gainers and PE on losers symmetrically.

---

## 2. Full Strategy Pipeline

```
WebSocket ticks (all 50 Nifty stocks + their ATM options)
  │  Upstox full-mode subscription, ~50 ms latency
  ▼
SSOT market_data (thread-safe, lock-protected)
  │  WS_DataProcessor thread parses ticks into state["market_data"]
  ▼
LEADERBOARD  (50 ms cycle)
  │  Sort 50 stocks by change_pct = (ltp - prev_close) / prev_close * 100
  │  Apply filters: circuit limits (±20%), suspended stocks (volume = 0)
  │  Compare rank-1 gainer vs previous rank-1 gainer → OVERTAKE?
  │  Compare rank-1 loser  vs previous rank-1 loser  → OVERTAKE?
  │  Push overtake event to evaluation_queue
  ▼
SIGNAL GENERATOR  (50 ms cycle)
  │  BOOTSTRAP (once at 09:15:00): emit signals for rank-1 gainer + rank-1 loser
  │  OVERTAKE QUEUE: for each PENDING overtake
  │    → Run entry filters (sequential gate)
  │    → Passed: push SIGNAL to signal_queue
  │    → Rejected: record rejection reason, mark REJECTED
  ▼
POSITION EVALUATION WORKER  (25 ms cycle, one thread per position)
  │  Block on signal_queue.get()
  │  Gate: reject if symbol already has an ACTIVE position
  │  place_entry_order() → paper: simulate fill | live: broker API
  │
  └→ MONITOR LOOP (25 ms)
       Update LTP, PnL, PnL%, peak price, OHLC
       Update trailing stop level  (if armed)
       Update trailing target level (if armed)
       Check manual exit trigger
       evaluate_exit_criteria() → first trigger wins
         → place_exit_order()
         → cleanup_position()
```

---

## 3. Leaderboard Engine

**File:** `modules/data_management/leaderboard.py`
**Thread:** `Leaderboard` (50 ms cycle)

### Algorithm

```
Each 50 ms cycle:

  1. Acquire market_data lock
     Read ltp and prev_close for all 50 Nifty stocks

  2. For each stock with ltp > 0:
       change_pct = (ltp - prev_close) / prev_close * 100

  3. Apply filters:
       Exclude stocks with |change_pct| >= circuit_limit_threshold_pct (default 20%)
       Exclude stocks with volume == 0  (suspended / trading-halted)
       If fewer than min_stocks_for_ranking valid stocks remain → skip this cycle

  4. Sort all valid stocks by change_pct descending

  5. rank-1 gainer = sorted_list[0]
     rank-1 loser  = sorted_list[-1]

  6. Compare rank-1 gainer vs prev_rank1_gainer:
       If symbol changed → OVERTAKE event (category: GAINER)

  7. Compare rank-1 loser vs prev_rank1_loser:
       If symbol changed → OVERTAKE event (category: LOSER)

  8. Append overtake(s) to state["strategy"]["evaluation_queue"]
     Update state["strategy"]["leaderboard"] for frontend display
```

### Overtake Event Structure

```python
{
  "status": "PENDING",           # PENDING → PASSED | REJECTED
  "overtake": {
    "symbol":          str,      # e.g. "RELIANCE"
    "category":        str,      # "GAINER" or "LOSER"
    "timestamp":       float,    # epoch seconds at time of detection
    "change_pct":      float,    # new rank-1 stock's % change from prev_close
    "old_rank":        int,      # rank the overtaking stock held just before
    "previous_rank_1": str,      # symbol that was displaced
  },
  "reject_reason": None,         # populated if status → REJECTED
}
```

---

## 4. Entry Filters (Sequential Gate)

**File:** `modules/strategy/entry_filters.py`

Filters are applied in sequence. Any single filter can veto the signal. A REJECTED overtake is logged with a reason but never re-evaluated.

### Filter 1 — Bootstrap Orders

| Setting | Config path | Default |
|---|---|---|
| Enabled | `entry_filters.bootstrap_orders.enabled` | `true` |
| Wait for first tick | `entry_filters.bootstrap_orders.wait_for_first_tick` | `true` |

At market open (09:15:00 IST), the signal generator fires one signal for the current rank-1 gainer and one for the current rank-1 loser, without waiting for an overtake event. This captures momentum that built during the pre-market session.

`wait_for_first_tick=true` prevents the bootstrap from firing before live prices have arrived from the WebSocket.

Bootstrap signals bypass the Change % Threshold and Discard Overtakes filters; they are subject only to the Premium filter and Direction Prediction.

### Filter 2 — Change % Threshold

| Setting | Config path | Default |
|---|---|---|
| Enabled | `entry_filters.change_pct_threshold.enabled` | `false` |
| Mode | `entry_filters.change_pct_threshold.mode` | `"auto_premarket"` |
| Gainer minimum | `entry_filters.change_pct_threshold.gainer_min_pct` | `1.5` |
| Loser minimum | `entry_filters.change_pct_threshold.loser_min_pct` | `1.5` |

Rejects signals where the stock has not moved far enough from its previous close.

**`custom` mode:** A fixed `gainer_min_pct` and `loser_min_pct` threshold is applied. A gainer must have `change_pct >= gainer_min_pct` to pass.

**`auto_premarket` mode:** The threshold is read from the 09:09 post-settlement snapshot stored in `state["market_data"]["pre_settlement_leaderboard"]`. The rank-1 stock's percentage at that snapshot time becomes the threshold for the session. This adapts automatically to the actual market volatility of the day.

### Filter 3 — Discard Overtakes

| Setting | Config path | Default |
|---|---|---|
| Enabled | `entry_filters.discard_overtakes.enabled` | `true` |
| Reject pair flip | `entry_filters.discard_overtakes.reject_pair_flip` | `true` |
| Pair cooldown | `entry_filters.discard_overtakes.pair_cooldown_seconds` | `0.0` |
| Symbol cooldown | `entry_filters.discard_overtakes.symbol_cooldown_seconds` | `0.0` |

Blocks rapid re-entries and rank-1 ping-pong between two stocks.

**`reject_pair_flip`:** If stock A displaced stock B, and now stock B displaces stock A, this reverse flip is rejected. The signal would represent a failed momentum move that reversed, not a new signal.

**`pair_cooldown_seconds`:** Minimum seconds that must elapse between any two overtakes involving the same pair of stocks (A→B or B→A).

**`symbol_cooldown_seconds`:** Minimum seconds that must elapse before the same symbol can trigger a new signal, regardless of which stock it displaced.

### Filter 4 — Premium Range

| Setting | Config path | Default |
|---|---|---|
| Enabled | `entry_filters.premium.enabled` | `false` |
| Minimum LTP | `entry_filters.premium.min_ltp` | `40` |
| Maximum LTP | `entry_filters.premium.max_ltp` | `450` |

Rejects options outside a workable LTP range.

- `min_ltp`: Options priced below this are too cheap. Very low-premium options have extremely wide percentage spreads, gamma noise, and thin order books that make fill quality poor.
- `max_ltp`: Options priced above this are too expensive. The per-lot capital requirement is high and the bid/ask spread in rupee terms is typically wide.

---

## 5. Direction Prediction

**File:** `modules/strategy/direction_prediction.py`

Direction prediction determines whether to trade the CE or PE for the overtaking stock, and can optionally reject signals where the leaderboard category conflicts with market bias.

v3 provides two operational modes. The `ring_buffer_bias` mode present in earlier versions has been removed.

### Mode 1 — `basic`

```
GAINER category → BULLISH → trade CE
LOSER  category → BEARISH → trade PE
```

No market data analysis. Direction is derived entirely from the overtake category. Always produces a definitive result. Use this mode when snapshot data is not available or when the overhead of bias analysis is not wanted.

### Mode 2 — `post_settlement_bias`

```
Reads: state["market_data"]["pre_settlement_option_premiums"][symbol]
       (Populated by snapshot_service at 09:09 IST)

For the configured bucket (ATM / OTM / ITM) across strike_count strikes:

  ce_sum_now   = sum of current CE LTPs across selected strikes
  pe_sum_now   = sum of current PE LTPs across selected strikes
  ce_sum_snap  = sum of CE LTPs at 09:09 for same strikes
  pe_sum_snap  = sum of PE LTPs at 09:09 for same strikes

  ce_change_pct = (ce_sum_now - ce_sum_snap) / ce_sum_snap * 100
  pe_change_pct = (pe_sum_now - pe_sum_snap) / pe_sum_snap * 100

  If ce_change_pct - pe_change_pct >= threshold_pct  → BULLISH
  If pe_change_pct - ce_change_pct >= threshold_pct  → BEARISH
  Else                                               → NEUTRAL

Falls back to NEUTRAL if the 09:09 snapshot has not yet fired.
```

Comparing current option premiums to the post-settlement baseline reveals whether the market is leaning bullish or bearish since the session opened. A stock whose CEs have risen more than its PEs (relative to the 09:09 baseline) is in a bullish options environment regardless of which direction the stock itself has moved in the last few seconds.

**Bucket configuration:**

| `bucket` value | Strikes included |
|---|---|
| `ATM` | Single ATM strike only (`strike_count` ignored) |
| `OTM` | `strike_count` OTM strikes progressing outward from ATM |
| `ITM` | `strike_count` ITM strikes progressing inward from ATM |

A wider bucket (more strikes, ITM or OTM) smooths out noise from individual strike pricing but requires more liquid instruments across all included strikes.

### Smoothing (Optional)

```
smoothing_enabled = true
smoothing_periods = 3  (default)

Takes the last N bias readings for this symbol:
  Majority vote → final result: BULLISH / BEARISH / NEUTRAL

Reduces signal noise at the cost of approximately N × 50 ms latency.
```

Smoothing is applied after the raw bias is computed and before the conflict gate.

### Conflict Gate

```
reject_on_conflict = true:
  GAINER + BEARISH  →  REJECT signal
  LOSER  + BULLISH  →  REJECT signal

reject_on_conflict = false:
  GAINER with any bias  →  always trade CE
  LOSER  with any bias  →  always trade PE

allow_neutral = true:
  NEUTRAL falls back to basic direction (GAINER→CE, LOSER→PE)

allow_neutral = false:
  NEUTRAL is treated as a conflict  →  REJECT signal
```

The conflict gate is the primary risk-management lever for direction prediction. With `reject_on_conflict=true`, the system will not enter a CE trade on a gainer if the broader options market is leaning bearish. This reduces the number of signals but improves their directional quality.

---

## 6. Instrument Selection

**File:** `modules/strategy/instrument_selection.py`

v3 uses **custom mode only**. The dynamic scored selection mode present in earlier versions has been removed.

### Strike Selection

```
ATM strike  =  the strike closest to the current spot price

Selected strike  =  ATM reference point  ±  strike_offset steps

  CE (bullish):  reference_strike + (strike_offset × strike_step)
  PE (bearish):  reference_strike - (strike_offset × strike_step)

  strike_reference = "ATM"  →  offset from the true ATM strike
  strike_reference = "ITM"  →  start from ITM-1, then offset further in
  strike_reference = "OTM"  →  start from OTM-1, then offset further out

Example:
  spot = 1432, strikes = [1400, 1420, 1440, 1460, 1480], strike_step = 20

  ATM = 1440  (closest to 1432)

  strike_reference = "ATM", strike_offset = 0  →  1440 CE / 1440 PE
  strike_reference = "ATM", strike_offset = 1  →  1460 CE / 1420 PE
  strike_reference = "ITM", strike_offset = 2  →  1400 CE / 1480 PE
    (ITM-1 for CE is 1420, then 2 more steps in → 1400 CE)
```

The current `strategy_configs.json` uses `strike_offset = 2` and `strike_reference = "ITM"`, selecting options 2 strikes in-the-money from the ATM — a position with a higher delta and lower time-value decay than an OTM option.

### Order Placement Prices

```
Entry price:
  best_ask + (best_ask × entry_slippage_buffer_pct / 100)
  Placing slightly above the ask maximises fill probability at the moment of signal.
  If best_ask == 0: fall back to ltp.
  If disable_slippage_when_no_orderbook = true and no order book data present:
    use ltp directly (paper mode only).

Exit price:
  best_bid - (best_bid × exit_slippage_buffer_pct / 100)
  Placing slightly below the bid maximises competitive fill speed on exit.
  If best_bid == 0: fall back to ltp.
```

Default slippage buffers: `entry_slippage_buffer_pct = 0.1`, `exit_slippage_buffer_pct = 0.1`.

---

## 7. Position Lifecycle

```
SIGNAL arrives on signal_queue
  │
  ├── Gate: is symbol already ACTIVE?  →  skip signal (log: "already active")
  │
  ├── place_entry_order()
  │     Paper mode:
  │       fill_price = ask + slippage  (or ltp fallback)
  │       Create position dict in state["positions"]["active"]
  │       Mark position ACTIVE  →  immediate, no API call
  │
  │     Live mode:
  │       POST /v2/order/place  (LIMIT, BUY, quantity = lots × lot_size)
  │       Poll /v2/order/details every 500 ms
  │       Until: status = "complete" → record actual avg fill price
  │       Or:    timeout (confirmation_timeout_seconds = 3) → cancel + mark FAILED
  │
  └── monitor_position()  ← 25 ms loop
        │
        ├── Snapshot market data (one lock acquire per cycle)
        │
        ├── _update_position_feed()
        │     current_ltp     = latest WebSocket tick for this instrument
        │     pnl             = (current_ltp - fill_price) × quantity
        │     pnl_pct         = (current_ltp - fill_price) / fill_price × 100
        │     peak_price      = max(peak_price, current_ltp)
        │     lowest_price    = min(lowest_price, current_ltp)
        │     OHLC during holding period (open/high/low/close)
        │
        ├── update_trailing_stop_level()
        │     If pnl_pct >= trailing_stop.activation_pct → arm TSL
        │     tsl_level = peak_price × (1 - trail_distance_pct / 100)
        │     Level only ever moves UP; never resets down
        │
        ├── update_trailing_target_level()
        │     If pnl_pct >= trailing_target.activation_pct → arm trailing target
        │     tt_level = peak_price × (1 - extend_distance_pct / 100)
        │     Level only ever moves UP; never resets down
        │
        ├── Check manual_exit flag (set externally via API or kill switch)
        │
        └── evaluate_exit_criteria()
              → First triggered exit wins
              → place_exit_order()
              → cleanup_position()
                  Remove from active, append to closed
                  Write position CSV artifact
                  Release PositionEval thread slot
```

**State transitions:**

```
PENDING_ENTRY  →  ACTIVE  →  CLOSING  →  CLOSED
                          ↘  FAILED         (entry order timeout in live mode)
```

---

## 8. Exit Conditions (Priority Order)

**File:** `modules/strategy/exit_condition.py`

Exit conditions are evaluated once per 25 ms monitor cycle. The first condition that triggers ends the position. All are independently configurable.

### Priority 1 — Stop Loss

```
Condition:  pnl_pct <= stop_loss.percentage   (e.g. -20.0)
Action:     Immediate exit at best_bid - slippage
```

The hard floor. Prevents a losing trade from becoming a catastrophic loss. This fires before any other exit, regardless of trailing state.

| Config | Default |
|---|---|
| `exit_conditions.stop_loss.enabled` | `true` |
| `exit_conditions.stop_loss.percentage` | `-20.0` |

### Priority 2 — Target / Take Profit

```
Condition:  pnl_pct >= target.percentage   (e.g. +15.0)
Action:     Exit at best_bid - slippage
            (If trailing_target.enabled = true: arm trailing target instead of exiting)
```

Plain take-profit. If the trailing target is also enabled, reaching this level arms the trailing target rather than immediately exiting (see Priority 3). If the trailing target is disabled, this is a hard take-profit exit.

| Config | Default |
|---|---|
| `exit_conditions.target.enabled` | `true` |
| `exit_conditions.target.percentage` | `+15.0` |

### Priority 3 — Trailing Target

```
Arms when:  pnl_pct >= trailing_target.activation_pct

Once armed:
  trailing_target_level = peak_price × (1 - extend_distance_pct / 100)
  Level moves UP as peak increases. Never resets downward.

Exit triggers when:
  current_ltp <= trailing_target_level    (pullback from peak)
  OR
  pnl_pct >= max_extension_pct            (ceiling cap reached)
```

The trailing target extends the gain beyond the fixed `target.percentage` by riding the peak. Instead of exiting at exactly +15%, the position stays open and the exit level trails `extend_distance_pct`% below the running peak. If the option continues to rally, profits extend. When it pulls back to the trailing level, the position closes.

`max_extension_pct` is a ceiling: if the gain reaches, for example, +30%, the position closes regardless of the trailing level. This prevents holding through a full reversal.

Requires `target.enabled = true` to function.

| Config | Default |
|---|---|
| `exit_conditions.trailing_target.enabled` | `true` |
| `exit_conditions.trailing_target.activation_pct` | `+15.0` |
| `exit_conditions.trailing_target.extend_distance_pct` | `5.0` |
| `exit_conditions.trailing_target.max_extension_pct` | `+30.0` |

### Priority 4 — Trailing Stop Loss

```
Arms when:  pnl_pct >= trailing_stop.activation_pct

Once armed:
  tsl_level = peak_price × (1 - trail_distance_pct / 100)
  Level moves UP as peak increases. Never resets downward.

Exit triggers when:
  current_ltp <= tsl_level
```

The trailing stop protects a profitable trade from reversing into a loss. Once the position gains more than `activation_pct`, the TSL level trails `trail_distance_pct`% below the peak. If the position continues to move in the right direction, the TSL rises with it and locks in progressively more profit.

| Config | Default |
|---|---|
| `exit_conditions.trailing_stop.enabled` | `true` |
| `exit_conditions.trailing_stop.activation_pct` | `+7.0` |
| `exit_conditions.trailing_stop.trail_distance_pct` | `3.0` |

### Priority 5 — Time Exit

```
Condition:  holding_time_seconds >= time_exit.holding_seconds
Action:     Force close regardless of PnL
```

Prevents capital from being locked in a stalled trade. After `holding_seconds` seconds have elapsed since entry fill, the position is closed unconditionally. This is the backstop for trades that neither hit their profit target nor their stop loss.

| Config | Default |
|---|---|
| `exit_conditions.time_exit.enabled` | `true` |
| `exit_conditions.time_exit.holding_seconds` | `1200` |

### Priority 6 — EOD Square-Off

```
Condition:  current_time >= eod_exit.square_off_time   (e.g. "15:28:00")
Action:     Force close all positions to avoid overnight exposure
```

All open positions are closed by `square_off_time`. NSE options expire at 15:30; this provides a 2-minute buffer before expiry to ensure fills can be obtained. The square-off is also triggered programmatically by `eod_exit.py` at session end, which sweeps any positions that the monitor loop may not have caught.

| Config | Default |
|---|---|
| `exit_conditions.eod_exit.enabled` | `true` |
| `exit_conditions.eod_exit.square_off_time` | `"15:28:00"` |

---

## 9. Paper vs Live Mode

`trading_mode.mode` in `strategy_configs.json` controls the execution mode. The rest of the pipeline — leaderboard, filters, direction prediction, exit monitoring — is identical in both modes.

| Aspect | Paper Mode | Live Mode |
|---|---|---|
| Order placement | No broker API call; fill is simulated immediately | POST /v2/order/place via Upstox REST API |
| Fill price | `best_ask + slippage` at signal time (or ltp fallback) | Actual average fill price reported by broker |
| Fill confirmation | Instant; no polling | Poll /v2/order/details every 500 ms until status = "complete" |
| Entry timeout | N/A | `confirmation_timeout_seconds = 3`; cancel + mark FAILED on timeout |
| Exit retries | N/A | Up to `exit_retry_attempts = 3`; log error if all fail |
| PnL calculation | `(current_ltp - fill_price) × quantity` using simulated fill | Same formula; fill_price is the real broker-reported fill |
| Charges simulation | Estimated when `paper_trading.simulate_charges = true` | Real broker charges apply |
| Starting capital | `paper_trading.starting_capital` (default ₹5,00,000) | Real account balance from broker API |
| Existing positions at startup | Ignored; paper session starts clean | Detected via `broker_sync`; monitoring resumes if `resume_on_restart = true` |
| Broker sync thread | Disabled | Polls Upstox /positions every 1 s for live PnL; detects manual closes |
| Real financial risk | Zero | Active |

**To switch to live:** Set `trading_mode.mode = "live"` in `strategy_configs.json`. All other strategy config is unchanged. Verify that Upstox credentials are correct, the correct account is authenticated, and `positions.position_size_lots` reflects the intended lot count per trade before switching.

---

## 10. Full Trade Walk-Through Example

**Scenario:** Paper mode, `post_settlement_bias` direction (bucket=ITM, strike_count=3), ITM strike reference, strike_offset=2, SL=−20%, Target=+15%, Trailing Target activation=+15% extending 5% below peak with ceiling at +30%, TSL activation=+7% trailing 3% below peak, Time Exit=1200 s.

```
08:55:00  Snapshot service fires pre-market snapshot.
          Records current leaderboard positions for session reference.

09:09:00  Snapshot service fires post-settlement snapshot.
          Stores CE and PE LTPs for all ATM/ITM/OTM strikes of each Nifty 50 stock
          in state["market_data"]["pre_settlement_option_premiums"].

          RELIANCE ATM = 1440 (spot = 1432):
            ITM CE strikes (3): 1440CE=₹41.80, 1420CE=₹54.20, 1400CE=₹68.50
            ITM PE strikes (3): 1440PE=₹29.80, 1460PE=₹19.30, 1480PE=₹12.10
            ITM CE sum snap = ₹164.50
            ITM PE sum snap = ₹61.20

09:15:00  Market opens. Bootstrap fires.
          Leaderboard: RELIANCE is rank-1 gainer at +1.42%.
          Bootstrap signal generated for RELIANCE (GAINER).

          Direction prediction (post_settlement_bias, bucket=ITM, strike_count=3):
            Current ITM CE LTPs: 1440CE=₹43.10, 1420CE=₹55.90, 1400CE=₹70.20 → sum = ₹169.20
            Current ITM PE LTPs: 1440PE=₹28.60, 1460PE=₹18.70, 1480PE=₹11.80 → sum = ₹59.10

            ce_change_pct = (169.20 - 164.50) / 164.50 × 100 = +2.86%
            pe_change_pct = (59.10  - 61.20)  / 61.20  × 100 = −3.43%

            Differential = 2.86 − (−3.43) = +6.29% >> threshold 0.5% → BULLISH

          Direction: GAINER + BULLISH → CE. No conflict (reject_on_conflict = false).

          Instrument selection:
            spot = 1432, ATM = 1440, strike_reference = ITM, strike_offset = 2
            ITM-1 CE = 1420, ITM-2 CE = 1400 → selected: RELIANCE 1400 CE

          Order:
            ask = ₹70.20
            fill_price = 70.20 × (1 + 0.001) = ₹70.27
            quantity = 10 lots × 250 units/lot = 2500 units
          Entry recorded: fill_price = ₹70.27 | PnL₀ = ₹0

09:15:18  Monitor loop (~720 cycles, 18 s elapsed):
            current_ltp = ₹74.50
            pnl_pct = (74.50 − 70.27) / 70.27 × 100 = +6.02%
            peak_price = ₹74.50
            TSL: activation at +7.0% → not yet armed
            Trailing target: activation at +15.0% → not yet armed

09:15:44  current_ltp = ₹81.40
            pnl_pct = +15.84%
            peak_price = ₹81.40

            TSL: 15.84% >= 7.0% → TSL ARMED
              tsl_level = 81.40 × (1 − 0.03) = ₹78.96

            Trailing target: 15.84% >= 15.0% → TRAILING TARGET ARMED
              tt_level = 81.40 × (1 − 0.05) = ₹77.33
            Fixed target (+15%) is superseded — trailing target now controls the exit.

09:15:52  current_ltp = ₹86.10
            pnl_pct = +22.53% → new peak
            peak_price = ₹86.10
            tsl_level updated = 86.10 × 0.97 = ₹83.52
            tt_level  updated = 86.10 × 0.95 = ₹81.80

09:16:03  current_ltp = ₹82.30
            pnl_pct = +17.13%
            peak_price unchanged at ₹86.10
            tsl_level = ₹83.52  (no change — peak did not move)
            tt_level  = ₹81.80  (no change)
            current_ltp (82.30) > tt_level (81.80) → still open

09:16:09  current_ltp = ₹81.50
            pnl_pct = +16.00%
            current_ltp (81.50) <= tt_level (81.80) → EXIT TRIGGER: TRAILING TARGET

          Exit order:
            best_bid = ₹81.30
            exit_price = 81.30 × (1 − 0.001) = ₹81.22

          PnL = (81.22 − 70.27) × 2500 = ₹27,375
          PnL% = +15.59%
          Holding time: 69 seconds
          Outcome: WIN
```

---

## 11. Configurable Parameters Quick Reference

All parameters are in `Backend/source/strategy_configs.json`. Config paths use dot-notation from the file root.

| Parameter | Config Path | Default | Effect |
|---|---|---|---|
| **Trading mode** | | | |
| Execution mode | `trading_mode.mode` | `"paper"` | `"paper"` = no real orders; `"live"` = real broker orders |
| **Leaderboard** | | | |
| Circuit limit filter | `leaderboard.exclude_circuit_limits` | `true` | Exclude stocks at ±circuit_limit_threshold_pct from ranking |
| Circuit threshold | `leaderboard.circuit_limit_threshold_pct` | `20.0` | % change at which a stock is considered to be at circuit |
| Suspended stock filter | `leaderboard.exclude_suspended_stocks` | `true` | Exclude stocks with volume = 0 (halted / no trades) |
| **Entry filters** | | | |
| Bootstrap orders | `entry_filters.bootstrap_orders.enabled` | `true` | Fire rank-1 signals at 09:15 without waiting for overtake |
| Change % filter | `entry_filters.change_pct_threshold.enabled` | `false` | Reject signals where stock hasn't moved enough |
| Change % mode | `entry_filters.change_pct_threshold.mode` | `"auto_premarket"` | `"custom"` = fixed threshold; `"auto_premarket"` = from 09:09 snapshot |
| Gainer min % | `entry_filters.change_pct_threshold.gainer_min_pct` | `1.5` | Minimum % change for a gainer signal (custom mode) |
| Loser min % | `entry_filters.change_pct_threshold.loser_min_pct` | `1.5` | Minimum % change for a loser signal (custom mode) |
| Discard overtakes | `entry_filters.discard_overtakes.enabled` | `true` | Enable pair flip and cooldown blocking |
| Reject pair flip | `entry_filters.discard_overtakes.reject_pair_flip` | `true` | Block A→B immediately after B→A |
| Pair cooldown | `entry_filters.discard_overtakes.pair_cooldown_seconds` | `0.0` | Min seconds between same pair re-triggering |
| Symbol cooldown | `entry_filters.discard_overtakes.symbol_cooldown_seconds` | `0.0` | Min seconds before same symbol can trigger again |
| Premium filter | `entry_filters.premium.enabled` | `false` | Reject options outside min/max LTP range |
| Premium min LTP | `entry_filters.premium.min_ltp` | `40` | Reject if option LTP is below this value |
| Premium max LTP | `entry_filters.premium.max_ltp` | `450` | Reject if option LTP is above this value |
| **Direction prediction** | | | |
| Mode | `direction_prediction.mode` | `"post_settlement_bias"` | `"basic"` or `"post_settlement_bias"` |
| Reject on conflict | `direction_prediction.reject_on_conflict` | `false` | Reject signal when category contradicts bias direction |
| Allow neutral | `direction_prediction.allow_neutral` | `true` | NEUTRAL bias falls back to basic; false = NEUTRAL rejects |
| PS bias bucket | `direction_prediction.post_settlement_bias.bucket` | `"ITM"` | `"ATM"`, `"OTM"`, or `"ITM"` strikes to sum |
| PS bias strike count | `direction_prediction.post_settlement_bias.strike_count` | `3` | Number of OTM/ITM strikes to include in sum |
| PS bias threshold | `direction_prediction.post_settlement_bias.threshold_pct` | `0.5` | Min % differential to declare BULLISH or BEARISH |
| Smoothing | `direction_prediction.smoothing_enabled` | `false` | Majority-vote over last N bias readings |
| Smoothing periods | `direction_prediction.smoothing_periods` | `3` | N readings for smoothing vote |
| **Instrument selection** | | | |
| Strike offset | `instrument_selection.strike_offset` | `2` | Number of strikes from reference point |
| Strike reference | `instrument_selection.strike_reference` | `"ITM"` | `"ATM"`, `"ITM"`, or `"OTM"` reference for offset |
| Entry slippage | `instrument_selection.order_placement.entry_slippage_buffer_pct` | `0.1` | % above ask for entry limit price |
| Exit slippage | `instrument_selection.order_placement.exit_slippage_buffer_pct` | `0.1` | % below bid for exit limit price |
| **Exit conditions** | | | |
| Stop loss enabled | `exit_conditions.stop_loss.enabled` | `true` | Enable hard stop loss |
| Stop loss % | `exit_conditions.stop_loss.percentage` | `-20.0` | Exit at this PnL% loss (negative number) |
| Target enabled | `exit_conditions.target.enabled` | `true` | Enable take-profit / trailing target arm |
| Target % | `exit_conditions.target.percentage` | `+15.0` | Take-profit level; arms trailing target if enabled |
| Trailing target enabled | `exit_conditions.trailing_target.enabled` | `true` | Extend gain beyond target using trailing target |
| Trailing target activation | `exit_conditions.trailing_target.activation_pct` | `+15.0` | Arm trailing target at this PnL% |
| Trailing target extend | `exit_conditions.trailing_target.extend_distance_pct` | `5.0` | Exit level trails this % below peak |
| Trailing target ceiling | `exit_conditions.trailing_target.max_extension_pct` | `+30.0` | Hard cap — force-close at this PnL% gain |
| Trailing stop enabled | `exit_conditions.trailing_stop.enabled` | `true` | Enable trailing stop loss |
| Trailing stop activation | `exit_conditions.trailing_stop.activation_pct` | `+7.0` | Arm TSL at this PnL% gain |
| Trailing stop distance | `exit_conditions.trailing_stop.trail_distance_pct` | `3.0` | TSL trails this % below peak |
| Time exit enabled | `exit_conditions.time_exit.enabled` | `true` | Enable maximum holding time |
| Time exit seconds | `exit_conditions.time_exit.holding_seconds` | `1200` | Force close after this many seconds |
| EOD exit enabled | `exit_conditions.eod_exit.enabled` | `true` | Enable EOD square-off |
| EOD square-off time | `exit_conditions.eod_exit.square_off_time` | `"15:28:00"` | Force-close all positions at this time |
| **Positions** | | | |
| Max positions | `positions.max_positions` | `10` | Maximum simultaneous open positions |
| Lot size | `positions.position_size_lots` | `10` | Lots per trade |
| Max per symbol | `positions.max_positions_per_symbol` | `1` | Prevents pyramiding; 1 = no duplicate symbol positions |
| Monitor interval | `positions.monitor_interval_ms` | `25` | Exit-check loop cycle in milliseconds |
| Entry timeout | `positions.confirmation_timeout_seconds` | `3` | Live mode: abort entry if not filled within N seconds |
| Exit retries | `positions.exit_retry_attempts` | `3` | Live mode: retry failed exit orders this many times |
| Broker sync | `positions.broker_sync.enabled` | `true` | Live mode: poll broker positions API for real PnL |
| Broker sync interval | `positions.broker_sync.poll_interval_seconds` | `1` | How often to poll broker positions (seconds, live mode) |
| Manual close detection | `positions.broker_sync.manual_detection_enabled` | `true` | Detect positions closed via the broker platform directly |
| **Paper trading** | | | |
| Starting capital | `paper_trading.starting_capital` | `"500000"` | Simulated account balance for paper mode (₹) |
| Simulate charges | `paper_trading.simulate_charges` | `true` | Estimate STT + brokerage in paper PnL |
