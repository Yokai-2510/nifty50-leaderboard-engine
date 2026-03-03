# Strategy Implementation Reference

## Vijay Trading System — Rank Overtake Momentum Engine

**Last Updated:** 2026-02-28

---

## 1. Overview

The strategy is implemented across 4 files in `strategy/` and orchestrated by `services/strategy_service.py`. It runs as **4 independent threads** — not a single loop.

```
strategy_service.py
  ├── Thread: Leaderboard        (strategy/leaderboard.py)      — 50ms cycle
  ├── Thread: SignalGenerator    (strategy/signal_generator.py) — event-driven
  └── Thread: PositionWorker-N   (strategy/position_worker.py)  — 25ms monitor loop
                                  (entry_filters + exit_filters called internally)
```

All inter-thread communication goes through SSOT queues — no shared function calls across threads.

---

## 2. Leaderboard Thread

**File:** `strategy/leaderboard.py`
**Cycle:** 50ms
**Input:** `state["market_data"]["stocks"]`
**Output:** `state["market_data"]["leaderboard"]`, `state["strategy"]["evaluation_queue"]`

### What it does

Every 50ms:
1. Reads all stocks from SSOT under `market_data` lock
2. Filters out stocks with `ltp <= 0` or below `min_stocks_for_ranking`
3. Sorts by `change_pct` descending → assigns integer ranks (1 = top gainer)
4. Compares current ranks against the previous snapshot to find **overtake events**
5. Applies churn throttle (per-symbol, per-pair, per-category cooldowns)
6. Appends qualifying overtake events to `state["strategy"]["evaluation_queue"]`
7. Updates `state["market_data"]["leaderboard"]` with top/bottom N

### Overtake event dict

```python
{
    "overtaker":            str,   # symbol that moved up in rank
    "overtaken":            str,   # symbol it displaced
    "category":             str,   # "GAINER" or "LOSER"
    "rank_before":          int,
    "rank_after":           int,
    "timestamp":            float, # epoch seconds
    "leaderboard_snapshot": list   # full sorted list at time of event
}
```

### Churn throttle

Prevents excessive signals from rapid rank shuffling:
- `last_symbol_ts[symbol]` — per-symbol cooldown (e.g. 60s)
- `last_pair_ts[(sym_a, sym_b)]` — per-pair cooldown
- `last_by_category[category]` — per-category cooldown

All tracked in `state["strategy"]["state"]["overtake_churn_tracker"]`.

---

## 3. Signal Generator Thread

**File:** `strategy/signal_generator.py`
**Cycle:** Event-driven — drains `evaluation_queue` continuously
**Input:** `state["strategy"]["evaluation_queue"]`
**Output:** `state["signals"]["signal_queue"]` (Queue)

### What it does

For each overtake event dequeued:
1. Runs full entry filter pipeline (see section 4)
2. On all-pass → builds signal dict → `signal_queue.put(signal)`
3. On any-fail → increments `total_rejected`, logs reject reason

### Signal dict

```python
{
    "id":               str,    # "SIG_{epoch_ms}_{symbol}"
    "symbol":           str,    # overtaking stock
    "category":         str,    # "GAINER" | "LOSER"
    "direction":        str,    # "BULLISH" | "BEARISH"
    "option_type":      str,    # "CE" | "PE"
    "strike":           int,
    "instrument_token": str,
    "instrument_key":   str,
    "trading_symbol":   str,
    "ltp":              float,  # option LTP at signal creation
    "spot_price":       float,  # underlying LTP at signal creation
    "overtake_event":   dict,   # source event (for advanced_details)
    "timestamp":        float
}
```

---

## 4. Entry Filter Pipeline

**File:** `strategy/entry_filters.py`
Called by SignalGenerator for every overtake event before emitting a signal.

Filters run in this order — first failure stops the chain:

| # | Filter | Config key | Fail condition |
|---|--------|-----------|----------------|
| 1 | Market hours | `ignore_market_hours` | Outside 09:15–15:30 and flag is False |
| 2 | Max concurrent positions | `positions.max_concurrent` | Active position count ≥ limit |
| 3 | Stock volume | `entry_filters.volume.min_stock_volume` | Stock volume < threshold |
| 4 | Change pct threshold | `entry_filters.change_pct_threshold` | Abs(change_pct) < threshold |
| 5 | Direction/bias | `entry_filters.bias` | Direction result is NEUTRAL |
| 6 | Option volume | `entry_filters.volume.min_option_volume` | Option volume at ATM strike < threshold |
| 7 | ATM strike selection | `instruments.atm_strike_range` | No valid strike found within range |
| 8 | Duplicate position | — | ACTIVE position already exists in same instrument |

### Bias/Direction determination

**Simple mode** (`bias.mode = "simple"`):

Compares CE vs PE premium velocity over `lookback_seconds` (default 30s):
- CE velocity > PE velocity + `threshold` → BULLISH → select CE
- PE velocity > CE velocity + `threshold` → BEARISH → select PE
- Neither → NEUTRAL → reject

Velocity = `(current_ltp - ltp_N_seconds_ago) / ltp_N_seconds_ago * 100`
Historical LTP looked up from module-level ring buffers in `websocket_data.py`.

**Advanced mode** (`bias.mode = "advanced"`):

Weighted composite score across:
- Premium velocity at 1s, 5s, 10s windows (ring buffer lookups)
- Bid/ask imbalance ratio (`bid_qty / ask_qty`)
- Open interest directional delta
- Delta-weighted CE vs PE flow

**Post-settlement mode** (`direction_prediction.mode = "post_settlement_bias"`):

Compares current option premiums against pre-settlement snapshot stored at 09:10:
- `state["market_data"]["pre_settlement_option_premiums"][symbol]`
- If CE expanded more than PE post-settlement → BULLISH
- Populated by `snapshots/pre_market_settlement.py`

---

## 5. Position Worker Threads

**File:** `strategy/position_worker.py`
**Count:** N workers (configured by `positions.workers` or defaults to 2)
**Cycle:** Block on `signal_queue.get()` → run entry → 25ms monitor loop → exit

### Entry phase

```
signal received from signal_queue
         │
         ▼
  [Paper/Hybrid mode]          [Live mode]
  filled_price = current LTP   place_order(LIMIT) → poll get_order_status()
  (simulated fill)             → filled_price from broker response
         │
         ▼
  Create position dict (categorical schema)
  Add to state["positions"]["positions"]  (under positions lock)
```

Paper mode limit price: set to `current_ltp` at signal time (no broker order placed).
Live mode: `order_price = ltp + (spread * aggressive_factor)` for CE buys.
Confirmation: poll `get_order_status()` every 500ms up to `order_confirmation_timeout` seconds.

### Monitor loop (25ms cycle)

```python
while position.status == "ACTIVE" and is_running:
    # Acquire market_data lock for single dict read
    current_ltp = state["market_data"]["options"][sym][opt_type][strike]["ltp"]

    # Update live stats (no lock needed — only this worker writes)
    pnl_pct = (current_ltp - entry_price) / entry_price * 100

    # Exit condition checks (exit_filters.py)
    if pnl_pct <= -stop_loss_pct:       trigger = "STOP_LOSS"
    elif pnl_pct >= take_profit_pct:    trigger = "TARGET"
    elif trailing_sl_hit(position):     trigger = "TRAILING_SL"
    elif hold_time > max_hold_seconds:  trigger = "TIME_EXIT"
    elif after_market_close:            trigger = "MARKET_CLOSE"

    if trigger:
        execute_exit(position, trigger)
        break

    time.sleep(0.025)
```

### Exit phase

```
Exit triggered
      │
      ▼
[Paper/Hybrid]            [Live]
Set exit price =          place_order(SELL LIMIT)
current LTP               → poll status → final fill price
      │
      ▼
position_details.status = "CLOSED"
exit_details populated
position_stats.final_pnl set
      │
      ▼
Acquire positions lock → update pnl totals → release
Append to snapshot_queues["positions_closed_pending"]
```

---

## 6. Exit Condition Module

**File:** `strategy/exit_filters.py`
Called by PositionWorker monitor loop every 25ms.

| Condition | Config key | Logic |
|-----------|-----------|-------|
| Stop-loss | `exit_conditions.stop_loss_pct` | `pnl_pct <= -stop_loss_pct` |
| Take-profit | `exit_conditions.take_profit_pct` | `pnl_pct >= take_profit_pct` |
| Trailing SL activation | `exit_conditions.trailing_sl.activation_pct` | When `pnl_pct >= activation_pct`, set `trailing_sl_active=True`, record `trailing_sl_high` |
| Trailing SL trigger | `exit_conditions.trailing_sl.trail_pct` | `trailing_sl_price = trailing_sl_high * (1 - trail_pct/100)` → exit when LTP drops below |
| Time-based | `exit_conditions.time_based.max_hold_seconds` | Exit after N seconds regardless of PnL |
| Market close | `market.timing.market_close` | Forced exit at 15:30 |
| EOD squareoff | `utils/eod_exit.py` | Called on shutdown: marks all ACTIVE → CLOSED |

---

## 7. Position Schema (All fields written by PositionWorker)

```
state["positions"]["positions"]   ← unified list, filter by position_details.status

position = {
    "position_details": {
        "id":          "POS_{epoch_ms}_{symbol}",
        "status":      "ACTIVE" | "CLOSED" | "FAILED",
        "mode":        "paper" | "hybrid" | "live",
        "category":    "GAINER" | "LOSER",
        "direction":   "BULLISH" | "BEARISH",
        "outcome":     "WIN" | "LOSS" | "BREAKEVEN"  # set on close
    },
    "instrument_details": { symbol, option_type, strike, tokens, lot_size, quantity },
    "entry_details":      { signal_price, order_id, order_price, filled_price, fill_time, status },
    "exit_details":       { trigger, order_id, order_price, filled_price, fill_time, status },
    "position_stats":     { stop_loss_price, take_profit_price, trailing_sl_price,
                            current_ltp, pnl_pct, pnl_inr, final_pnl, OHLC },
    "advanced_details":   { overtake_event, direction_evidence, filter_results, latency }
}
```

---

## 8. Strategy Config Reference

All parameters live in `source/strategy_configs.json`. Hot-reloaded every 30s.

```json
{
  "trading_mode": {
    "mode": "paper"
  },

  "leaderboard": {
    "top_count": 3,
    "bottom_count": 3,
    "min_stocks_for_ranking": 30,
    "exclude_circuit_limits": true,
    "circuit_limit_threshold_pct": 18.0
  },

  "entry_filters": {
    "bias": {
      "mode": "simple",
      "threshold": 0.3,
      "lookback_seconds": 30,
      "smoothing_enabled": false
    },
    "volume": {
      "enabled": true,
      "min_stock_volume": 100000,
      "min_option_volume": 500
    },
    "change_pct_threshold": {
      "enabled": true,
      "min_change_pct": 0.5
    }
  },

  "direction_prediction": {
    "mode": "simple"
  },

  "instrument_selection": {
    "atm_strike_range": 5
  },

  "exit_conditions": {
    "stop_loss_pct": 30.0,
    "take_profit_pct": 50.0,
    "trailing_sl": {
      "enabled": true,
      "activation_pct": 20.0,
      "trail_pct": 10.0
    },
    "time_based": {
      "enabled": true,
      "max_hold_seconds": 1800
    }
  },

  "positions": {
    "max_concurrent": 3,
    "size_lots": 1
  },

  "order_details": {
    "product_type": "I",
    "order_type": "LIMIT",
    "validity": "DAY",
    "aggressive_factor": 1.5
  }
}
```

---

## 9. Data Flow Summary

```
WebSocket ticks
      │
      ▼
state["market_data"]["stocks"]   (WS_DataProcessor writes, market_data lock)
state["market_data"]["options"]
ring_buffers (module-level deque, websocket_data.py)
      │
      ▼ (every 50ms)
Leaderboard thread
  → rank sort → overtake detection → churn filter
  → evaluation_queue.append(event)    (strategy lock)
      │
      ▼ (event-driven)
SignalGenerator thread
  → entry_filters.py pipeline
  → signal_queue.put(signal)          (Queue, thread-safe)
      │
      ▼ (blocks on queue.get())
PositionWorker-N thread
  → entry (paper: simulated | live: broker API)
  → 25ms monitor loop via exit_filters.py
  → exit (paper: simulated | live: broker API)
  → positions lock: update SSOT + PnL + snapshot queue
```
