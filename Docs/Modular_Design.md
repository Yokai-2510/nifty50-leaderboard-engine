# Modular Design Document

## Complete File Tree and Function Reference

**Last Updated:** 2026-03-06

---

## Full Project Tree

```
vijay_trading_setup/
|
|-- Backend/
|   |-- trading_automation_service.py       # Production entry point (crash recovery loop)
|   |-- README.md
|   |
|   |-- services/
|   |   |-- __init__.py
|   |   |-- orchestrator.py                 # Dev entry point / startup orchestrator
|   |   |-- api_server.py                   # FastAPI REST server
|   |   |-- websocket_service.py            # WebSocket thread owner
|   |   |-- strategy_service.py             # Strategy thread orchestrator
|   |   |-- schedule_service.py             # Market status / trading window gating
|   |   |-- snapshot_service.py             # Time-based + event-based snapshots
|   |   |-- background_service.py           # Capital sync, SSOT dump, status, LivePositions
|   |   |-- google_sheets_service.py        # Google Sheets 9-tab sync
|   |
|   |-- modules/
|   |   |-- utils/
|   |   |   |-- __init__.py
|   |   |   |-- initialize_state.py         # SSOT dict + locks creation
|   |   |   |-- config_loader.py            # JSON -> flat SSOT mapping
|   |   |   |-- setup_schema.py             # Create data/{date}/ dirs
|   |   |   |-- logging_setup.py            # Loguru file + console config
|   |   |   |-- shutdown.py                 # Signal handlers + graceful shutdown
|   |   |   |-- upstox_auth.py              # State-aware auth orchestrator
|   |   |   |-- session_restore.py          # Position restore on restart
|   |   |   |-- system_checkup.py           # Health checks + position close on startup
|   |   |   |-- preflight.py                # 8-check preflight validation
|   |   |   |-- system_utils.py             # Startup diagnostics printer
|   |   |   |-- market_calendar.py          # Upstox holiday/timing API
|   |   |   |-- utilities.py                # is_market_active + misc helpers
|   |   |   |-- terminal_display.py         # Live terminal dashboard thread
|   |   |   |-- data_cleanup.py             # Delete old data/{date}/ folders
|   |   |   |-- eod_exit.py                 # EOD square-off logic
|   |   |   |-- artifacts.py                # Session artifact generation
|   |   |   |-- infrastructure.py           # Infra helpers
|   |   |
|   |   |-- data_management/
|   |   |   |-- __init__.py
|   |   |   |-- nifty_50_fetcher.py         # Nifty 50 CSV download/cache
|   |   |   |-- instruments_manager.py      # Master contract + token mapping
|   |   |   |-- leaderboard.py              # 50ms ranking + overtake detection
|   |   |   |-- websocket_setup.py          # WS_IO thread (connection + subscribe)
|   |   |   |-- websocket_data.py           # WS_DataProcessor thread + ring buffers
|   |   |   |-- websocket_utils.py          # WS helper functions
|   |   |   |-- overtake_tracker.py         # Overtake event formatting
|   |   |
|   |   |-- strategy/
|   |   |   |-- __init__.py
|   |   |   |-- signal_generator.py         # Entry filter pipeline + signal emission
|   |   |   |-- entry_filters.py            # 6 sequential entry filters
|   |   |   |-- direction_prediction.py     # CE/PE direction (3 modes)
|   |   |   |-- instrument_selection.py     # Strike selection (custom/dynamic)
|   |   |   |-- position_evaluation.py      # Position lifecycle (entry -> monitor -> exit)
|   |   |   |-- exit_condition.py           # Exit trigger evaluation (7 conditions)
|   |   |   |-- order_management.py         # Paper/live order placement + confirmation
|   |   |   |-- strategy_utils.py           # Utility functions (epoch_to_ist, etc.)
|   |   |
|   |   |-- google_sheets/
|   |   |   |-- __init__.py
|   |   |   |-- gsheets_setup.py            # Workspace creation, tab management
|   |   |   |-- gsheets_utils.py            # Parse helpers, formatting utils
|   |   |   |-- writer.py                   # Batch write values to sheets
|   |   |   |-- reader.py                   # Read values from sheets
|   |   |   |-- formatter.py                # Build row data for all 9 tabs
|   |   |   |-- template.py                 # Sheet header templates
|   |   |   |-- connection_test.py          # GSheets connectivity test
|   |   |   |-- simple_rw_test.py           # Simple read/write test
|   |   |   |-- test.py                     # Test harness
|   |   |
|   |   |-- snapshots/
|   |   |   |-- __init__.py
|   |   |   |-- pre_market_leaderboard.py   # 08:55 pre-market snapshot
|   |   |   |-- pre_market_settlement.py    # 09:09 post-settlement snapshot
|   |   |   |-- market_open_leaderboard.py  # 09:15 market open snapshot
|   |   |   |-- eod_leaderboard.py          # 15:30 EOD snapshot
|   |   |   |-- position_closed.py          # Per-position close snapshot
|   |
|   |-- brokers/
|   |   |-- upstox/
|   |   |   |-- __init__.py
|   |   |   |-- auth.py                     # Pure broker auth (token cache, Playwright 2FA)
|   |   |   |-- orders.py                   # Place/cancel/exit orders
|   |   |   |-- positions.py                # Get broker positions
|   |   |   |-- capital.py                  # Get margins/capital
|   |
|   |-- source/
|   |   |-- system_configs.json             # Infrastructure config (9 sections)
|   |   |-- strategy_configs.json           # Strategy config (7 sections)
|   |   |-- credentials.json                # Upstox + GSheets credentials (git-ignored)
|   |   |-- system_status.json              # Runtime status (written by background service)
|   |
|   |-- data/                               # Runtime data (git-ignored)
|       |-- cache/                          # Persistent cache
|       |-- {YYYY-MM-DD}/                   # Per-session data
|
|-- Frontend/
|   |-- Tauri/                              # Tauri desktop app (React + TypeScript)
|   |   |-- package.json
|   |   |-- tsconfig.json
|   |   |-- vite.config.ts
|   |   |-- index.html
|   |   |-- src/
|   |   |   |-- main.tsx                    # React entry point
|   |   |   |-- App.tsx                     # Root component + router
|   |   |   |-- types.ts                    # TypeScript type definitions
|   |   |   |-- styles.css                  # Global styles
|   |   |   |-- api/
|   |   |   |   |-- client.ts               # HTTP client for backend REST API
|   |   |   |-- components/
|   |   |   |   |-- Sidebar.tsx             # Navigation sidebar
|   |   |   |   |-- StatCard.tsx            # Stat display card
|   |   |   |   |-- JsonEditor.tsx          # JSON config editor
|   |   |   |-- pages/
|   |   |   |   |-- LoginPage.tsx           # Backend URL + credentials
|   |   |   |   |-- DashboardPage.tsx       # Status, controls, stats
|   |   |   |   |-- TradesPage.tsx          # Active + closed positions
|   |   |   |   |-- ConfigPage.tsx          # Strategy + system config editor
|   |   |   |   |-- ConnectionsPage.tsx     # Connectivity tests + controls
|   |   |   |   |-- StatusPage.tsx          # Service heartbeats + runtime
|   |   |   |   |-- LogsPage.tsx            # Log viewer with filters
|   |   |   |   |-- SettingsPage.tsx        # App preferences
|   |   |   |-- state/
|   |   |       |-- AppConfigContext.tsx     # App config React context
|   |   |       |-- RuntimeContext.tsx       # Runtime polling context
|   |   |       |-- configStorage.ts        # Tauri app data persistence
|   |   |       |-- defaultConfig.ts        # Default app config values
|   |   |-- src-tauri/
|   |       |-- Cargo.toml                  # Rust dependencies
|   |       |-- tauri.conf.json             # Tauri window + build config
|   |       |-- src/
|   |           |-- main.rs                 # Rust entry point
|   |           |-- build.rs                # Build script
|   |
|   |-- CTK/                                # CustomTkinter desktop app (legacy)
|       |-- GUI/
|           |-- app.py                      # Main window + navigation
|           |-- api_client.py               # HTTP client (stdlib urllib)
|           |-- base.py                     # BasePage mixin
|           |-- config_page.py              # Config page base class
|           |-- theme.py                    # 5 theme definitions
|           |-- app_config.py               # Local preferences
|           |-- pages/
|               |-- login.py
|               |-- dashboard.py
|               |-- trades.py
|               |-- strategy.py
|               |-- system.py
|               |-- credentials.py
|               |-- connections.py
|               |-- status.py
|               |-- logs.py
|               |-- settings.py
|
|-- Docs/
|   |-- Overview.md                         # What the system is
|   |-- Setup_Guide.md                      # Full deployment guide
|   |-- User_Guide.md                       # Frontend + backend usage
|   |-- Strategy.md                         # Strategy documentation
|   |-- System_Architecture.md              # Thread + data flow architecture
|   |-- Technical_Design.md                 # Complete TDD
|   |-- Modular_Design.md                   # This file
|   |-- Developer_Reference.md              # Commands + workflows
|   |-- Design_Plan_PreMarket_Scheduler.md  # Pre-market scheduler design
|   |-- requirements.txt                    # Python dependencies
|
|-- README.md                               # Project overview + quick start
```

---

## Module Reference

### Backend Entry Points

#### `trading_automation_service.py`

Production entry point. Wraps `main()` in a crash-recovery loop.

| Function | Purpose |
|----------|---------|
| `run_loop()` | Outer loop: calls `main()`, handles crashes (backoff + restart), respects stop flag |
| `_outer_signal_handler(sig, frame)` | Sets `_stop_flag=True` to prevent restart after current session |

Key state: `run_loop_state = {"restart_requested": False}` — mutated by `api_server.py /control/restart` endpoint.

#### `services/orchestrator.py`

Dev entry point and startup orchestrator. Contains the 13-step `main()` function.

| Function | Purpose |
|----------|---------|
| `main()` | Full startup sequence: init -> auth -> data -> services -> keep-alive -> shutdown |
| `_initialize_system(state)` | Groups setup-only steps: configs, dirs, logging, signals |

---

### Services Layer (`Backend/services/`)

#### `api_server.py`

FastAPI REST server for GUI integration.

| Function | Purpose |
|----------|---------|
| `start_api_server(state)` | Launch FastAPI + uvicorn in daemon thread |
| `_build_app()` | FastAPI app factory — defines all 20+ endpoints |
| `_set_nested(d, key_path, value)` | Dot-path dict setter for PATCH endpoint |
| `_apply_system_to_ssot(state, sys_cfg)` | Mirror system_configs sections into flat SSOT |

#### `websocket_service.py`

Thread owner for WebSocket data pipeline.

| Function | Purpose |
|----------|---------|
| `start_websocket_service(state)` | Start DataProcessor (ring buffers) then IO thread |
| `stop_websocket_service(state)` | Set `is_running=False` |
| `get_ring_buffers()` | Return module-level ring buffer dict reference |
| `set_ring_buffers_ref(buffers)` | Register ring buffers (called by DataProcessor) |

#### `strategy_service.py`

Thread orchestrator for strategy pipeline.

| Function | Purpose |
|----------|---------|
| `start_strategy_service(state)` | Start Leaderboard + SignalGen + N PositionEval threads |
| `stop_strategy_service(state)` | Set `is_running=False` |
| `get_strategy_status(state)` | Read-only snapshot of leaderboard/signals/positions |

#### `schedule_service.py`

Market status and trading window enforcer.

| Function | Purpose |
|----------|---------|
| `start_schedule_service(state)` | Start Schedule daemon thread |
| `_schedule_loop(state)` | 1s loop: update market_status, enforce trading_active, trigger square-off and auto-shutdown |
| `_apply_market_window(state, now)` | Compute market status and trading_active from time + config |
| `_compute_market_status(state, now_t)` | Return PRE_OPEN / OPEN / CLOSED / HOLIDAY / WEEKEND |

#### `snapshot_service.py`

Time-based and event-based snapshot management.

| Function | Purpose |
|----------|---------|
| `start_snapshot_service(state)` | Start Snapshot daemon thread |
| `monitor_snapshots(state)` | Main loop: time checks + queue drain + live leaderboard |
| `_check_time_based_snapshots(...)` | Fire 4 time-triggered snapshots in their windows |
| `_process_snapshot_queues(state)` | Drain positions_closed_pending queue |
| `_update_live_leaderboard(state, config)` | Overwrite live_leaderboard.csv every 1s |
| `_calculate_dynamic_sleep(time)` | 0.5s near open/EOD, 1s during trading, 5s off-hours |

#### `background_service.py`

Periodic background tasks.

| Function | Purpose |
|----------|---------|
| `start_background_service(state)` | Start Background + SSOTDump + LivePositions threads |
| `_background_loop(state)` | Capital sync (10s), system status (10s), session save (60s) |
| `_ssot_dump_loop(state)` | Write in-memory config back to JSON files (60s) |
| `_live_positions_loop(state)` | Broker positions poll (1s, live mode, market hours) |
| `_fetch_and_sync_positions(...)` | Match broker positions to ACTIVE positions, sync PnL |
| `_sync_broker_pnl(position, broker_p)` | Update position_stats with live broker PnL |
| `_detect_manual_close(position, broker_p)` | Handle broker qty=0 without our exit order |
| `_fetch_capital(state)` | Call broker margin API, update state["capital"] |
| `_update_system_status(state)` | Write system_status.json to disk |

#### `google_sheets_service.py`

Google Sheets sync (9 tabs).

| Function | Purpose |
|----------|---------|
| `start_google_sheets_service(state)` | Start GoogleSheets daemon thread |
| `_sync_loop(state)` | Connect, clear on startup, write 5 live + 4 one-time tabs |
| `_maybe_one_time(...)` | Write one-time tab if time window reached and not yet written |

---

### Utils Module (`Backend/modules/utils/`)

#### `initialize_state.py`

| Function | Purpose |
|----------|---------|
| `initialize_state()` | Create full SSOT dict with all sections, locks, queues |
| `start_session(state)` | Set `is_running=True`, record `session_started_at` |

#### `config_loader.py`

| Function | Purpose |
|----------|---------|
| `load_configs(state)` | Read 3 JSON files, map to flat `state["config"]` |
| `normalize_strategy_config(cfg)` | Ensure derived fields (place_actual_orders, etc.) match mode |
| `apply_system_config_to_ssot(state, data)` | Full reload of system config into SSOT |
| `build_system_config_from_ssot(state)` | Reconstruct categorical system_configs from flat SSOT |

#### `setup_schema.py`

| Function | Purpose |
|----------|---------|
| `setup_runtime_schema(state)` | Create `data/{date}/strategies/{id}/logs|snapshots|orders` dirs |
| `clear_today_data(state)` | Wipe logs/snapshots/session if `clear_on_startup` and within time window |

#### `logging_setup.py`

| Function | Purpose |
|----------|---------|
| `setup_logging(state)` | Configure loguru: file handlers (rotating), console format, module tags |

#### `shutdown.py`

| Function | Purpose |
|----------|---------|
| `register_signal_handlers(state)` | Bind SIGINT/SIGTERM to `is_running=False` |
| `graceful_shutdown(state)` | Exit positions, save session, write status, print summary |

#### `upstox_auth.py`

| Function | Purpose |
|----------|---------|
| `authenticate_upstox(state)` | Try cached token -> fresh 2FA login -> write headers to state |
| `_write_state_headers(state, token)` | Set `Authorization: Bearer ...` in `state["config"]["headers"]` |
| `_write_system_status(state, success)` | Write auth result to `system_status.json` |

#### `session_restore.py`

| Function | Purpose |
|----------|---------|
| `restore_session(state)` | Load `session_state.json`, restore positions + rebuild stats |
| `save_session_state(state)` | Write current positions list to `session_state.json` |

#### `system_checkup.py`

| Function | Purpose |
|----------|---------|
| `run_system_checkup(state)` | Run 5 health checks + optional close_positions_on_startup |
| `_close_broker_positions(state)` | Call broker exit_all before strategy starts |

#### `preflight.py`

| Function | Purpose |
|----------|---------|
| `run_preflight_checks(state)` | Run 8 checks: market data, nifty index, instruments, WS heartbeat, config, internet, Upstox API, GSheets |

#### `market_calendar.py`

| Function | Purpose |
|----------|---------|
| `fetch_market_day_info(state)` | Call Upstox holiday + timing APIs, store result in SSOT |
| `is_trading_day(state)` | Return `True` if valid trading day (respects `ignore_market_day`) |
| `get_market_timings(state)` | Return `(open_str, close_str)` — API or config fallback |

#### `utilities.py`

| Function | Purpose |
|----------|---------|
| `is_market_active(state)` | Return `True` if within market hours (respects `ignore_market_hours`) |

#### `terminal_display.py`

| Function | Purpose |
|----------|---------|
| `start_display_service(state)` | Start Display daemon thread |
| Main loop | Print formatted leaderboard, positions, PnL to terminal every 3s |

#### `data_cleanup.py`

| Function | Purpose |
|----------|---------|
| `cleanup_old_data(state)` | Delete `data/{date}/` folders older than `retention_days` |

#### `eod_exit.py`

| Function | Purpose |
|----------|---------|
| `exit_all_positions_eod(state)` | Close all ACTIVE positions with `EOD_SQUAREOFF` trigger |

#### `artifacts.py`

| Function | Purpose |
|----------|---------|
| `prepare_session_artifacts(state, reason)` | Generate session summary artifacts for GUI download |

---

### Data Management Module (`Backend/modules/data_management/`)

#### `nifty_50_fetcher.py`

| Function | Purpose |
|----------|---------|
| `fetch_nifty_50(state)` | Download/cache Nifty 50 CSV, populate `state["market_data"]` |

#### `instruments_manager.py`

| Function | Purpose |
|----------|---------|
| `fetch_master_contract(state)` | Download/cache `master.json.gz` |
| `build_instrument_maps(state)` | Filter stocks + options, build token maps, set subscription list |

#### `leaderboard.py`

| Function | Purpose |
|----------|---------|
| `rank_stocks(state)` | 50ms loop: sort stocks, detect overtakes, push to evaluation_queue |

#### `websocket_setup.py`

| Function | Purpose |
|----------|---------|
| `start_io_thread(state)` | Connect WebSocket, subscribe instruments, start WS_IO thread |

#### `websocket_data.py`

| Function | Purpose |
|----------|---------|
| `start_data_processor(state)` | Start WS_DataProcessor thread, create ring buffers |
| Main loop | Drain raw queue, update SSOT stocks/options/nifty_index, write ring buffers |

#### `websocket_utils.py`

| Function | Purpose |
|----------|---------|
| Helper functions | WebSocket message parsing, token resolution |

#### `overtake_tracker.py`

| Function | Purpose |
|----------|---------|
| Overtake event construction | Format overtake events with evidence for signal generation |

---

### Strategy Module (`Backend/modules/strategy/`)

#### `signal_generator.py`

| Function | Purpose |
|----------|---------|
| `generate_signals(state)` | 50ms loop: drain evaluation_queue, run filters, emit signals |

#### `entry_filters.py`

| Function | Purpose |
|----------|---------|
| `apply_entry_filters(state, event)` | Run 6 sequential filters, return pass/fail + reason |
| Individual filter functions | `_check_change_pct()`, `_check_spread()`, `_check_premium()`, `_check_volume()`, etc. |

#### `direction_prediction.py`

| Function | Purpose |
|----------|---------|
| `predict_direction(state, symbol, category)` | Return BULLISH/BEARISH/NEUTRAL based on mode |
| `_basic_direction(category)` | GAINER -> BULLISH, LOSER -> BEARISH |
| `_post_settlement_bias(state, symbol)` | Compare current vs 09:10 option premiums |
| `_ring_buffer_bias(state, symbol)` | Compare CE vs PE velocity from ring buffers |

#### `instrument_selection.py`

| Function | Purpose |
|----------|---------|
| `select_instrument(state, symbol, direction)` | Return strike/token for entry |
| `_custom_selection(...)` | Fixed offset from ATM |
| `_dynamic_selection(...)` | Score-based best strike |

#### `position_evaluation.py`

| Function | Purpose |
|----------|---------|
| `evaluate_position(state, worker_id)` | Block on signal_queue, run full lifecycle |
| Entry phase | Duplicate check, place order, wait for fill |
| Monitor loop (25ms) | Read LTP, check exits, update stats |
| Exit phase | Place exit order, mark CLOSED, push to snapshot queue |

#### `exit_condition.py`

| Function | Purpose |
|----------|---------|
| `check_exit_conditions(position, state)` | Evaluate 7 exit triggers in priority order, return first hit |

#### `order_management.py`

| Function | Purpose |
|----------|---------|
| `place_entry_order(state, signal)` | Paper: simulate fill; Live: broker API + confirmation |
| `place_exit_order(state, position)` | Paper: simulate exit; Live: broker API + confirmation |
| `_poll_order_status(state, order_id)` | Poll broker for fill confirmation (500ms interval) |

#### `strategy_utils.py`

| Function | Purpose |
|----------|---------|
| `epoch_to_ist(epoch)` | Convert epoch to IST datetime string |
| Other helpers | Formatting, calculation utilities |

---

### Google Sheets Module (`Backend/modules/google_sheets/`)

#### `gsheets_setup.py`

| Function | Purpose |
|----------|---------|
| `setup_workspace(state)` | Auth, find/create spreadsheet, ensure all 9 tabs exist |
| `clear_all_sheet_values(sheets, sid)` | Clear all tab data |
| `check_existing_tab_data(sheets, sid, tab)` | Return row count (for crash recovery) |
| `is_within_clear_window(cfg)` | Check if current time is in clear_time_window |

#### `writer.py`

| Function | Purpose |
|----------|---------|
| `batch_write_values(sheets, sid, payload, row_counts)` | Write all tabs in one batch API call |

#### `formatter.py`

| Function | Purpose |
|----------|---------|
| `build_summary_dashboard_rows(state)` | Format Dashboard tab data |
| `build_active_positions_rows(state)` | Format Active_Positions tab data |
| `build_closed_positions_rows(state)` | Format Closed_Positions tab data |
| `build_live_leaderboard_rows(state)` | Format Live_Leaderboard tab data |
| `build_stock_snapshot_rows(state, mode)` | Format snapshot tabs (pre/post settlement, open, EOD) |
| `build_overtake_logs_rows(state)` | Format Overtake_Logs tab data |

---

### Snapshots Module (`Backend/modules/snapshots/`)

| File | Function | Trigger |
|------|----------|---------|
| `pre_market_leaderboard.py` | `save_pre_market_snapshot(state, label)` | 08:55 |
| `pre_market_settlement.py` | `save_pre_market_settlement_snapshot(state)` | 09:09 |
| `market_open_leaderboard.py` | `save_market_open_snapshot(state)` | 09:15 |
| `eod_leaderboard.py` | `save_eod_snapshot(state)` | 15:30 |
| `position_closed.py` | `save_position_closed_snapshot(state, position)` | On position close |

---

### Broker Module (`Backend/brokers/upstox/`)

| File | Key Functions | Purpose |
|------|--------------|---------|
| `auth.py` | `load_token_cache()`, `is_token_valid()`, `fetch_auth_code()`, `exchange_code_for_token()`, `save_token_cache()` | Pure broker auth (no state mutation) |
| `orders.py` | `place_order()`, `get_order_status()`, `cancel_order()`, `exit_all_positions()` | Order management |
| `positions.py` | `get_positions()` | Fetch broker positions |
| `capital.py` | `get_capital()` | Fetch margin/capital data |

---

### Frontend — Tauri (`Frontend/Tauri/`)

#### Core Files

| File | Purpose |
|------|---------|
| `src/main.tsx` | React entry point, renders `<App />` |
| `src/App.tsx` | Root component: login gate, sidebar, page router |
| `src/types.ts` | TypeScript interfaces for backend responses |
| `src/styles.css` | Global CSS styles |

#### API Layer

| File | Purpose |
|------|---------|
| `src/api/client.ts` | HTTP client wrapping `fetch()` for all backend REST endpoints |

#### Components

| File | Purpose |
|------|---------|
| `src/components/Sidebar.tsx` | Navigation sidebar with page links |
| `src/components/StatCard.tsx` | Reusable stat display card |
| `src/components/JsonEditor.tsx` | JSON config editor component |

#### Pages

| File | Purpose |
|------|---------|
| `src/pages/LoginPage.tsx` | Backend URL input, username/password login |
| `src/pages/DashboardPage.tsx` | System status badge, trading controls, stat cards |
| `src/pages/TradesPage.tsx` | Active positions (cards) + closed positions (table) |
| `src/pages/ConfigPage.tsx` | Strategy + system config editor (tabbed) |
| `src/pages/ConnectionsPage.tsx` | Connectivity tests + system controls |
| `src/pages/StatusPage.tsx` | Service heartbeat indicators + runtime info |
| `src/pages/LogsPage.tsx` | Log file viewer with level/search/tag filters |
| `src/pages/SettingsPage.tsx` | App preferences (theme, polling intervals) |

#### State Management

| File | Purpose |
|------|---------|
| `src/state/AppConfigContext.tsx` | React context for app configuration (backend URL, theme, etc.) |
| `src/state/RuntimeContext.tsx` | React context for polling status/positions from backend |
| `src/state/configStorage.ts` | Persist app config to Tauri app data directory |
| `src/state/defaultConfig.ts` | Default app configuration values |

#### Tauri Native Shell

| File | Purpose |
|------|---------|
| `src-tauri/src/main.rs` | Rust entry point for Tauri shell |
| `src-tauri/tauri.conf.json` | Window config (1380x900), bundle config, allowed APIs |
| `src-tauri/Cargo.toml` | Rust dependencies (tauri, serde) |
