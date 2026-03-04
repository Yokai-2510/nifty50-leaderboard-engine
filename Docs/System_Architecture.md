# System Architecture

## High-Level Architecture

```
                     ┌──────────────────────────────────┐
                     │         UPSTOX BROKER            │
                     │  WebSocket (ticks) + REST API    │
                     └────────────┬─────────────────────┘
                                  │ ticks (50ms)
                     ┌────────────▼─────────────────────┐
                     │        PYTHON BACKEND            │
                     │                                  │
                     │  ┌──────────────────────────┐   │
                     │  │      SSOT State Dict      │   │
                     │  │  (in-memory, thread-safe) │   │
                     │  └────────────┬─────────────┘   │
                     │               │                  │
                     │  ┌────────────▼─────────────┐   │
                     │  │    Strategy Pipeline      │   │
                     │  │  Leaderboard → Signal     │   │
                     │  │  → Position → Exit        │   │
                     │  └──────────────────────────┘   │
                     │                                  │
                     │  ┌──────────────────────────┐   │
                     │  │   FastAPI REST Server     │   │
                     │  │   (api_server.py :8080)   │   │
                     │  └────────────┬─────────────┘   │
                     └───────────────┼──────────────────┘
                                     │ HTTP
               ┌─────────────────────┼────────────────────┐
               │                     │                    │
    ┌──────────▼───────┐  ┌──────────▼───────┐  ┌────────▼────────┐
    │  CustomTkinter   │  │  Google Sheets   │  │  system_status  │
    │  Desktop GUI     │  │  (9 tabs live)   │  │  .json (10s)    │
    └──────────────────┘  └──────────────────┘  └─────────────────┘
```

---

    ## Thread Architecture

    Every service runs in its own daemon thread. The main thread only does sequential startup, then blocks in a keep-alive loop.

    ```
    MAIN THREAD
      └── Sequential startup (steps 1–19)
      └── while is_running: sleep(1)
      └── graceful_shutdown()

    DAEMON THREADS (started by main)
      ├── APIServer          uvicorn HTTP server (FastAPI)
      ├── WS_IO              Upstox WebSocket receive loop
      ├── WS_DataProcessor   Parse ticks → update SSOT market_data
      ├── Leaderboard        Rank Nifty 50 every 50ms
      ├── SignalGenerator    Evaluate overtakes → emit signals
      ├── PositionEval-0     Position worker slot 0
      ├── PositionEval-1     Position worker slot 1
      ├── PositionEval-2     Position worker slot 2
      ├── PositionEval-3     Position worker slot 3  (N = max_positions)
      ├── Snapshot           Time-based + event-based CSV writes
      ├── Background         Capital sync + system_status.json
      ├── SSOTDump           Write SSOT config back to JSON files (60s)
      ├── LivePositions      Broker positions poll (live mode only, 1s)
      ├── GoogleSheets       SSOT → 9 GSheets tabs (2s)
      └── TerminalDisplay    Render terminal dashboard (3s)
    ```
	
---

## SSOT (Single Source of Truth)

The entire system state lives in one Python dict. No database. Sections are protected by individual `threading.RLock` instances.

```
state = {
  "config":      { ... }  # flat + nested config, lock: locks["config"]
  "system":      { ... }  # runtime flags, heartbeats, lock: locks["system"]
  "market_data": { ... }  # stocks, options, leaderboard, lock: locks["market_data"]
  "strategy":    { ... }  # eval queue, market metrics, lock: locks["strategy"]
  "signals":     { ... }  # signal_queue, stats, lock: locks["signals"]
  "positions":   { ... }  # unified positions list, PnL, lock: locks["positions"]
  "capital":     { ... }  # equity/commodity margins, lock: locks["capital"]
  "snapshot_queues": { "positions_closed_pending": [] }  # no lock needed (system lock)
  "locks":       { section_name: RLock, ... }
}
```

See [SSOT_Schema.md](SSOT_Schema.md) for the full field listing.

---

## Data Flow — Market Data

```
Upstox WebSocket
  │
  ▼
WS_IO thread
  └── writes raw tick to state["market_data"]["_raw_feeds"]
         │
         ▼
WS_DataProcessor thread
  ├── stock tick → state["market_data"]["stocks"][symbol]
  │     fields: ltp, prev_close, open, high, low, volume, change_pct
  ├── option tick → state["market_data"]["options"][symbol][CE|PE][strike]
  │     fields: ltpc{ltp,close,cp,lc}, depth{buy,sell}, oi, volume, instrument_key
  └── option ring buffer update → per-instrument smart snapshot
        fields: current{ltp,oi,volume,depth}, lookback{...}, metrics{velocity_pct, valid}
```

---

## Data Flow — Strategy Pipeline

```
Leaderboard (50ms cycle)
  ├── Sort all stocks by change_pct
  ├── Detect rank changes (who became #1?)
  ├── Detect overtakes (A displaced B from #1)
  └── Push overtake to state["strategy"]["evaluation_queue"]
         │
         ▼
SignalGenerator (50ms cycle)
  ├── update_direction_metrics() — compute CE/PE velocity bias for all symbols
  ├── _try_bootstrap() — once at 09:15, fire #1 gainer + #1 loser directly
  └── _process_overtake_queue()
        ├── evaluate_entry() — run all entry filters
        │     ├── change_pct_threshold filter
        │     ├── discard_overtakes filter (cooldown, pair flip)
        │     ├── spread filter
        │     ├── volume filter
        │     ├── premium filter
        │     └── direction_prediction → option_type (CE/PE)
        └── emit signal → state["signals"]["signal_queue"]
               │
               ▼
PositionEval worker (one per slot, 25ms)
  ├── _wait_for_signal() — blocks on queue.get(timeout=0.5)
  ├── _is_position_active() — reject if symbol already ACTIVE
  ├── order_management.place_entry_order()
  │     ├── paper: simulate fill at ask + slippage
  │     └── live: place limit order, poll for confirmation
  ├── position mode is stored at entry and reused for all exit actions
  │     ├── paper position exits stay simulated
  │     └── live position exits always go through broker
  └── monitor_position() — 25ms exit check loop
        ├── _update_position_feed() — LTP, PnL, peak, OHLC
        ├── update_trailing_sl() — adjust TSL level if armed
        ├── update_trailing_target() — adjust trailing target if armed
        ├── evaluate_exit_criteria() — check all 6 exit conditions
        └── on trigger → place_exit_order() → cleanup_position()
```

---

## Data Flow — Config Changes (GUI → Backend)

```
GUI widget changes value
  │
  ├── PATCH /config/live/{name}  { key_path: "x.y.z", value: v }
  │     └── API server updates state["config"]["strategy"][...] under lock
  │
  └── POST /config/file/{name}  { full section dict }
        └── API server writes JSON file to disk directly

SSOTDump thread (every 60s)
  └── state["config"]["strategy"] → source/strategy_configs.json
  └── state["config"][system sections] → source/system_configs.json
```

---

## Startup Sequence (13 Steps)

```
Step 1   initialize_state()           Build SSOT with all sections + locks
Step 2   _initialize_system()
           load_configs()             JSON → flat state["config"]
           setup_runtime_schema()     Create data/{date}/logs|snapshots|orders
           clear_today_data()         Wipe if clear_on_startup (time window guard)
           setup_logging()            Loguru console + file handlers
           register_signal_handlers() SIGINT/SIGTERM → is_running=False
Step 3   start_api_server()           FastAPI up BEFORE auth (GUI can ping early)
Step 4   authenticate_upstox()        Cached token or Playwright 2FA OAuth
Step 5   fetch_nifty_50()             CSV from niftyindices.com (cached)
Step 6   fetch_master_contract()      NSE .json.gz master instruments (cached)
Step 7   build_instrument_maps()      Map 50 stocks + options into market_data
Step 8   restore_session()            Reload positions if resume_on_restart=true
Step 9   cleanup_old_data()           Delete data/ folders > retention_days old
Step 10  start_session()              is_running=True, record session_started_at
Step 11  start_websocket_service()    WS-IO + DataProcessor threads
         sleep(3)                     Wait for first market data ticks
Step 12  run_system_checkup()         5 health checks (warn-only) + optional broker close
         run_startup_diagnostics()    Print capital, positions if enabled
Step 13  start all services:
           start_strategy_service()  Leaderboard + SignalGen + N×PositionEval
           start_snapshot_service()  Snapshot daemon
           start_background_service() Background + SSOTDump + LivePositions
           start_google_sheets_service()
           start_display_service()   Terminal dashboard
         → READY — main thread enters keep-alive loop
```

---

## Shutdown Sequence

```
Trigger: SIGINT/SIGTERM → is_running=False
  │
  ▼
graceful_shutdown()
  ├── eod_exit.py — exit all ACTIVE positions (paper: mark CLOSED, live: broker API)
  ├── save_session_state() — persist positions/signals to session_state.json
  ├── _update_system_status() — write final system_status.json
  ├── Wait for threads to drain (daemon threads die with main)
  └── Print session runtime summary
```

---

## REST API Surface (api_server.py)

| Method | Endpoint | Purpose |
|---|---|---|
| POST | /auth/login | GUI login (checks gui_auth credentials) |
| GET | /health | Liveness check |
| GET | /status | Full system status snapshot |
| GET | /positions | List positions (`?status_filter=all\|ACTIVE\|CLOSED`) |
| GET | /config/file/{name} | Read raw JSON config from disk |
| POST | /config/file/{name} | Write full JSON config to disk |
| PATCH | /config/live/{name} | Update single dot-path key in SSOT + disk |
| POST | /test/credentials | Test Upstox API key validity |
| GET | /test/connectivity | Test Upstox + GSheets + backend connectivity |
| POST | /control/start | Set trading_active=True |
| POST | /control/stop | Set trading_active=False |
| POST | /control/exit_positions | Mark all ACTIVE positions with MANUAL exit trigger |
| POST | /control/exit_position/{id} | Manual exit one position (sets trigger=MANUAL) |
| POST | /control/shutdown | Graceful shutdown |
| POST | /control/restart | Graceful restart |
| GET | /logs/files | List available log files |
| GET | /logs/content | Read log file with level/search/tag filters |

---

## Google Sheets — 9 Tabs

| Tab Name | Content | Write Timing |
|---|---|---|
| Dashboard | Summary: session stats, PnL, mode | Every 2s |
| Active_Positions | All ACTIVE positions with live PnL | Every 2s |
| Closed_Positions | All CLOSED positions with final PnL | On close event |
| Live_Leaderboard | All 50 stocks sorted by % change | Every 1s |
| Pre_Settlement | Leaderboard at 08:55 | Once at 08:55 |
| Post_Settlement | Option premiums at 09:09 | Once at 09:09 |
| Market_Open | Leaderboard at 09:15 | Once at 09:15 |
| EOD | Leaderboard at 15:30 | Once at 15:30 |
| Overtake_Logs | Signal log (accepted + rejected) | On signal event |

---

## File Persistence

| File | Location | Content |
|---|---|---|
| `system_configs.json` | source/ | System config (broker, auth, market, ...) |
| `strategy_configs.json` | source/ | Strategy config (mode, filters, exits, ...) |
| `credentials.json` | source/ | Upstox + GSheets credentials |
| `system_status.json` | project root | System state snapshot for GUI (10s) |
| `session_state.json` | data/{date}/ | Position + signal state for restart recovery |
| `signals_summary.csv` | data/{date}/snapshots/ | All signals (accepted + rejected) |
| `positions/` CSVs | data/{date}/snapshots/ | One CSV per closed position |
| `live_leaderboard.csv` | data/{date}/snapshots/ | Overwritten every 1s |
| `pre_settlement.csv` | data/{date}/snapshots/ | 08:55 leaderboard |
| `post_settlement.csv` | data/{date}/snapshots/ | 09:09 option premiums |
| `market_open.csv` | data/{date}/snapshots/ | 09:15 leaderboard |
| `EOD.csv` | data/{date}/snapshots/ | 15:30 leaderboard |
| Log files | data/{date}/logs/ | Loguru rotating logs |

---

## Threading Safety Rules

1. **Never hold two locks simultaneously** — risk of deadlock
2. **Snapshot under lock, work lock-free** — acquire lock briefly for read, then release before computation
3. **HFT hot path (Leaderboard, PositionEval) must not do I/O** — no disk writes, no API calls inside 50ms/25ms loops
4. **SSOT writes go through the owning lock** — config changes under `locks["config"]`, positions under `locks["positions"]`
5. **Daemon threads die automatically** — no join needed on shutdown; is_running=False is the shutdown signal

---

## Configuration Files Overview

### `source/system_configs.json` — 9 Sections
```
broker          API timeouts, force_fetch flags
auth            OAuth token management, Playwright browser args
market          Market hours, WebSocket smart buffer settings, instrument parameters
data            File paths, logging levels, clear_on_startup, data_cleanup retention
snapshots       4 time-based snapshot triggers + live_leaderboard
display         Terminal dashboard refresh + visible sections
google_sheets   GSheets connectivity, tab names, clear_on_startup
services        Background sync intervals, resume config, ssot_dump, system_status
api_server      FastAPI host/port/CORS, instance_id
```

### `source/strategy_configs.json` — 7 Sections
```
trading_mode        paper | live (execution flags derived from mode)
leaderboard         Rank cycle speed, depth, circuit limit filters
entry_filters       Bootstrap, change_pct_threshold, discard_overtakes, spread, volume, premium
direction_prediction Mode (basic|post_settlement_bias|ring_buffer_bias), smoothing, strike buckets
instrument_selection Mode (custom|dynamic), strike offset, order placement slippage
exit_conditions     Stop loss, target, trailing_target, trailing_stop, time_exit, eod_exit
positions           Max concurrent positions, lots, monitor interval, broker sync
```
