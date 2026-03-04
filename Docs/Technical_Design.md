# Technical Design Document

## Vijay Trading System — Rank Overtake Momentum Engine

**Target:** Nifty 50 options, NSE, via Upstox v2 API
**Deployment:** Local machine or cloud VM (Mumbai region)
**Last Updated:** 2026-02-27

---

## 1. System Overview

The Vijay Trading System is a production-grade, low-latency algorithmic trading engine for Nifty 50 options. It implements a **Rank Overtake Momentum** strategy: when a stock's percentile rank in the Nifty 50 leaderboard is overtaken by another stock, the overtaking movement is evaluated for a directional options trade.

**Key design targets:**
- Sub-10ms from overtake event detection to order placement
- No message drops at 200+ WebSocket ticks/second
- Full paper-mode testability outside market hours
- Production crash recovery (session restore, broker reconciliation)
- Hot configuration reload without restart

---

## 2. Critical Technical Challenges and Solutions

### 2.1 WebSocket Throughput

**Problem:** Processing data inside WebSocket callbacks blocks the network thread, causing message drops at 600+ messages/second (50 stocks × 3 option strikes × 4 ticks/second).

**Solution: Dual-Thread Queue Architecture**

```
WS_IO thread (network):
  on_message() → queue.put((timestamp, raw_message))    # O(1), <1μs

WS_DataProcessor thread (worker):
  queue.get() → parse → update SSOT                     # Blocks here when idle
```

The network thread never blocks. The processor thread absorbs burst traffic via a queue buffer (1000 messages ≈ 1.6s at 600 msg/s). No message loss under normal conditions.

---

### 2.2 O(1) Historical Price Lookup

**Problem:** Direction analysis requires premium velocity over 1s, 5s, and 10s windows. Scanning a time-indexed list is O(N) — unacceptable at HFT rates.

**Solution: Ring Buffers with Binary Search**

```python
_ring_buffers: dict[str, deque]   # per instrument_key, deque(maxlen=300)
# Each entry: (epoch_float, ltp_float)
```

- `deque(maxlen=300)` auto-discards oldest entries when full
- Buffer holds ~120s of ticks at 2.5 ticks/second per instrument
- Velocity lookup: binary search on timestamp → O(log N) worst case, O(1) average for recent windows
- Module-level dict in `websocket_data.py` — not in SSOT (not serializable, not shared across modules)

---

### 2.3 Lock-Free Hot Path

**Problem:** Adding locks on `market_data` during the signal generation hot path would introduce contention between 4+ threads.

**Solution: Read-then-snapshot pattern**

```python
# PositionWorker monitor loop (25ms):
with state["locks"]["market_data"]:
    ltp = state["market_data"]["options"][symbol][opt_type][strike]["ltp"]
# No lock held during SL/TP calculation or exit decision
```

Lock is held for a single dict read — microseconds. All calculations happen outside the lock. The leaderboard thread uses the same pattern for its 50ms loop.

---

### 2.4 Categorical Position Schema

**Problem:** A flat position dict mixes identity, instrument, entry, exit, and stats fields into one namespace, making it fragile and ambiguous.

**Solution: 6-Category Position Dict**

All positions use exactly 6 top-level keys:

| Category | Fields |
|----------|--------|
| `position_details` | id, status, mode, category, direction, outcome, timestamps |
| `instrument_details` | symbol, option_type, strike, tokens, lot_size, quantity |
| `entry_details` | signal context, order id, limit price, fill price, fill time |
| `exit_details` | exit trigger, order id, limit price, fill price, fill time |
| `position_stats` | SL/TP/TSL levels, current LTP, live PnL%, PnL₹, OHLC |
| `advanced_details` | overtake evidence, direction evidence, filter results, latency, API responses |

All positions (ACTIVE, CLOSED, FAILED) live in a single unified list:
```python
state["positions"]["positions"]  # filter by position_details.status
```

No separate lists for active/closed — single source prevents count drift.

---

### 2.5 Options Limit Order Execution

**Problem:** NSE Nifty options have no market order type. Limit orders must be priced aggressively to fill quickly, and fill confirmation requires polling the broker API.

**Solution: Aggressive Limit Pricing + Confirmation Loop**

- Entry: `limit_price = ltp + (spread * aggressive_factor)` for CE buys
- Exit: `limit_price = ltp - (spread * aggressive_factor)` for CE sells
- Confirmation: poll `GET /v2/order/details` every 500ms, up to `confirmation_timeout` seconds
- On timeout: log as `TIMEOUT`, position remains ACTIVE (position worker continues monitoring)
- On rejection: mark position `FAILED`, increment `total_entries_rejected`

Rate limiting: `api_state` in SSOT tracks requests per second against `order_rate_limit` (default 20/s).

---

## 3. Architecture Layers

```
┌──────────────────────────────────────────────────────────────┐
│                         main.py                              │
│            (linear orchestrator — no business logic)         │
└──────────────────────┬───────────────────────────────────────┘
                       │ starts
          ┌────────────┼─────────────────────────┐
          │            │                         │
    ┌─────▼──────┐ ┌───▼───────┐ ┌──────────────▼──────────┐
    │  Data Layer│ │ Strategy  │ │    Infrastructure        │
    │            │ │  Layer    │ │                          │
    │ WS_IO      │ │ Leaderboard│ │ Background (capital,    │
    │ DataProc   │ │ SignalGen  │ │   hot reload, status)   │
    │            │ │ N×Position│ │ Snapshot (time-based)   │
    │            │ │ Worker    │ │ Google Sheets (9 tabs)  │
    │            │ │           │ │ API Server (FastAPI)    │
    │            │ │           │ │ Display (terminal)      │
    └─────┬──────┘ └───┬───────┘ └──────────────┬──────────┘
          │            │                         │
          └────────────┼─────────────────────────┘
                       │ read/write via RLock
              ┌────────▼────────┐
              │  SSOT (state)   │
              │  + 7 RLocks     │
              └─────────────────┘
                       │ read
              ┌────────▼────────┐
              │  Broker Layer   │
              │ (Upstox v2 API) │
              └─────────────────┘
```

---

## 4. Strategy Engine Detail

### 4.1 Leaderboard Engine (`strategy/leaderboard.py`)

Runs every 50ms. Reads all `stocks` from SSOT under `market_data` lock.

```
All Nifty 50 stocks (sorted by change_pct)
         │
         ▼
   Rank Assignment (1 = top gainer, 50 = top loser)
         │
         ▼
   History Comparison (previous snapshot)
         │
         ▼
   Overtake Detection: rank[A] > rank[B] (now) && rank[A] < rank[B] (prev)
         │
         ▼
   Churn Throttle:
     - per-symbol cooldown
     - per-pair cooldown
     - per-category cooldown
         │
         ▼
   evaluation_queue.append(overtake_event)
```

Overtake event dict:
```python
{
    "overtaker": symbol,      # stock that moved up
    "overtaken": symbol,      # stock it passed
    "category":  "GAINER"|"LOSER",
    "rank_before": int,
    "rank_after":  int,
    "timestamp":   float,
    "leaderboard_snapshot": list
}
```

### 4.2 Signal Generation (`strategy/signal_generator.py`)

Drains `evaluation_queue`. For each overtake event, runs the entry filter pipeline:

```
1. Market hours check        (is_market_active() / ignore_market_hours)
2. Max concurrent cap        (count ACTIVE positions < max_concurrent)
3. Stock volume filter       (stock["volume"] > min_stock_volume)
4. Change pct threshold      (change_pct > min_change_pct)
5. Bias/direction check      (entry_filters.py → "BULLISH"|"BEARISH"|"NEUTRAL")
6. Option volume filter      (option["volume"] > min_option_volume)
7. ATM strike selection      (find nearest ≤5% OTM strike)
8. Duplicate check           (no existing ACTIVE position in same instrument)
```

On all-pass → build signal dict → `signal_queue.put(signal)`
On any-fail → increment `total_rejected`, log reject reason

### 4.3 Bias Direction Engine (`strategy/entry_filters.py`)

Determines trade direction from real-time option premium data:

**Simple mode:** Compare CE vs PE premium velocity over `lookback_seconds` (default 30s).
- CE velocity > PE velocity + threshold → BULLISH → buy CE
- PE velocity > CE velocity + threshold → BEARISH → buy PE
- Neither → NEUTRAL → reject

**Advanced mode:** Weighted composite score across:
- Premium velocity (dLTP/dt) at 1s, 5s, 10s windows
- Bid/ask imbalance ratio
- Open interest direction
- Delta-weighted directional flow

**Post-settlement mode** (`post_settlement_bias`): Compares current option premiums against pre-settlement snapshot (`pre_settlement_option_premiums` populated at 09:10). Options that have expanded post-settlement indicate direction.

### 4.4 Position Worker (`strategy/position_worker.py`)

N workers block on `signal_queue.get()`. Each worker runs the full position lifecycle:

**Entry phase:**
```
Paper:  filled_price = current_ltp (simulated)
Live:   place_order() → poll get_order_status() → filled_price from broker
```

**Monitor loop (25ms):**
```
Read current_ltp (under market_data lock, single dict access)
Check stop_loss_price     → if hit: exit with trigger "STOP_LOSS"
Check take_profit_price   → if hit: exit with trigger "TARGET"
Update trailing_sl_price  → if trailing_sl_active: raise floor
Check trailing_sl_price   → if hit: exit with trigger "TRAILING_SL"
Check time_exit_seconds   → if exceeded: exit with trigger "TIME_EXIT"
Check market_close        → if after 15:30 and is_running: exit with trigger "MARKET_CLOSE"
Update position_stats     → current_ltp, pnl_pct, pnl_inr, high_ltp, low_ltp
```

**Exit phase:**
```
Paper:  simulate exit at current_ltp
Live:   place_order(side=SELL) → poll status → final_pnl from fill price
On close: update positions lock → update pnl totals → append to snapshot_queues
```

---

## 5. Data Acquisition

### 5.1 Instrument Setup

At startup, `instruments_manager.py`:
1. Downloads `master.json.gz` from Upstox instruments endpoint (or uses cache if `force_fetch=false`)
2. Filters for all 50 Nifty symbols in `NSE_EQ` segment → builds stock token map
3. For each symbol, finds all `NSE_FO` options within `atm_strike_range` (default ±5 strikes) → builds option token map
4. Result: ~50 stocks + ~300 option contracts subscribed to WebSocket

### 5.2 WebSocket Subscription

`websocket_setup.py` subscribes to all instrument tokens in `full` mode (OHLC + LTP + volume + OI + bid/ask). Heartbeat every 30s. On disconnect: auto-reconnect with exponential backoff.

### 5.3 Pre-Market Data

`snapshots/pre_market_settlement.py` fires at 09:10 (±30s window):
- Reads all option LTPs from SSOT → stores in `pre_settlement_option_premiums`
- Reads leaderboard → stores `top_gainer_pct` / `top_loser_pct`
- Writes CSV snapshot to disk
- These values are used by `post_settlement_bias` direction mode and `auto_premarket` change_pct threshold

---

## 6. Configuration Architecture

### 6.1 Two-File Config Design

**`system_configs.json`** — infrastructure, timing, paths, services. Rarely changed. No hot reload.

**`strategy_configs.json`** — all strategy logic parameters. Hot-reloaded every 30s (mtime-based).

### 6.2 Hot Reload

`background_service.py` checks `os.path.getmtime("source/strategy_configs.json")` every 30s.

If mtime changed since last check:
1. Parse JSON
2. Validate required keys (`trading_mode`, `leaderboard`, `entry_filters`, `exit_conditions`, `positions`)
3. Acquire `config` lock
4. Replace `state["config"]["strategy"]` with new values
5. Release lock

Hot path threads read config at the top of each loop iteration — picks up new values naturally without restart.

### 6.3 Config Loader Mapping

`config_loader.py` maps the 9-section categorical `system_configs.json` to flat `state["config"]` keys that downstream modules expect:

```python
# Example mappings:
state["config"]["api"]        ← system_configs["broker"]["api"]
state["config"]["timing"]     ← system_configs["market"]["timing"]
state["config"]["ignore_market_hours"] ← system_configs["market"]["ignore_market_hours"]
state["config"]["paths"]      ← _build_runtime_paths(system_configs["data"]["paths"])
state["config"]["hot_reload"] ← system_configs["services"]["hot_reload"]
```

---

## 7. External Integrations

### 7.1 Upstox REST API (v2)

| Operation | Endpoint | Auth |
|-----------|----------|------|
| Place order | `POST /v2/order/place` | Bearer token |
| Order status | `GET /v2/order/details?order_id=` | Bearer token |
| Exit all positions | `POST /v2/order/positions/exit` | Bearer token |
| Get positions | `GET /v2/portfolio/positions` | Bearer token |
| Get margins | `GET /v2/user/fund-margin` | Bearer token |
| Instruments | `GET /v2/instruments` | Public |

Authentication: OAuth2 PKCE flow. Token cached in `source/credentials.json`. Auto-refreshed at `token_reset_time` (default 03:30 IST). Playwright automates the TOTP 2FA if headless login is configured.

### 7.2 Upstox WebSocket (v2)

- Protocol: WebSocket (authenticated with OAuth token)
- Subscription: `full` mode (LTP + OHLC + volume + OI + bid/ask)
- Message format: Protobuf-encoded (decoded by Upstox SDK)
- Rate: ~200-600 messages/second during market hours

### 7.3 Google Sheets API

- Auth: Service account (`source/google_credentials.json`) via `google-auth` library
- Scope: `spreadsheets` + `drive` (for spreadsheet creation)
- 9 tabs updated on configurable interval (default 2s)
- Live tabs (Dashboard, Active, Closed, Live Leaderboard, Overtake Logs): updated every cycle
- One-time tabs (Pre/Post Settlement, Market Open, EOD): written once per session
- Crash recovery: reads existing row count before writing one-time tabs

### 7.4 REST API Server (FastAPI)

Optional service (`api_server.enabled=false` by default). Enables GUI integration.

**Auth:** `POST /auth/login` validates `{username, password}` against `gui_auth` in `system_configs.json`. Defaults: `admin` / `trading123`. Set `gui_auth.username` and `gui_auth.password` in `system_configs.json` to override.

| Endpoint | Method | Returns |
|----------|--------|---------|
| `/auth/login` | POST | `{ok: true}` or HTTP 401 |
| `/health` | GET | `{status, is_running, instance_id, timestamp}` |
| `/status` | GET | `{is_running, mode, session_date, heartbeats, active_positions, closed_positions, pnl, capital}` |
| `/positions` | GET | Positions list + count (query: `?status_filter=ACTIVE\|CLOSED\|all`) |
| `/config/file/{name}` | GET | Raw JSON config file (`strategy`, `system`, `credentials`) |
| `/config/file/{name}` | POST | Write full JSON config file + update SSOT |
| `/config/live/{name}` | PATCH | Update single dot-path key in SSOT + file (`{key_path, value}`) |
| `/test/connectivity` | GET | `{backend, upstox, google_sheets}` boolean checks |
| `/control/start` | POST | Resume trading (`trading_active=True`) |
| `/control/stop` | POST | Pause trading (`trading_active=False`) |
| `/control/shutdown` | POST | Graceful shutdown (`is_running=False`) |
| `/control/restart` | POST | Request restart |
| `/control/exit_positions` | POST | Exit all active positions immediately |
| `/logs/files` | GET | List of log files (path, size, mtime) |
| `/logs/content` | GET | Log lines with level/search/tag filter |

`StateBroadcaster` thread serializes SSOT every 3s (acquires per-section locks, skips non-serializable objects). REST responses serve from this cached snapshot — never block on live SSOT reads.

---

## 8. Startup Sequence

```
main()
  │
  ├─ initialize_state()           → SSOT dict + 7 RLocks
  ├─ load_configs()               → state["config"] populated
  ├─ setup_runtime_schema()       → data/{date}/ dirs created
  ├─ clear_today_data()           → optional wipe (time-windowed)
  ├─ setup_logging()              → loguru file + console handlers
  ├─ register_signal_handlers()   → SIGINT/SIGTERM → is_running=False
  ├─ authenticate_upstox()        → token loaded or playwright 2FA
  ├─ fetch_nifty_50()             → 50 symbols loaded
  ├─ fetch_master_contract()      → master.json.gz downloaded/cached
  ├─ build_instrument_maps()      → token maps in SSOT
  ├─ restore_session()            → positions loaded, stats rebuilt
  ├─ cleanup_old_data()           → old data/{date}/ folders deleted
  ├─ start_session()              → is_running=True, start time recorded
  ├─ start_websocket_service()    → WS_IO + DataProcessor started
  ├─ sleep(3)                     → wait for initial market data
  ├─ run_system_checkup()         → health checks + optional close-on-startup
  ├─ run_startup_diagnostics()    → print capital/positions if enabled
  ├─ start_strategy_service()     → Leaderboard + SignalGen + PositionWorkers
  ├─ start_snapshot_service()     → time-based snapshot thread
  ├─ start_background_service()   → capital sync + hot reload + status
  ├─ start_google_sheets_service()→ 9-tab sync thread
  ├─ start_api_server()           → FastAPI + uvicorn (if enabled)
  ├─ start_display_service()      → terminal dashboard thread
  │
  └─ while is_running: sleep(1)
       │
       └─ graceful_shutdown()
            ├─ exit_all_positions_eod()
            ├─ save_session_state()
            ├─ write system_status.json
            └─ print session summary
```

---

## 9. Shutdown and Crash Recovery

### 9.1 Graceful Shutdown (SIGINT/SIGTERM)

1. `is_running = False` → all daemon thread loops exit
2. `exit_all_positions_eod()`:
   - Paper: mark all ACTIVE positions CLOSED with `EOD_SQUAREOFF` trigger at current LTP
   - Live: `POST /v2/order/positions/exit` then mark CLOSED
3. `save_session_state()` → write `session_state.json` with full positions list
4. Write `system_status.json` with `{is_running: false, shutdown_at, pnl, positions_count}`
5. Print runtime summary

### 9.2 Session Restore

On restart with `resume_on_restart=true`:
1. Load `session_state.json` from today's data directory
2. Restore positions list to SSOT
3. Rebuild portfolio stats (realized PnL, win_rate, avg_win/loss) from CLOSED positions
4. Live mode: call `get_positions()` → if broker shows qty=0 for ACTIVE position → mark MANUAL close

### 9.3 Close on Startup

If `close_positions_on_startup=true` in `services.resume`:
- After system checkup: all ACTIVE positions are immediately closed at current LTP
- Useful for clean-slate restarts without carrying over open risk

---

## 10. Data Persistence

### 10.1 Directory Structure

```
data/
├── cache/                           # Never deleted
│   ├── ind_nifty50list.csv          # Nifty 50 symbols (daily fetch if force_fetch=true)
│   ├── master.json.gz               # Upstox instruments (daily fetch if force_fetch=true)
│   └── auth_token.json              # Cached OAuth token
│
└── {YYYY-MM-DD}/                    # Today's session data
    └── strategies/
        └── {strategy_id}/
            ├── logs/                # loguru rotating log files
            ├── orders/              # Per-order API response JSON
            ├── snapshots/           # Position closed JSON + leaderboard CSVs
            ├── analysis/            # Signal analysis files
            ├── api_logs/            # API request/response logs
            └── session_state.json   # Full SSOT positions list (for restore)
```

Old `data/{date}/` directories are deleted after `retention_days` (default 30) by `data_cleanup.py`.

### 10.2 Snapshot Files

| File | Format | Written by |
|------|--------|-----------|
| `pre_market_09_08.csv` | CSV | `pre_market_leaderboard.py` |
| `pre_market_settlement_09_10.csv` | CSV | `pre_market_settlement.py` |
| `market_open_09_15.csv` | CSV | `market_open_leaderboard.py` |
| `eod_15_30.csv` | CSV | `eod_leaderboard.py` |
| `closed_{id}.json` | JSON | `position_closed.py` |
| `positions_summary.csv` | CSV | `position_closed.py` |
| `live_leaderboard.csv` | CSV | `snapshot_service.py` (live update) |
| `session_state.json` | JSON | `session_restore.py` on shutdown |
| `system_status.json` | JSON | `background_service.py` (10s interval) + shutdown |

---

## 11. Testing Outside Market Hours

Set `market.ignore_market_hours: true` in `system_configs.json`.

Effect:
- `is_market_active()` always returns `True`
- Signal generation proceeds regardless of NSE hours
- Capital/position sync runs even outside market hours
- Snapshot time windows still apply (09:08, 09:10, 09:15, 15:30 are real wall clock checks)
- Terminal display shows `[hours bypassed]` tag

Paper mode + `ignore_market_hours` allows full end-to-end testing with live WebSocket data at any time.

---

## 12. Performance Characteristics

| Component | Target Latency | Actual |
|-----------|---------------|--------|
| WebSocket callback (on_message) | <1μs | ~500ns |
| Feed processing (queue drain) | <2ms per message | ~1ms |
| Leaderboard loop | 50ms cycle | 50ms |
| Signal filter pipeline | <5ms | ~2-3ms |
| Position monitor loop | 25ms cycle | 25ms |
| Entry order → fill confirmation | <10s (limit order dependent) | 1-5s typical |
| Google Sheets sync | 2s cycle | 2s |
| Background (capital/positions) | 1s cycle | 1s |

**Memory:** Ring buffers hold max 300 ticks × ~350 instruments × 2 floats × 8 bytes ≈ 1.7 MB. SSOT positions list grows linearly with trade count (typically <100/day in paper testing).

---

## 13. Dependencies

```
# requirements.txt (key packages)
upstox-python-sdk     # WebSocket + API client
loguru                # Structured logging
playwright            # Headless browser for 2FA auth
google-auth           # Google Sheets service account auth
google-api-python-client  # Sheets + Drive API
fastapi               # REST API server
uvicorn               # ASGI server for FastAPI
pandas                # DataFrame operations (snapshots)
```

---

## 14. Design Decisions (Explicit)

### 14.1 SSOT In-Memory vs Redis

Decision:
- Keep SSOT in-process memory (`state` dict + section locks).
- Do not introduce Redis in this version.

Why:
- Strategy hot path is intra-process and lock-scoped, with sub-millisecond read cost.
- Redis adds network serialization/deserialization and operational overhead.
- Current feature set does not require cross-process consensus for trading decisions.

When to reconsider Redis:
- multi-backend active/active deployment,
- external workers mutating live trading state,
- strict durability requirements for every state mutation.

### 14.2 Ring Buffer Storage Placement

Decision:
- Keep option ring buffers in module-level runtime structures, not persisted in SSOT JSON.

Why:
- ring buffer data is high-frequency and transient,
- serializing this data into config/state dumps is expensive and unnecessary,
- strategy only needs recent history windows, not full persistence.

### 14.3 Paper and Live Position Lifecycles

Decision:
- Position mode captured at entry (`position_details.mode`) is authoritative for all exit actions.

Behavior:
- paper entry -> paper exit simulation, even if global mode later becomes live.
- live entry -> live broker exit, even if global mode later becomes paper.
- manual broker-detected close (`quantity=0` from broker sync) is treated as already-filled exit, no extra sell order is sent.

### 14.4 Exit-All Control Semantics

Decision:
- `POST /control/exit_positions` is a manual operator action, not EOD.

Behavior:
- marks all active positions with `MANUAL` trigger,
- each position exits through its own paper/live path,
- closed-trade trigger labels remain accurate (`MANUAL` vs `EOD_SQUAREOFF`).

### 14.5 Market-Time Authority

Decision:
- Trading-day and market open/close come from Upstox calendar/timings API when enabled.
- Fallback timings are used only if API is unavailable and fallback is allowed.
- EOD trigger comparisons use IST explicitly.

---

## 15. Cloud Scheduling Model

Recommended on EC2:
- `systemd` service for process supervision and restart-on-failure.
- `systemd` timer for weekday market start schedule in IST.

Alternative:
- cron is supported, but timezone conversion mistakes are common on UTC hosts.

Operational rule:
- start backend before market (open - 30m),
- allow internal auto-shutdown at close + 15m,
- let graceful shutdown generate artifacts and persist session state.
