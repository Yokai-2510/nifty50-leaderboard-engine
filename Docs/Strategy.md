# Strategy Documentation
## Rank Overtake Momentum — HFT Options Strategy

---

## 1. Strategy Overview

### Core Hypothesis
When a Nifty 50 stock displaces another stock from the **#1 rank** in the daily movers list (either top gainer or top loser), it signals strong short-term momentum that is likely to carry into its options.

### Trade Logic
- **#1 Gainer overtake** → Buy that stock's **ATM Call (CE)**
- **#1 Loser overtake** → Buy that stock's **ATM Put (PE)**
- Hold for a short duration (seconds to minutes) and exit via one of 6 exit conditions

### Why It Works
- Options on strongly moving stocks have high gamma — small spot moves → large option % moves
- Being first to enter after a rank change captures the initial momentum surge
- Tight exit conditions (8% SL, 15% target) keep risk/reward favorable

---

## 2. Full Strategy Pipeline

```
MARKET DATA (WebSocket ticks, ~50ms)
  │
  ▼
LEADERBOARD (50ms cycle)
  ├── Sort all 50 Nifty stocks by % change from prev_close
  ├── Apply filters: circuit limits, suspended stocks
  ├── Detect: has #1 gainer changed? Has #1 loser changed?
  └── Push OVERTAKE event to evaluation_queue
  │
  ▼
SIGNAL GENERATOR (50ms cycle)
  ├── Update direction bias for all symbols (ring buffer / post-settlement)
  ├── BOOTSTRAP (once at 09:15): emit signals for #1 gainer + #1 loser directly
  └── OVERTAKE QUEUE: for each PENDING overtake
        ├── Run ENTRY FILTERS (sequential gate)
        ├── Passed → push SIGNAL to signal_queue
        └── Rejected → log rejection reason
  │
  ▼
POSITION EVALUATION WORKER (25ms cycle)
  ├── Block on signal_queue.get()
  ├── Gate: reject if symbol already ACTIVE
  ├── Place entry order (paper: simulate fill | live: broker API)
  └── MONITOR LOOP (25ms)
        ├── Update LTP, PnL, peak, OHLC each cycle
        ├── Update trailing stop level (if armed)
        ├── Update trailing target level (if armed)
        ├── Evaluate all 6 exit conditions (priority order)
        └── On exit trigger → place exit order → CLEANUP
```

---

## 3. Leaderboard Engine

**File:** `data_management/leaderboard.py`
**Thread:** `Leaderboard` (50ms cycle)

### Algorithm
```
Each 50ms cycle:
  1. Read all stock LTPs (under market_data lock)
  2. For each stock with ltp > 0:
     change_pct = (ltp - prev_close) / prev_close * 100
  3. Filter out:
     - Stocks with |change_pct| >= circuit_limit_threshold_pct (default 20%)
     - Stocks with volume == 0 (suspended/halted)
     - Stocks with < min_stocks_for_ranking valid entries (skip cycle)
  4. Sort by change_pct descending
  5. top_gainers = top N  (default 5)
     top_losers  = bottom N (default 5)
  6. Compare top_gainers[0] vs previous top_gainers[0]:
     If different symbol → OVERTAKE event (GAINER category)
  7. Compare top_losers[0] vs previous top_losers[0]:
     If different symbol → OVERTAKE event (LOSER category)
  8. Append overtake to state["strategy"]["evaluation_queue"]
```

### Overtake Event Structure
```python
{
  "status":          "PENDING",
  "overtake": {
    "symbol":          str,   # new #1 stock
    "category":        "GAINER" | "LOSER",
    "timestamp":       float, # epoch of detection
    "change_pct":      float, # new #1's current % change
    "old_rank":        int,   # what rank the stock was at before
    "previous_rank_1": str,   # symbol that was displaced
  },
  "reject_reason": None,
}
```

---

## 4. Entry Filters

**File:** `strategy/entry_filters.py`
**Applied:** Sequentially in signal_generator; each filter can veto the signal.

### Filter 1 — Change % Threshold
| Config Key | `entry_filters.change_pct_threshold` |
|---|---|
| Purpose | Reject signals where the stock hasn't moved enough from prev_close |
| Modes | `custom`: fixed gainer_min_pct / loser_min_pct; `auto_premarket`: reads rank #1's % from 09:09 post-settlement snapshot |
| Default | auto_premarket mode |
| Pass condition | `abs(change_pct) >= threshold` |

### Filter 2 — Discard Overtakes
| Config Key | `entry_filters.discard_overtakes` |
|---|---|
| Purpose | Block rapid re-entries and ping-pong A↔B flips |
| `reject_pair_flip` | Block A→B immediately after B→A (same pair, reversed) |
| `pair_cooldown_seconds` | Minimum time between same pair triggering again |
| `symbol_cooldown_seconds` | Minimum time for same symbol regardless of opponent |

### Filter 3 — Spread Check
| Config Key | `entry_filters.spread` |
|---|---|
| Purpose | Reject illiquid options with too-wide bid/ask spread |
| `max_spread_pct` | (ask - bid) / ask <= max_spread_pct |
| `reject_zero_bid` | Hard reject if no bid |
| `reject_zero_ask` | Hard reject if no ask |

### Filter 4 — Volume Check
| Config Key | `entry_filters.volume` |
|---|---|
| Purpose | Optional minimum volume floors |
| Usually disabled | Volume is noisy at signal time |

### Filter 5 — Premium Check
| Config Key | `entry_filters.premium` |
|---|---|
| Purpose | Reject options outside a workable LTP range |
| `min_ltp` | Too cheap = gamma noise + thin book |
| `max_ltp` | Too expensive = wide spread + high per-lot risk |

### Filter 6 — Direction Prediction
| Config Key | `direction_prediction.*` |
|---|---|
| Purpose | Determine CE or PE; optionally reject conflicting signals |
| Conflict gate | GAINER with BEARISH bias → reject (if reject_on_conflict=true) |
| Neutral handling | NEUTRAL → fallback to basic (GAINER=CE, LOSER=PE) if allow_neutral=true |

---

## 5. Direction Prediction

**File:** `strategy/direction_prediction.py`

### Mode 1 — `basic`
```
GAINER → BULLISH → CE
LOSER  → BEARISH → PE
No market data analysis required.
```

### Mode 2 — `post_settlement_bias`
```
Reads state["market_data"]["pre_settlement_option_premiums"][symbol]
  (Populated by snapshot_service at 09:09)

For ATM/OTM/ITM + offset strikes:
  ce_change_pct = (current_CE_LTP - snap_CE_LTP) / snap_CE_LTP * 100
  pe_change_pct = (current_PE_LTP - snap_PE_LTP) / snap_PE_LTP * 100

  If ce_change_pct - pe_change_pct >= threshold_pct → BULLISH
  If pe_change_pct - ce_change_pct >= threshold_pct → BEARISH
  Else → NEUTRAL

Requires: 09:09 snapshot must have fired (else returns NEUTRAL)
```

### Mode 3 — `ring_buffer_bias` (default)
```
Reads pre-computed velocity_pct from smart option snapshots:
  velocity_pct = (current_ltp - lookback_ltp) / lookback_ltp * 100
  (lookback_seconds set in system_configs: websocket.smart_buffer.lookback_seconds)

For ATM + offset strikes:
  ce_velocity = smart_snapshot[CE_instrument_key]["metrics"]["velocity_pct"]
  pe_velocity = smart_snapshot[PE_instrument_key]["metrics"]["velocity_pct"]

  If ce_velocity - pe_velocity >= threshold_pct → BULLISH
  If pe_velocity - ce_velocity >= threshold_pct → BEARISH
  Else → NEUTRAL

Falls back to NEUTRAL if snapshot not yet valid (insufficient history)
```

### Smoothing (Optional)
```
smoothing_enabled = true
smoothing_periods = 3

Takes last N bias readings for this symbol:
  Majority vote → BULLISH / BEARISH / NEUTRAL

Reduces noise at the cost of ~N*50ms latency
```

### Conflict Gate
```
reject_on_conflict = true:
  GAINER + BEARISH bias → REJECT signal entirely
  LOSER  + BULLISH bias → REJECT signal entirely

reject_on_conflict = false:
  GAINER with any bias → always CE
  LOSER  with any bias → always PE

allow_neutral = true:
  NEUTRAL falls back to basic direction (GAINER→CE, LOSER→PE)

allow_neutral = false:
  NEUTRAL is treated as CONFLICT → reject
```

---

## 6. Instrument Selection

**File:** `strategy/instrument_selection.py`

### Mode — `custom`
```
Selects the option at:
  ATM strike ± strike_offset

ATM = the strike closest to current spot price

Example: spot=1432, strikes=[1400, 1420, 1440, 1460]
  ATM = 1440
  strike_offset=0 → trade 1440
  strike_offset=1 → trade 1460 (CE) or 1420 (PE)
```

### Mode — `dynamic`
```
Scores all strikes within ATM ± candidate_range:
  score = (velocity_pct * velocity_weight
         + depth_pressure * imbalance_weight
         + volume_normalized * volume_weight)

Selects highest-scoring strike.
Falls back to ATM if smart snapshot metrics are not yet valid.
```

### Order Placement Prices
```
Entry:  best_ask + (best_ask * entry_slippage_buffer_pct / 100)
  → Slightly above ask for near-instant fill

Exit:   best_bid - (best_bid * exit_slippage_buffer_pct / 100)
  → Slightly below bid for competitive fill
```

---

## 7. Position Lifecycle

```
SIGNAL (from signal_queue)
  │
  ├─ Gate: is symbol already ACTIVE? → skip
  │
  ├─ place_entry_order()
  │    Paper: fill_price = ask + slippage
  │           create position dict, mark ACTIVE
  │    Live:  POST /order/place (LIMIT, quantity=lots*lot_size)
  │           poll /order/details until filled (timeout: confirmation_timeout_seconds)
  │           fill_price = actual average fill price from broker
  │
  └─ monitor_position() → 25ms loop
       ├── snapshot market data (one lock acquire)
       ├── _update_position_feed():
       │     current_ltp, pnl, pnl_pct, peak_price, lowest_price
       │     pnl = (current_ltp - filled_price) * quantity
       │     pnl_pct = (current_ltp - filled_price) / filled_price * 100
       │     OHLC: open/high/low/close during holding period
       ├── update_trailing_sl(): adjust TSL level if armed
       ├── update_trailing_target(): adjust trailing target if armed
       ├── Check if MANUAL trigger set externally
       └── evaluate_exit_criteria() → first triggered exit wins
             → place_exit_order()
             → cleanup_position()
```

---

## 8. Exit Conditions (Priority Order)

**File:** `strategy/exit_condition.py`

### Priority 1 — Stop Loss
```
Condition: pnl_pct <= stop_loss.percentage  (e.g. -8.0)
Action:    Immediate exit at bid - slippage
Config:    exit_conditions.stop_loss.enabled, .percentage
```

### Priority 2 — Target / Take Profit
```
Condition: pnl_pct >= target.percentage  (e.g. +15.0)
Action:    Exit at bid - slippage
Config:    exit_conditions.target.enabled, .percentage
```

### Priority 3 — Trailing Target
```
Arms when:  pnl_pct >= trailing_target.activation_pct
Once armed:
  - trailing_target_level = peak_price * (1 - extend_distance_pct/100)
  - Level moves UP as peak increases, NEVER resets down
  - Exits when current_ltp <= trailing_target_level
  OR when pnl_pct >= max_extension_pct (ceiling cap)
Config:    exit_conditions.trailing_target.enabled
           .activation_pct, .extend_distance_pct, .max_extension_pct
Note:      Requires target.enabled=true to work (extends the target, doesn't replace SL)
```

### Priority 4 — Trailing Stop Loss
```
Arms when:  pnl_pct >= trailing_stop.activation_pct
Once armed:
  - tsl_level = peak_price * (1 - trail_distance_pct/100)
  - Level moves UP as peak increases, NEVER resets down
  - Exits when current_ltp <= tsl_level
Config:    exit_conditions.trailing_stop.enabled
           .activation_pct, .trail_distance_pct
```

### Priority 5 — Time Exit
```
Condition: holding_time_seconds >= time_exit.holding_seconds
Action:    Force close regardless of PnL
Config:    exit_conditions.time_exit.enabled, .holding_seconds (default 120s)
```

### Priority 6 — EOD Square-Off
```
Condition: current_time >= eod_exit.square_off_time  (default "15:28:00")
Action:    Force close all positions
Config:    exit_conditions.eod_exit.enabled, .square_off_time
Note:      Also triggered programmatically by eod_exit.py at session end
```

---

## 9. Order Execution

**File:** `strategy/order_management.py`

### Paper Mode
```
Entry:
  fill_price = best_ask + (best_ask * slippage_buffer_pct / 100)
  If best_ask == 0: use ltp as fallback
  quantity = lots * lot_size
  charges_simulated = calculate_paper_charges(fill_price, quantity)  # STT, brokerage estimate
  Immediate — no API call, no wait

Exit:
  exit_price = best_bid - (best_bid * slippage_buffer_pct / 100)
  If best_bid == 0: use ltp as fallback
  Immediate — no API call, no wait
```

### Live Mode
```
Entry:
  POST /v2/order/place
    instrument_token, transaction_type=BUY, order_type=LIMIT
    price = ask + slippage, quantity = lots * lot_size
    product = D (intraday), validity = DAY
  Poll /v2/order/details every 0.5s until filled or timeout
  On timeout: attempt to cancel + treat as FAILED

Exit:
  POST /v2/order/place (SELL, LIMIT, bid - slippage)
  Poll for fill confirmation
  On failure: retry up to exit_retry_attempts (default 3)
  On all retries failed: log error, position stays ACTIVE (manual intervention needed)
```

---

## 10. Strategy Example — Full Trade Walk-Through

**Setup:** Paper mode, ring_buffer_bias direction, ATM strike, SL=-8%, Target=+15%

```
09:15:00  Market opens
09:15:00  Bootstrap: top gainer = RELIANCE (+1.2%), top loser = HDFC (-0.9%)

          RELIANCE bootstrap signal:
            change_pct = +1.2% > threshold → PASS
            ring_buffer_bias:
              CE velocity = +3.2%, PE velocity = +0.8%
              CE - PE = 2.4% > threshold 0.5% → BULLISH
            Direction = BULLISH + GAINER → CE, no conflict
            Instrument: ATM=1440, strike_offset=0 → 1440CE
            ask = ₹52.50, fill_price = 52.50 * 1.002 = ₹52.60
            quantity = 1 lot * 25 units = 25 units
            Entry ₹52.60 | lots=1 | PnL₀ = 0

09:15:45  Monitor loop, cycle #1800 (45s × 40Hz):
            current_ltp = ₹58.00
            pnl_pct = (58.00 - 52.60) / 52.60 * 100 = +10.27%
            peak_price = ₹58.00
            TSL: activation_pct=4.0 → armed
                 tsl_level = 58.00 * (1 - 1.5/100) = ₹57.13

09:16:10  current_ltp = ₹61.50
            pnl_pct = +16.92% → exceeds Target +15.0%
            EXIT TRIGGER: TARGET
            exit_price = best_bid - slippage = ₹61.20
            PnL = (61.20 - 52.60) * 25 = ₹215.00
            PnL% = +16.35%
            OUTCOME: WIN
            Holding time: ~70 seconds
```

---

## 11. Signal and Position Logging

### `signals_summary.csv` (per session)
Columns: signal_id, timestamp_epoch, timestamp_ist, overtake_detect_epoch, is_bootstrap, symbol, category, option_type, strike, entry_price, bid_at_signal, ask_at_signal, lot_size, old_rank, previous_rank_1, reject_reason

### Position CSV (per closed position)
One file per position: `{timestamp}_{symbol}_{option_type}_{strike}.csv`
Contains full position dict serialized to rows

### Google Sheets — Overtake_Logs tab
All signals (accepted + rejected) with extended fields: instrument_key, trading_symbol, bias_direction, bias_strength, overtake_change_pct

---

## 12. Configurable Parameters Quick Reference

| Parameter | Config Path | Default | Effect |
|---|---|---|---|
| Trading mode | `trading_mode.mode` | `paper` | paper / live |
| Leaderboard cycle | `leaderboard.update_interval_ms` | 50 | Rank update speed |
| Leaderboard depth | `leaderboard.top_count` | 5 | How many gainers/losers tracked |
| Bootstrap | `entry_filters.bootstrap_orders.enabled` | true | Trade at open without waiting for overtake |
| Change % mode | `entry_filters.change_pct_threshold.mode` | `auto_premarket` | Fixed or auto-read threshold |
| Pair flip block | `entry_filters.discard_overtakes.reject_pair_flip` | true | Block A→B right after B→A |
| Direction mode | `direction_prediction.mode` | `ring_buffer_bias` | basic / post_settlement / ring_buffer |
| Conflict reject | `direction_prediction.reject_on_conflict` | true | Reject conflicting signals |
| Smoothing | `direction_prediction.smoothing_enabled` | false | Majority vote over last N readings |
| Strike mode | `instrument_selection.mode` | `custom` | ATM±N or scored dynamic |
| Strike offset | `instrument_selection.strike_offset` | 0 | 0=ATM, 1=next-out |
| Stop loss | `exit_conditions.stop_loss.percentage` | -8.0 | Hard floor % |
| Target | `exit_conditions.target.percentage` | 15.0 | Take profit % |
| Trailing stop | `exit_conditions.trailing_stop.activation_pct` | 4.0 | Arm TSL at this gain % |
| TSL distance | `exit_conditions.trailing_stop.trail_distance_pct` | 1.5 | Trail below peak by this % |
| Time exit | `exit_conditions.time_exit.holding_seconds` | 120 | Force close after N seconds |
| EOD squareoff | `exit_conditions.eod_exit.square_off_time` | `15:28:00` | Time to force-close |
| Max positions | `positions.max_positions` | 4 | Max simultaneous open positions |
| Lot size | `positions.position_size_lots` | 1 | Lots per trade |
| Monitor interval | `positions.monitor_interval_ms` | 25 | Exit check cycle |
