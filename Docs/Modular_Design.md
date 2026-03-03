# Modular Design

## Module Map

```
vijay_trading_setup-main/
│
├── main.py                          ENTRY POINT + startup orchestrator
│
├── source/                          CONFIG & CREDENTIALS
│   ├── system_configs.json          9-section system configuration
│   ├── strategy_configs.json        7-section strategy logic configuration
│   └── credentials.json             Upstox OAuth + Google Sheets service account
│
├── utils/                           SETUP + RUNTIME UTILITIES
│   ├── initialize_state.py          SSOT factory; position template factory
│   ├── config_loader.py             JSON → SSOT; dot-path patcher; SSOT → JSON (reverse)
│   ├── setup_schema.py              Create data dirs; clear_on_startup logic
│   ├── logging_setup.py             Loguru console + file handlers
│   ├── upstox_auth.py               OAuth token load/refresh/Playwright login
│   ├── session_restore.py           Persist + restore positions/signals across restarts
│   ├── system_checkup.py            5 health checks + optional broker position close
│   ├── system_utils.py              Startup diagnostics (print capital, positions)
│   ├── shutdown.py                  SIGINT/SIGTERM handler + graceful_shutdown()
│   ├── eod_exit.py                  Exit all ACTIVE positions at EOD
│   ├── terminal_display.py          Live terminal dashboard (3s refresh)
│   ├── utilities.py                 is_market_active(), epoch helpers
│   ├── data_cleanup.py              Delete data/ folders older than retention_days
│   └── logging_manager.py          Log file rotation management
│
├── data_management/                 MARKET DATA PIPELINE
│   ├── nifty_50_fetcher.py          Fetch Nifty 50 symbol list CSV (cached)
│   ├── instruments_manager.py       Master contract download + instrument map building
│   ├── leaderboard.py               Rank 50 stocks by % change; detect overtakes (50ms)
│   ├── websocket_setup.py           Upstox WebSocket setup + IO thread
│   └── websocket_data.py            Tick parser → SSOT update + smart snapshot ring buffers
│
├── strategy/                        STRATEGY PIPELINE
│   ├── signal_generator.py          Overtake queue → entry filter → emit signal (50ms)
│   ├── entry_filters.py             Sequential gate: change%, cooldown, spread, premium, volume, direction
│   ├── direction_prediction.py      CE/PE direction: basic | post_settlement_bias | ring_buffer_bias
│   ├── instrument_selection.py      Strike selection: custom (ATM±N) | dynamic (scored)
│   ├── position_evaluation.py       Full position lifecycle: entry → monitor → exit → cleanup (25ms)
│   ├── exit_condition.py            6 exit triggers: SL, Target, TrailingTarget, TSL, Time, EOD
│   ├── order_management.py          Place entry/exit orders (paper: simulate, live: broker API)
│   └── strategy_utils.py            Shared helpers: epoch_to_ist, is_symbol_active, paper charges
│
├── brokers/upstox/                  BROKER API LAYER
│   ├── auth.py                      Playwright OAuth + token extraction
│   ├── orders.py                    POST /v2/order/place, GET /v2/order/details
│   ├── positions.py                 GET /v2/portfolio/short-term-positions
│   ├── capital.py                   GET /v2/user/get-funds-and-margin
│   ├── websocket.py                 Upstox protobuf WebSocket client
│   ├── instruments.py               Master contract parser + strike builder
│   └── rate_limiter.py              Token-bucket rate limiter (20 req/s)
│
├── services/                        THREAD-OWNING SERVICE ORCHESTRATORS
│   ├── websocket_service.py         Start WS_IO + WS_DataProcessor threads
│   ├── strategy_service.py          Start Leaderboard + SignalGen + N×PositionEval threads
│   ├── snapshot_service.py          Time-based snapshots + position closed events + live leaderboard
│   ├── background_service.py        Capital sync + SSOTDump + LivePositions (live mode)
│   ├── google_sheets_service.py     SSOT → 9 GSheets tabs (2s cycle)
│   └── api_server.py                FastAPI REST server (uvicorn)
│
├── snapshots/                       SNAPSHOT PERSISTENCE
│   ├── pre_market_leaderboard.py    08:55 leaderboard → pre_settlement.csv
│   ├── pre_market_settlement.py     09:09 option premiums → post_settlement.csv + SSOT key
│   ├── market_open_leaderboard.py   09:15 leaderboard → market_open.csv
│   ├── eod_leaderboard.py           15:30 leaderboard → EOD.csv
│   └── position_closed.py           Individual closed position → CSV file
│
└── GUI/                             DESKTOP FRONTEND (CustomTkinter)
    ├── app.py                       Main window, nav sidebar, page router, theme switching
    ├── base.py                      BasePage: shared layout helpers, lifecycle hooks
    ├── config_page.py               ConfigPage: SSOT-bound widgets, live patch, flash feedback
    ├── theme.py                     5 color themes + build_theme() factory
    ├── app_config.py                GUI preferences file (display_name, theme, last_host)
    ├── api_client.py                HTTP client (stdlib urllib, no dependencies)
    └── pages/
        ├── login.py                 Two-card login: greeting + connect form
        ├── dashboard.py             Stat cards, session info, controls
        ├── trades.py                Active position cards + closed positions table
        ├── strategy.py              strategy_configs.json editor (7 tabs)
        ├── system.py                system_configs.json editor (9 tabs)
        ├── credentials.py           Upstox + GSheets credentials editor
        ├── connections.py           Service health cards + system controls
        ├── status.py                Service heartbeat status + runtime info
        ├── logs.py                  Log file viewer with filters
        └── settings.py              Theme selector, display name, greeting
```

---

## Module Dependency Graph

```
main.py
  ├── utils/initialize_state.py      (no deps)
  ├── utils/config_loader.py         (no deps except json, pathlib)
  ├── utils/setup_schema.py          ← config_loader
  ├── utils/logging_setup.py         ← config_loader
  ├── utils/shutdown.py              ← eod_exit, session_restore
  ├── utils/upstox_auth.py           ← brokers/upstox/auth
  ├── utils/session_restore.py       ← brokers/upstox/positions
  ├── utils/system_checkup.py        ← brokers/upstox/positions + orders
  ├── data_management/nifty_50_fetcher.py    (stdlib only)
  ├── data_management/instruments_manager.py ← brokers/upstox/instruments
  ├── services/websocket_service.py
  │     ├── data_management/websocket_setup.py  ← brokers/upstox/websocket
  │     └── data_management/websocket_data.py   (parses raw feed, updates SSOT)
  ├── services/strategy_service.py
  │     ├── data_management/leaderboard.py      (hot path, no I/O)
  │     ├── strategy/signal_generator.py
  │     │     ├── strategy/entry_filters.py
  │     │     │     ├── strategy/direction_prediction.py
  │     │     │     └── strategy/instrument_selection.py
  │     │     └── strategy/strategy_utils.py
  │     └── strategy/position_evaluation.py
  │           ├── strategy/exit_condition.py     (pure: no I/O, no locks)
  │           ├── strategy/order_management.py   ← brokers/upstox/orders
  │           └── strategy/strategy_utils.py
  ├── services/snapshot_service.py
  │     ├── snapshots/pre_market_leaderboard.py
  │     ├── snapshots/pre_market_settlement.py
  │     ├── snapshots/market_open_leaderboard.py
  │     ├── snapshots/eod_leaderboard.py
  │     └── snapshots/position_closed.py
  ├── services/background_service.py
  │     ├── brokers/upstox/capital.py
  │     ├── brokers/upstox/positions.py
  │     └── utils/config_loader.py (build_system_config_from_ssot)
  ├── services/google_sheets_service.py  (gspread, no upstox deps)
  ├── services/api_server.py              (fastapi, uvicorn)
  └── utils/terminal_display.py          (no external deps)
```

---

## Module Contracts

### `utils/initialize_state.py`
```
initialize_state() → dict
  Returns: complete SSOT dict with all sections + locks initialized to defaults

start_session(state)
  Sets: state["system"]["is_running"] = True
        state["system"]["session_started_at"] = time.time()

create_position_template(signal, filled_price, quantity, lots, lot_size, worker_id, mode) → dict
  Returns: full position dict with categorical schema, all fields initialized
```

### `utils/config_loader.py`
```
load_configs(state)
  Reads: source/system_configs.json, source/strategy_configs.json, source/credentials.json
  Writes: state["config"] (flat + nested, fully populated)

patch_config(state, config_name, key_path, value)
  config_name: "strategy" | "system"
  key_path:    dot-separated string e.g. "exit_conditions.stop_loss.percentage"
  value:       any JSON-serializable value
  Acquires: locks["config"]
  Returns: True on success

build_system_config_from_ssot(state) → dict
  Returns: nested system config dict (same structure as system_configs.json)
  Used by: SSOTDump thread
```

### `strategy/entry_filters.py`
```
evaluate_entry(state, symbol, category, overtake) → EntryDecision
  symbol:   Nifty 50 stock symbol (e.g. "RELIANCE")
  category: "GAINER" | "LOSER"
  overtake: dict from evaluation_queue
  Returns:  EntryDecision(passed, option_type, strike, option, reject_reason)

evaluate_bootstrap_entry(state, symbol, category) → EntryDecision
  Same as evaluate_entry but without overtake context
```

### `strategy/exit_condition.py`
```
evaluate_exit_criteria(position, exits_cfg) → (triggered: bool, trigger_name: str)
  position:  full position dict
  exits_cfg: state["config"]["strategy"]["exit_conditions"]
  Returns:   (True, "STOP_LOSS") or (False, "")
  Pure function — no I/O, no locks

update_trailing_sl(position, tsl_cfg)
  Mutates position["position_stats"]["tsl_level"] and ["tsl_armed"]
  Pure: no I/O

update_trailing_target(position, tt_cfg)
  Mutates position["position_stats"]["trailing_target_level"] and ["trailing_target_armed"]
  Pure: no I/O
```

### `services/api_server.py`
```
start_api_server(state)
  Starts uvicorn in a daemon thread
  Server available at http://{host}:{port} immediately
  state must have state["config"] initialized before calling
```

### `GUI/api_client.py`
```
APIClient(base_url, timeout=2)
  .is_connected() → bool
  .ping_ms() → float | None
  .auth_login(username, password) → dict | None
  .get_status() → dict | None
  .get_positions(status_filter="all") → dict | None
  .get_config_file(name) → dict | None
  .save_config_file(name, data) → bool
  .patch_config_live(name, key_path, value) → bool
  .test_connectivity() → dict | None
  .test_credentials(api_key) → dict
  .start_trading() → bool
  .stop_trading() → bool
  .exit_all_positions() → bool
  .exit_position(position_id) → dict
  .shutdown() → bool
  .get_log_files() → list
  .get_log_content(filepath, level, search, tags) → list
```

---

## Isolation Boundaries

### What the frontend NEVER does
- Reads SSOT directly (no shared memory — all via HTTP API)
- Writes files directly (all via API endpoints)
- Runs strategy logic of any kind

### What the broker layer NEVER does
- Touches SSOT directly (callers pass/receive values)
- Contains business logic or strategy decisions

### What `exit_condition.py` NEVER does
- Makes API calls
- Acquires locks
- Does disk I/O
- (Pure computation only — given position dict, returns triggered/not)

### What the hot path (leaderboard, exit_condition, position monitor) NEVER does
- Disk I/O
- Network calls
- Logging (only state writes + prints)

---

## Service Thread Ownership

| Service Module | Threads Started |
|---|---|
| `websocket_service.py` | WS_IO, WS_DataProcessor |
| `strategy_service.py` | Leaderboard, SignalGenerator, PositionEval-0..N |
| `snapshot_service.py` | Snapshot |
| `background_service.py` | Background, SSOTDump, LivePositions (conditional) |
| `google_sheets_service.py` | GoogleSheets |
| `api_server.py` | APIServer (uvicorn thread pool) |
| `terminal_display.py` | TerminalDisplay |

---

## Config Ownership

| Config File | Owns | Never Changes |
|---|---|---|
| `system_configs.json` | Infrastructure: broker, auth, market, data, services | Strategy logic |
| `strategy_configs.json` | All trading decisions | Infrastructure |
| `credentials.json` | Upstox OAuth + GSheets service account | Everything else |
| `gui_preferences.json` | GUI display prefs (theme, name, last_host) | Backend config |

---

## Extension Patterns

### Adding a New Exit Condition
1. Add config keys to `strategy_configs.json` under `exit_conditions`
2. Add the check in `evaluate_exit_criteria()` in `strategy/exit_condition.py`
3. If it needs state tracking (like TSL), add an `update_*()` call in `monitor_position()` in `position_evaluation.py`
4. Add GUI fields in `GUI/pages/strategy.py` under the Exit Conditions tab
5. SSOTDump picks up the new keys automatically

### Adding a New Direction Prediction Mode
1. Add config under `direction_prediction` in `strategy_configs.json`
2. Implement `_my_new_mode(state, symbol, cfg)` in `direction_prediction.py`
3. Add a branch in `predict_direction()` for the new mode string
4. Add GUI fields in `GUI/pages/strategy.py` under the Direction Prediction tab

### Adding a New Entry Filter
1. Add config keys to `entry_filters` in `strategy_configs.json`
2. Add filter function in `strategy/entry_filters.py`
3. Add call in `evaluate_entry()` sequential chain
4. Add GUI fields in `GUI/pages/strategy.py` under the Entry Filters tab
