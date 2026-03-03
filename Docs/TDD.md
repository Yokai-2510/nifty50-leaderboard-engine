# Technical Design Document (TDD)
## Rank Momentum v2 — HFT Options Trading System

---

## 1. System Constraints

| Constraint | Value |
|---|---|
| Language | Python 3.11+ |
| Broker | Upstox v2 API |
| Market | NSE F&O (Nifty 50 options) |
| Max concurrent positions | Configurable (default 4) |
| Leaderboard cycle | 50ms (20 Hz) |
| Position monitor cycle | 25ms (40 Hz) |
| WebSocket feed | Upstox full-mode subscription |
| Order type | LIMIT (entry: ask+slippage, exit: bid−slippage) |
| State store | In-memory Python dict (no database) |
| Thread model | One daemon thread per service |
| Config storage | JSON files (source/) |
| Log library | Loguru |

---

## 2. Module Responsibilities

### 2.1 Entry Point — `main.py`
- Sequential 13-step startup orchestrator
- Starts API server early (step 3) so the GUI can connect before market opens
- Holds the main thread in a `while is_running` loop
- Calls `graceful_shutdown()` after the loop exits

### 2.2 State — `utils/initialize_state.py`
- Single factory function: `initialize_state()` → returns SSOT dict
- Creates all SSOT sections and locks
- `start_session()` — sets `is_running=True`, records `session_started_at`
- Position template: `create_position_template(signal, fill_price, ...)` — categorical schema

### 2.3 Config Loading — `utils/config_loader.py`
- `load_configs(state)` — reads 3 JSON files and merges into `state["config"]`
- Flattens nested JSON into dot-addressable paths for downstream compat
- `build_system_config_from_ssot(state)` — reverse: SSOT → categorical JSON (used by SSOTDump)
- `patch_config(state, config_name, key_path, value)` — atomic dot-path key update under lock

### 2.4 Authentication — `utils/upstox_auth.py`
- `authenticate_upstox(state)` — orchestrates token loading or fresh login
- Token cache: `source/access_token.json` (auto-refreshed daily)
- Token expiry: 3:30 AM next day; `token_expiry_buffer_min=5` safety buffer
- Fresh login: Playwright headless browser → Upstox login page → OTP → token extracted from redirect

### 2.5 WebSocket Service — `services/websocket_service.py` + `data_management/websocket_setup.py` + `data_management/websocket_data.py`

**Thread: WS_IO**
- Upstox WebSocket client (protobuf feed)
- Subscribes to all Nifty 50 stock instruments + their options
- Writes raw feed data to `state["market_data"]["_raw_feeds"]`
- Heartbeats to `state["system"]["heartbeats"]["websocket_io"]` every tick

**Thread: WS_DataProcessor**
- Reads from `_raw_feeds`
- Updates `state["market_data"]["stocks"][symbol]`: ltp, prev_close, open, high, low, volume, change_pct
- Updates `state["market_data"]["options"][symbol][CE|PE][strike]`: ltpc, depth, oi, volume
- Maintains **Smart Snapshot ring buffers** per option instrument:
  ```
  {instrument_key: {
    current:  { ltp, oi, volume, depth_pressure },
    lookback: { ltp, oi, volume },
    _history: deque(maxlen=lookback_seconds * capture_interval_seconds),
    _last_cap: float,           # last capture timestamp
    metrics:  {
      velocity_pct:     float,  # (current - lookback) / lookback * 100
      iv_delta:         float,  # IV change from lookback
      depth_pressure:   float,  # composite buy/sell depth ratio
      valid:            bool    # True when buffer has sufficient history
    }
  }}
  ```
- Ring buffer metrics are pre-computed and stored ready for direction_prediction

### 2.6 Instruments — `data_management/instruments_manager.py`
- `fetch_master_contract(state)` — downloads NSE master.json.gz from Upstox CDN (cached)
- `build_instrument_maps(state)` — for each Nifty 50 symbol:
  - Finds the equity token (NSE_EQ segment)
  - Finds CE + PE option strikes: ATM ± `atm_strike_range` (default 6) for nearest weekly expiry
  - Populates `state["market_data"]["options"][symbol][CE|PE][strike] = {...option_data...}`
  - Builds WebSocket subscription list

### 2.7 Leaderboard — `data_management/leaderboard.py`
- Thread: `Leaderboard`, cycle: 50ms
- **Hot path — no I/O, minimal locking**
- Each cycle:
  1. Read all stock LTPs under `locks["market_data"]`
  2. Compute `change_pct = (ltp - prev_close) / prev_close * 100`
  3. Filter circuit-limit stocks (`|change_pct| >= circuit_limit_threshold_pct`)
  4. Filter suspended stocks (volume == 0)
  5. Sort by `change_pct` → top N gainers + bottom N losers
  6. Detect rank-1 overtakes (new #1 ≠ previous #1)
  7. Write leaderboard + append overtake to `state["strategy"]["evaluation_queue"]`
- Heartbeats to `state["system"]["heartbeats"]["leaderboard"]`

### 2.8 Signal Generator — `strategy/signal_generator.py`
- Thread: `SignalGenerator`, cycle: same as leaderboard (50ms)
- Each cycle:
  1. `update_direction_metrics()` — compute bias for all symbols
  2. `_try_bootstrap()` — once at market open, emit signals for #1 gainer + #1 loser
  3. `_process_overtake_queue()` — drain PENDING items, run entry filters, emit signals
- On accepted signal: write to `signals_summary.csv` + push to `signal_queue`
- On rejected signal: write rejection row to CSV
- Cleans up PROCESSED/REJECTED items from eval queue every 10s

### 2.9 Entry Filters — `strategy/entry_filters.py`
- `evaluate_entry(state, symbol, category, overtake) → EntryDecision`
- Filters applied in order (each can veto):

| Filter | Config Key | What it checks |
|---|---|---|
| `bootstrap_orders` | `entry_filters.bootstrap_orders` | Not used in overtake path (bootstrap-only) |
| `change_pct_threshold` | `entry_filters.change_pct_threshold` | Stock moved enough from prev_close |
| `discard_overtakes` | `entry_filters.discard_overtakes` | Not a pair flip; cooldown periods respected |
| `spread` | `entry_filters.spread` | Option bid/ask spread within limit |
| `volume` | `entry_filters.volume` | Minimum stock + option volume |
| `premium` | `entry_filters.premium` | Option LTP within acceptable range |
| `direction_prediction` | `direction_prediction.*` | Resolve CE/PE, check conflict gate |

- Returns `EntryDecision(passed, option_type, strike, option, reject_reason)`

### 2.10 Direction Prediction — `strategy/direction_prediction.py`
- `predict_direction(state, symbol, category, option_ring_buffers) → (option_type, direction)`
- Three modes:

| Mode | Algorithm |
|---|---|
| `basic` | GAINER→CE, LOSER→PE (no market data analysis) |
| `post_settlement_bias` | Compare current CE/PE ATM LTP vs 09:09 snapshot. Larger rise wins |
| `ring_buffer_bias` | Read pre-computed `velocity_pct` from smart snapshots. CE vs PE velocity differential |

- **Smoothing**: optional majority-vote over last N bias readings (configurable periods)
- **Conflict gate**: if `reject_on_conflict=true`, reject GAINER+BEARISH or LOSER+BULLISH
- **Neutral fallback**: if NEUTRAL and `allow_neutral=true`, use category default (GAINER→CE)
- `update_direction_metrics()` — runs every cycle, updates `state["strategy"]["market_metrics"]["symbol_metrics"]`

### 2.11 Instrument Selection — `strategy/instrument_selection.py`
- `select_instrument(state, symbol, option_type, ...) → option_dict`
- Two modes:

| Mode | Algorithm |
|---|---|
| `custom` | ATM ± `strike_offset` strikes |
| `dynamic` | Score ATM ± `candidate_range` strikes by velocity_weight, imbalance_weight, volume_weight; pick highest score |

- Entry price: `best_ask + slippage_buffer_pct`
- Exit price: `best_bid - slippage_buffer_pct`

### 2.12 Order Management — `strategy/order_management.py`
- `place_entry_order(state, signal, worker_id) → position | None`
  - Paper: compute fill price, create position dict, mark ACTIVE
  - Live: POST to Upstox order API, poll for fill confirmation (up to `confirmation_timeout_seconds`)
  - Creates full position dict using `create_position_template()`
- `place_exit_order(state, position, worker_id) → bool`
  - Paper: compute exit fill, mark filled
  - Live: POST exit order, poll for confirmation (up to `exit_timeout_seconds`, `exit_retry_attempts` retries)

### 2.13 Exit Conditions — `strategy/exit_condition.py`
- `evaluate_exit_criteria(position, exits_cfg) → (triggered: bool, trigger_name: str)`
- Priority order (first hit wins):

| Priority | Name | Condition |
|---|---|---|
| 1 | `STOP_LOSS` | `pnl_pct <= stop_loss.percentage` |
| 2 | `TARGET` | `pnl_pct >= target.percentage` |
| 3 | `TRAILING_TARGET` | Armed at `activation_pct`; exits when LTP pulls back from peak by `extend_distance_pct` or hits `max_extension_pct` |
| 4 | `TRAILING_STOP` | Armed at `activation_pct`; trails `trail_distance_pct` below peak |
| 5 | `TIME_EXIT` | `holding_time_seconds >= holding_seconds` |
| 6 | `EOD_SQUAREOFF` | Current time >= `square_off_time` |

- `update_trailing_sl(position, cfg)` — called every monitor cycle; adjusts TSL level upward only
- `update_trailing_target(position, cfg)` — adjusts trailing target level; never resets down

### 2.14 Position Evaluation — `strategy/position_evaluation.py`
- Thread per slot: `PositionEval-{i}`, monitor cycle: 25ms
- Full lifecycle owner:
  1. Block on `signal_queue.get(timeout=0.5)` (yields CPU when idle)
  2. Gate: reject if symbol already ACTIVE (`_is_position_active`)
  3. Place entry order → if None (failed), continue to next signal
  4. Monitor loop: snapshot market data once per cycle → update feed → check exits
  5. On exit triggered: place exit order → break out of monitor
  6. `cleanup_position()`: finalize PnL, update portfolio stats, mark CLOSED, queue snapshot

### 2.15 Background Service — `services/background_service.py`

**Thread: Background** (10s cycle)
- Capital sync: `get_capital()` → `state["capital"]`
- System status file: writes `system_status.json` every 10s

**Thread: SSOTDump** (60s cycle, configurable)
- Writes `state["config"]["strategy"]` → `source/strategy_configs.json`
- Reconstructs + writes system config sections → `source/system_configs.json`
- Preserves `data.paths` in system config (those are runtime absolute paths)

**Thread: LivePositions** (1s cycle, live mode only)
- Polls `GET /v2/portfolio/short-term-positions`
- For each ACTIVE position: syncs `broker_pnl`, `broker_unrealised`, `broker_last_price`
- Manual close detection: if broker qty=0 and no exit_order_id → set `trigger=MANUAL`

### 2.16 Snapshot Service — `services/snapshot_service.py`
- Thread: `Snapshot`, dynamic sleep (0.5–5s)
- Time-based triggers (fire once per day):
  - 08:55: pre-market leaderboard → `pre_settlement.csv`
  - 09:09: post-settlement option premiums → `post_settlement.csv` + populate `state["market_data"]["pre_settlement_option_premiums"]`
  - 09:15: market open leaderboard → `market_open.csv`
  - 15:30: EOD leaderboard → `EOD.csv`
- Event-based: drain `state["snapshot_queues"]["positions_closed_pending"]` → write position CSV
- Live leaderboard: overwrite `live_leaderboard.csv` every 1s during NSE hours (09:00–15:35)

### 2.17 API Server — `services/api_server.py`
- FastAPI + uvicorn, starts at step 3 (before auth) so GUI can connect early
- All SSOT reads acquire the appropriate section lock
- Config write: `PATCH /config/live/{name}` calls `patch_config()` → atomic dot-path update
- Auth: `POST /auth/login` checks against `gui_auth.username/password` in system_configs
- Thread-safe through FastAPI's async + explicit SSOT locks

### 2.18 Google Sheets Service — `services/google_sheets_service.py`
- Thread: `GoogleSheets`, 2s cycle
- Uses `gspread` library with service account JSON credentials
- Writes 9 tabs: Dashboard, Active_Positions, Closed_Positions, Live_Leaderboard, Pre_Settlement, Post_Settlement, Market_Open, EOD, Overtake_Logs
- Crash recovery: on reconnect, checks existing tab data before rewriting one-time tabs
- Rate-limited to avoid Google API quota exhaustion

### 2.19 Terminal Display — `utils/terminal_display.py`
- Thread: `TerminalDisplay`, 3s cycle
- Configurable sections: system, capital, leaderboard, signals, positions, pnl, heartbeats
- Clears terminal and re-renders on each cycle

### 2.20 Broker Layer — `brokers/upstox/`

| Module | Function |
|---|---|
| `auth.py` | OAuth2 PKCE flow, Playwright automation |
| `orders.py` | Place + modify + cancel orders; `POST /v2/order/place` |
| `positions.py` | `GET /v2/portfolio/short-term-positions` |
| `capital.py` | `GET /v2/user/get-funds-and-margin` |
| `websocket.py` | Upstox protobuf WebSocket client |
| `instruments.py` | `GET /v2/market-quote/ohlc` and master contract parsing |
| `rate_limiter.py` | Token-bucket rate limiter (20 req/s order, 20 req/s position) |

---

## 3. Position Schema (Categorical)

Every position in `state["positions"]["positions"]` has this exact structure:

```python
{
  "position_details": {
    "id":                str,   # "POS_{epoch_ms}_{symbol}"
    "status":            str,   # ACTIVE | CLOSED | FAILED
    "mode":              str,   # paper | live
    "outcome":           str,   # WIN | LOSS | BREAKEVEN (set on close)
    "created_at_epoch":  float,
    "created_at_ist":    str,
    "closed_at_epoch":   float,
    "closed_at_ist":     str,
  },
  "instrument_details": {
    "symbol":           str,    # e.g. "RELIANCE"
    "option_type":      str,    # CE | PE
    "strike":           float,
    "instrument_key":   str,    # Upstox instrument key
    "instrument_token": str,
    "trading_symbol":   str,    # e.g. "RELIANCE24JAN1400CE"
    "lot_size":         int,
    "quantity":         int,    # lots * lot_size
    "lots":             int,
    "expiry":           str,
  },
  "entry_details": {
    "signal_id":          str,
    "signal_time_epoch":  float,
    "order_id":           str,
    "order_price":        float,
    "filled_price":       float,
    "fill_time_epoch":    float,
    "fill_time_ist":      str,
    "fill_confirmed":     bool,
    "slippage_pct":       float,
  },
  "exit_details": {
    "trigger":            str,   # STOP_LOSS | TARGET | TRAILING_STOP | TRAILING_TARGET | TIME_EXIT | EOD_SQUAREOFF | MANUAL
    "trigger_price":      float,
    "trigger_time_epoch": float,
    "trigger_time_ist":   str,
    "order_id":           str,
    "filled_price":       float,
    "fill_time_epoch":    float,
    "fill_time_ist":      str,
    "fill_confirmed":     bool,
  },
  "position_stats": {
    "current_ltp":          float,
    "current_spot":         float,
    "peak_price":           float,
    "lowest_price":         float,
    "pnl":                  float,
    "pnl_pct":              float,
    "pnl_realistic":        float,
    "final_pnl":            float,
    "final_pnl_pct":        float,
    "final_pnl_realistic":  float,
    "broker_pnl":           float,   # live mode only
    "broker_unrealised":    float,
    "broker_last_price":    float,
    "charges_simulated":    float,
    "holding_time_seconds": float,
    "max_favorable_move":   float,
    "max_adverse_move":     float,
    "price_updates_count":  int,
    "tsl_level":            float,   # current trailing stop level
    "tsl_armed":            bool,
    "trailing_target_level": float,
    "trailing_target_armed": bool,
    "holding_ohlc": { "open", "high", "low", "close", "open_time_epoch", ... }
  },
  "advanced_details": {
    "bias_data":           dict,
    "overtake_data":       dict,
    "option_snapshot":     dict,
    "broker_position_data": dict,
    "exit_slippage":       float,
    "latency": {
      "signal_create_epoch":     float,
      "entry_order_epoch":       float,
      "entry_fill_epoch":        float,
      "exit_trigger_epoch":      float,
      "exit_order_epoch":        float,
      "exit_fill_epoch":         float,
      "signal_to_fill_ms":       float,
      "trigger_to_exit_fill_ms": float,
      "total_holding_ms":        float,
    }
  }
}
```

---

## 4. Config Architecture

### Flat vs Nested Keys
- JSON files use nested dicts (categorical, human-readable)
- `config_loader.py` flattens some keys for downstream compatibility
- Strategy config stays nested: `state["config"]["strategy"]["exit_conditions"]["stop_loss"]["percentage"]`
- System config is partially flattened: `state["config"]["timing"]`, `state["config"]["api"]`, `state["config"]["paths"]`

### Live Config Patching
- Key path format: `"section.subsection.field"` e.g. `"exit_conditions.stop_loss.percentage"`
- For strategy: patch navigates `state["config"]["strategy"]`
- For system: patch navigates the system config namespace
- All patches are atomic (under `locks["config"]`)

### SSOT → JSON Dump (SSOTDump thread)
- Dumps every 60s (configurable)
- Preserves `data.paths` section from the existing file (these are runtime-resolved absolute paths)
- Allows GUI config changes to persist across restarts without a separate write call

---

## 5. Key Design Decisions

### Why SSOT dict and not a database?
- Sub-millisecond access needed for 25ms position monitor and 50ms leaderboard
- No query language overhead
- SQLite locking would add latency on the hot path
- Session is bounded to one trading day — in-memory is sufficient

### Why daemon threads and not async?
- Position monitor needs guaranteed CPU time every 25ms — asyncio's event loop can starve under load
- Each position worker independently blocks on its signal queue — natural thread isolation
- Mix of blocking I/O (broker API calls) and tight loops (exit checks) — threads are cleaner than hybrid async

### Why in-process API server (FastAPI)?
- GUI needs to read the full SSOT (position details, live PnL, configs)
- Avoids IPC complexity (pipes, shared memory)
- FastAPI/uvicorn runs as a separate thread pool inside the process — shares memory with the SSOT

### Why separate entry_filters from signal_generator?
- Testability: `evaluate_entry()` can be unit-tested independently
- `entry_filters.py` owns all the "should we trade this?" logic
- `signal_generator.py` owns the "when do we check?" loop orchestration

### Why N identical PositionEval threads instead of one?
- Each thread blocks on `signal_queue.get(timeout=0.5)` — effectively a thread pool
- N = `max_positions` — so we can have N positions simultaneously, each monitored in its own thread at 25ms
- No worker task queue needed — the signal_queue is the work queue

---

## 6. Error Handling Policy

| Layer | Error Handling |
|---|---|
| Hot path (Leaderboard, PositionEval) | try/except → log → sleep(0.5) → continue |
| Order placement | try/except → log → return None (position not created) |
| Broker API calls | timeout enforced + try/except → log → return None |
| WebSocket disconnect | Auto-reconnect with backoff |
| GSheets errors | log + sleep `reconnect_retry_seconds` + retry |
| System checkup failures | warn-only, not fatal |
| Auth failure | Fatal — process exits with error message |
| Config file parse error | Fatal — process exits with error message |

---

## 7. Performance Targets

| Metric | Target |
|---|---|
| Leaderboard cycle | 50ms |
| Signal detection to signal_queue | < 100ms |
| Entry order placed (paper) | < 1ms |
| Entry order confirmed (live) | < 3s (timeout) |
| Exit trigger to order sent | < 25ms (one monitor cycle) |
| Exit order confirmed (live) | < 30s (timeout, 3 retries) |
| SSOT lock hold time | < 1ms per section |
| API response time (/status) | < 50ms |
