# Rank Momentum v3 — Complete Change Plan

> **Goal**: Strip the system down to functional minimal. Remove unnecessary complexity (ring buffers, Google Sheets, dynamic scoring, spread/volume filters, excessive terminal output, ML signal recording). Make all services run continuously so the frontend always has data. Improve WebSocket performance. Redesign frontend with new sidebar structure and pages.

---

## Table of Contents

1. [High-Level System Design (v3)](#1-high-level-system-design-v3)
2. [Backend Removals](#2-backend-removals)
3. [Backend Changes](#3-backend-changes)
4. [Frontend Removals](#4-frontend-removals)
5. [Frontend Changes](#5-frontend-changes)
6. [Config File Changes](#6-config-file-changes)
7. [SSOT Schema Changes](#7-ssot-schema-changes)
8. [Implementation Order & Dependencies](#8-implementation-order--dependencies)
9. [Discussion: Order Placement & Retries](#9-discussion-order-placement--retries)

---

## 1. High-Level System Design (v3)

### Architecture Overview

```
┌──────────────────────────────────────────────────────────────────────┐
│                        SYSTEM LIFECYCLE                              │
│                                                                      │
│  Boot (first time OR daily 08:00)                                    │
│    ├── Load configs                                                  │
│    ├── Auth (Upstox OAuth)                                           │
│    ├── Fetch Nifty 50 + Master Contract + Instruments                │
│    ├── Connectivity checks                                           │
│    └── Start ALL services (they run 24/7 with smart sleep)           │
│                                                                      │
│  Market Hours (09:15 - 15:30)                                        │
│    ├── WebSocket: full-speed ticks → direct SSOT write               │
│    ├── Leaderboard: 50ms rank cycle                                  │
│    ├── Signal Generator: overtake detection + filters                │
│    ├── Position Workers: 25ms monitor cycle                          │
│    ├── Snapshots: timed captures                                     │
│    └── Background: capital sync, status                              │
│                                                                      │
│  Outside Market (15:30 - 09:15)                                      │
│    ├── WebSocket: disconnect, reconnect once/hour for health         │
│    ├── Leaderboard: sleep (no data flowing)                          │
│    ├── Strategy: idle (trading_active=false)                         │
│    ├── Snapshots: idle (all triggered)                               │
│    ├── Background: reduce capital sync to every 60s                  │
│    └── API Server: always on (frontend always reachable)             │
│                                                                      │
│  08:00 Next Day                                                      │
│    ├── Reset session data (clear positions, signals, snapshots)      │
│    ├── Re-auth, re-fetch instruments                                 │
│    └── Resume full-speed services at market open                     │
└──────────────────────────────────────────────────────────────────────┘
```

### Key Design Principles (v3)

1. **Always-on services**: All services start at boot and never stop. They enter "intelligent sleep" outside market hours. The frontend ALWAYS has data to display.
2. **No ring buffers**: Direction prediction uses only `post_settlement_bias` or `basic` mode. No velocity/composite scoring.
3. **No Google Sheets**: All data flows through the REST API to the Tauri frontend only.
4. **Direct SSOT writes**: WebSocket processor writes formatted data directly to SSOT — no raw-then-format two-step.
5. **Minimal logging**: Console output limited to service start/stop/fail messages. File logging stays at INFO level.
6. **Simplified entry filters**: Only bootstrap, change_pct, discard_overtakes, and premium filters remain. No spread or volume filters.
7. **Single direction mode section**: No "prediction mode" selector — just one unified direction config.
8. **Custom instrument selection only**: No dynamic scoring. Always ATM ± offset.

### Thread Model (v3 — simplified)

```
Main Thread
├── API Server (FastAPI/Uvicorn)              — always on
├── WS_IO Thread                              — smart sleep outside market
├── WS_DataProcessor Thread                   — smart sleep outside market
├── Leaderboard Thread (50ms)                 — active only during market
├── SignalGenerator Thread (50ms)             — active only during market
├── PositionEval Worker(s) (25ms)             — active only during market
├── Snapshot Thread                           — timed triggers
├── Background Thread (capital sync, status)  — reduced frequency outside market
└── Schedule Thread (market hours gating)     — always on
```

**Removed threads**: GoogleSheets, Display (terminal), SSOTDump (unnecessary with API)

---

## 2. Backend Removals

### 2.1 Ring Buffer — COMPLETE REMOVAL

**Files to delete:**
- None (ring buffers are embedded in `websocket_data.py`, not a separate module)

**Files to modify:**

| File | What to remove |
|------|----------------|
| `modules/data_management/websocket_data.py` | Remove all `SmartSnapshot` logic, `_STOCK_SNAPSHOTS`, `_OPTION_SNAPSHOTS`, `_STOCK_VOLUME_SNAPSHOTS`, `_NIFTY_SNAPSHOT`, `_capture_and_compute_*()` functions, `get_*_ring_buffers_ref()` exports. Keep only the formatted SSOT write logic (stocks, options, nifty_index update). |
| `modules/strategy/direction_prediction.py` | Remove `ring_buffer_bias` mode entirely. Keep only `basic` and `post_settlement_bias`. Remove all imports/references to ring buffer data. |
| `modules/strategy/instrument_selection.py` | Remove `dynamic` mode entirely (see 2.5). Remove ring buffer imports. |
| `services/websocket_service.py` | Remove `set_ring_buffers_ref()` calls, `_ring_buffers_ref` global. |
| `source/system_configs.json` | Remove `market.websocket.smart_buffer` section entirely. |
| `source/strategy_configs.json` | Remove `direction_prediction.ring_buffer_bias` section. Remove `instrument_selection.dynamic` section. |

**Impact**: Direction prediction loses the `ring_buffer_bias` mode. `post_settlement_bias` becomes the primary mode (compares CE vs PE premium sums from the 09:10 snapshot). `basic` mode remains as fallback.

### 2.2 Google Sheets — COMPLETE REMOVAL

**Files to delete:**
- `modules/google_sheets/` — entire directory (6 files: `gsheets_setup.py`, `writer.py`, `formatter.py`, `template.py`, `reader.py`, `connection_test.py`)
- `services/google_sheets_service.py`

**Files to modify:**

| File | What to remove |
|------|----------------|
| `services/orchestrator.py` | Remove `start_google_sheets_service(state)` call. |
| `services/daily_scheduler.py` | Remove any Google Sheets startup/shutdown references. |
| `modules/utils/initialize_state.py` | Remove `google_sheets` heartbeat from `state["system"]["heartbeats"]`. |
| `source/system_configs.json` | Remove entire `google_sheets` section. |
| `source/credentials.json` | Remove `google_sheets` key (service account JSON). |
| `services/api_server.py` | Remove Google Sheets connectivity test endpoint, remove from `/test/connectivity` response. |
| `modules/utils/shutdown.py` | Remove Google Sheets cleanup. |

**Impact**: 9 spreadsheet tabs no longer synced. All data access is via REST API only. The Analytics and Reports pages in the frontend will serve the same data that was previously in Google Sheets.

### 2.3 Spread Filter — REMOVAL

**Files to modify:**

| File | What to remove |
|------|----------------|
| `modules/strategy/entry_filters.py` | Remove `check_spread_filter()` function and its call in the filter pipeline. |
| `source/strategy_configs.json` | Remove `entry_filters.spread` section entirely. |

### 2.4 Volume Filter — REMOVAL

**Files to modify:**

| File | What to remove |
|------|----------------|
| `modules/strategy/entry_filters.py` | Remove `check_volume_filter()` function (both stock and option volume checks) and its call in the filter pipeline. |
| `source/strategy_configs.json` | Remove `entry_filters.volume` section entirely. |

### 2.5 Dynamic Instrument Scoring — REMOVAL

**Files to modify:**

| File | What to remove |
|------|----------------|
| `modules/strategy/instrument_selection.py` | Remove `_select_dynamic()`, `_score_strike()` functions. Keep only `_select_custom()`. Remove `mode` check — always use custom logic. |
| `source/strategy_configs.json` | Remove `instrument_selection.mode` (always custom). Remove `instrument_selection.dynamic` section (candidate_range, velocity_weight, imbalance_weight, volume_weight). |

### 2.6 Terminal Display — REMOVAL

**Files to delete:**
- `modules/utils/terminal_display.py`

**Files to modify:**

| File | What to remove |
|------|----------------|
| `services/orchestrator.py` | Remove `start_display_service(state)` call. |
| `source/system_configs.json` | Remove entire `display` section (interval_seconds, clear_screen, sections toggles). |
| `modules/utils/initialize_state.py` | Remove display-related state if any. |

**Replace with**: Simple loguru `logger.info()` messages at service start/stop/fail points only. Example:
```
[SYS] WebSocket service started successfully
[SYS] Strategy service started successfully
[SYS] Snapshot service started — next trigger: pre_settlement @ 09:09
[ERR] WebSocket connection failed: timeout
```

### 2.7 Force Login / Force Fetch Flags — REMOVAL

**Files to modify:**

| File | What to remove |
|------|----------------|
| `source/system_configs.json` | Remove `broker.force_fetch` section entirely (`login`, `nifty50`, `instruments` flags). |
| `services/orchestrator.py` / `modules/utils/premarket_checks.py` | Remove conditional logic around `force_fetch` flags. Always re-auth and re-fetch on each Phase 1 / boot. |

**Rationale**: Every day at Phase 1 (08:00), we re-auth and re-fetch everything anyway. On first boot, same thing. The flags are redundant.

### 2.8 SSOT Dump Service — REMOVAL

**Files to modify:**

| File | What to remove |
|------|----------------|
| `services/background_service.py` | Remove SSOT dump thread/logic. |
| `source/system_configs.json` | Remove `services.ssot_dump` section. |

**Rationale**: The API server already exposes all state. Periodic JSON dumps to disk are unnecessary.

### 2.9 Startup Diagnostics Prints — REMOVAL

**Files to modify:**

| File | What to remove |
|------|----------------|
| `source/system_configs.json` | Remove `services.startup_diagnostics` section (print_capital, print_broker_positions, print_session_stats, print_leaderboard). |
| `services/orchestrator.py` | Remove `run_startup_diagnostics(state)` or simplify to a single "System ready" log line. |

### 2.10 ML Signal Data Recording — NO ACTION NEEDED

The `ML_Signal_Data_Plan.md` is a design doc only — no code was implemented for it. The ring buffer removal handles the data collection infrastructure that would have been used.

### 2.11 Leaderboard History Snapshots — REMOVAL

**Files to modify:**

| File | What to remove |
|------|----------------|
| `source/strategy_configs.json` | Remove `leaderboard.max_history_snapshots`. |
| Leaderboard module | Remove history snapshot accumulation logic (was for ML signal recording). Keep only `state["market_data"]["leaderboard"]["top_gainers"]` and `top_losers` as live arrays. |

---

## 3. Backend Changes

### 3.1 WebSocket: Direct Formatted SSOT Write (No Raw → Format Step)

**Current flow** (wasteful):
```
WS tick → state["market_data"]["_raw_feeds"][key] = raw_msg
         → data processor reads _raw_feeds → parses → writes to state["market_data"]["stocks"/"options"]
```

**New flow** (direct):
```
WS tick → data processor callback receives parsed tick
         → writes directly to state["market_data"]["stocks"/"options"]
         → NO _raw_feeds intermediate dict
```

**Files to modify:**

| File | Change |
|------|--------|
| `modules/data_management/websocket_data.py` | Rewrite `_process_loop()` to directly parse incoming ticks and write formatted data to SSOT. Remove `_raw_feeds` reading. Remove ring buffer capture logic. The loop becomes: receive tick → identify instrument (stock/option/nifty) → update SSOT dict with lock. |
| `brokers/upstox/websocket.py` | Instead of writing to `_raw_feeds`, call the data processor's update function directly with the parsed tick payload. |
| `modules/utils/initialize_state.py` | Remove `_raw_feeds` from `state["market_data"]`. |

**Performance gain**: Eliminates one dict copy per tick. ~800 ticks/sec × 2 dict operations saved = ~1600 fewer dict operations/sec.

### 3.2 WebSocket: Remove Sleep/Delay

**Current**: Data processor has `time.sleep(0.001)` (1ms) in its loop, and leaderboard has 50ms cycle.

**New approach**:
- Data processor: Use **event-driven** processing. The WS IO thread signals (via `threading.Event` or direct function call) when new data arrives. No polling loop with sleep.
- If event-driven is too complex for the Upstox SDK callback model, use `time.sleep(0)` (yield to OS scheduler) instead of `time.sleep(0.001)`.
- The leaderboard 50ms and position monitor 25ms cycles remain — these are already fast enough for the strategy's needs.

**Files to modify:**

| File | Change |
|------|--------|
| `modules/data_management/websocket_data.py` | Replace `time.sleep(0.001)` with `time.sleep(0)` or event-wait pattern. |
| `services/websocket_service.py` | Wire up event signaling if using event-driven approach. |

### 3.3 Always-On Services with Smart Sleep

**Design**: All services start at boot and run until process exit. Outside market hours (± buffer), they enter intelligent reduced-activity mode.

**Implementation per service:**

| Service | Market Hours Behavior | Off-Hours Behavior |
|---------|----------------------|-------------------|
| **API Server** | Full speed, all endpoints | Full speed (frontend always needs access) |
| **WebSocket IO** | Connected, receiving ticks | Disconnect. Reconnect once/hour for health check ping, then disconnect again. |
| **WebSocket DataProcessor** | Process every tick | Idle (no ticks coming in). Wake on reconnect health check. |
| **Leaderboard** | 50ms cycle | Sleep in 60s intervals. No data to rank. |
| **Signal Generator** | 50ms cycle | Idle. `trading_active=false` gates all signal emission. |
| **Position Workers** | 25ms monitor cycle | Idle. No active positions outside market. |
| **Snapshot Service** | Watch for trigger times | Sleep in 60s intervals. All snapshots have specific times. |
| **Background Service** | Capital sync every 1s | Capital sync every 60s. Status update every 30s. |
| **Schedule Service** | Manage trading_active flag | Track time, manage next-day transitions. |

**Implementation pattern** (each service loop):
```python
while state["system"]["is_running"]:
    if is_market_active(state):
        # Full-speed operation
        do_work()
        time.sleep(normal_interval)
    else:
        # Smart sleep mode
        do_minimal_work()  # or nothing
        time.sleep(off_hours_interval)  # 30-60s
```

**Files to modify:**
- `services/websocket_service.py` — add disconnect/reconnect cycle
- `services/strategy_service.py` — add market-hours gate to leaderboard, signal gen, and position workers
- `services/snapshot_service.py` — already time-gated, just ensure it doesn't exit
- `services/background_service.py` — add reduced frequency mode
- `services/schedule_service.py` — already always-on, ensure it handles day transitions

**Key constraint**: Services must NOT exit their threads. They loop forever (with varying sleep intervals) until `is_running=False`.

### 3.4 First Boot = Daily Reboot

**Current**: Orchestrator `main()` does a 13-step startup. Daily scheduler does Phase 1 (08:00) + Phase 2 (08:45) separately.

**New**: Unify so that first boot follows the exact same path as a daily 08:00 reboot:

```
Boot (first time or 08:00 daily):
    1. Load configs
    2. Setup runtime (dirs, logging)
    3. Clear previous day data (if within window)
    4. Auth with Upstox
    5. Fetch Nifty 50 list
    6. Fetch master contract
    7. Build instrument maps
    8. Connectivity checks
    9. Restore session (if resume enabled)
    10. Start ALL services
    11. Services enter smart-sleep if outside market hours

08:00 daily (if already running):
    1. Reset session data (positions, signals, snapshots, capital)
    2. Re-auth, re-fetch instruments (same as boot steps 4-8)
    3. Services wake up / reconnect as market approaches
```

**Files to modify:**
- `services/orchestrator.py` — merge `main()` and `start_trading_session()` into a single unified flow
- `services/daily_scheduler.py` — simplify to: Phase 1 = re-init data + auth + fetch, Phase 2 = set `trading_active=true`. No need to start/stop services.

### 3.5 Snapshot Timing: Dynamic Calculation from API

**Current**: Hardcoded times in config (09:08, 09:09, 09:15, 15:30).

**New**: Calculate dynamically from market calendar API data, with config fallback.

**Snapshot schedule:**

| Snapshot | Dynamic Calculation | Fallback |
|----------|-------------------|----------|
| Yesterday Complete | `previous_close + 30min` | 16:00 (day before) |
| Post Settlement | `market_open - 6min` | 09:09 |
| Market Open | `market_open` from API | 09:15 |
| Market End / EOD | `market_close + 15s` | 15:30:15 |
| Live Leaderboard | Continuous during market hours | Every 1s |
| Pre Market Leaderboard | `market_open - 7min` | 09:08 |

**Files to modify:**

| File | Change |
|------|--------|
| `source/system_configs.json` | Replace hardcoded snapshot times with offset-based config: `"post_settlement": {"offset_from": "market_open", "offset_minutes": -6, "fallback_time": "09:09:00"}` |
| `services/snapshot_service.py` | Read `state["system"]["market_day"]["open_time"]` and `close_time` from API. Calculate actual trigger times at service start. Fall back to config times if API data unavailable. |
| `modules/snapshots/` | No logic changes — they just capture at whatever time the service triggers them. |

### 3.6 Position Schema: Simplified 6-Column Primary View

**Current**: 6 categories with many nested fields (position_details, instrument_details, entry_details, exit_details, position_stats, advanced_details).

**New**: Keep ALL existing keys (no data loss), but define a **6-column primary view** for the frontend's main table display:

| # | Column | Source Field | Description |
|---|--------|-------------|-------------|
| 1 | **Symbol** | `instrument_details.symbol` + `instrument_details.option_type` + `instrument_details.strike` | e.g., "RELIANCE CE 2600" |
| 2 | **Direction** | `position_details.direction` + `position_details.category` | e.g., "BULLISH (GAINER)" |
| 3 | **Entry** | `entry_details.filled_price` + `entry_details.fill_time_ist` | Price @ time |
| 4 | **Current/Exit** | Active: `position_stats.current_ltp`; Closed: `exit_details.filled_price` | Live price or exit price |
| 5 | **PnL** | `position_stats.pnl` + `position_stats.pnl_pct` | Rs + % |
| 6 | **Status** | Active: holding time + exit trigger levels; Closed: `exit_details.trigger` + hold duration | Context-dependent |

**Backend SSOT changes**: None — keep the full schema as-is. The 6-column view is a **frontend presentation concern**. The API returns the full position dict; the frontend maps to the primary columns.

**However**, for closed positions, replace the `lots` column with **Entry Time** (`entry_details.fill_time_ist`) as a primary display field.

### 3.7 Console Output: Service Status Only

**Current**: Terminal display with formatted tables (leaderboard, positions, PnL, heartbeats).

**New**: Minimal console output via loguru:

```python
# Startup
logger.info("[BOOT] Config loaded — paper mode, 10 max positions")
logger.info("[AUTH] Upstox authentication successful")
logger.info("[DATA] Nifty 50 list fetched — 50 symbols")
logger.info("[DATA] Master contract fetched — 623 options mapped")
logger.info("[SVC]  API Server started on :8080")
logger.info("[SVC]  WebSocket connected — 673 instruments subscribed")
logger.info("[SVC]  Leaderboard engine started — 50ms cycle")
logger.info("[SVC]  Signal generator started — 4 position workers")
logger.info("[SVC]  Snapshot service started — next: post_settlement @ 09:09")
logger.info("[SVC]  Background service started — capital sync 1s")
logger.info("[SVC]  Schedule service started — market open 09:15")
logger.info("[READY] System ready for trading")

# Runtime (events only)
logger.info("[SNAP] Post-settlement snapshot captured — 50 stocks")
logger.info("[TRADE] Entry: RELIANCE CE 2600 @ 45.50 (GAINER/BULLISH)")
logger.info("[TRADE] Exit: RELIANCE CE 2600 @ 52.10 — TARGET +14.5% Rs +6600")
logger.info("[EOD] All positions squared off — 3 active → closed")

# Errors
logger.error("[WS] WebSocket disconnected — reconnecting in 5s")
logger.error("[ORDER] Entry order rejected: RELIANCE CE 2600 — insufficient margin")
```

No terminal clearing, no formatted tables, no periodic refresh.

---

## 4. Frontend Removals

### 4.1 Nifty 50 Index Card — REMOVE from Dashboard
Remove the "Nifty 50 Index" card (LTP/Open/High/Low) from the dashboard bottom row.

### 4.2 Google Sheets — REMOVE from everywhere
- **Credentials page**: Remove "Google Sheets" tab entirely
- **System page**: Remove "Google Sheets" tab entirely
- **Connections page**: Remove Google Sheets connectivity card
- **Status page**: Remove Google Sheets heartbeat from services list

### 4.3 API Server Tab — REMOVE from System page
Remove the "API Server" tab (host, port, instance_id are not user-configurable at runtime).

### 4.4 Terminal Prints Tab — REMOVE from System page
Remove the "Terminal" tab (display interval, clear_screen, section toggles). Terminal display is gone.

### 4.5 Separate Paper/Live Trading Tabs — MERGE
Remove separate "Paper Trading" and "Trading Mode" as distinct tabs. Merge into a single "Trading Mode" tab (see 5.3).

### 4.6 Strategy Leaderboard — REMOVE unnecessary fields
Remove from leaderboard tab:
- `top_count` and `bottom_count`
- `update_interval` (from leaderboard section — this is a backend-only perf setting)
- `min_stocks_for_ranking`
- `max_history_snapshots`

### 4.7 Spread & Volume Filters — REMOVE from Strategy
Remove "Spread" filter section and "Volume" filter section from Entry Filters tab.

### 4.8 Direction Prediction Modes — SIMPLIFY
Remove the multi-mode selector (basic / post_settlement_bias / ring_buffer_bias). Show one unified direction config section (see 5.3).

### 4.9 Dynamic Scoring — REMOVE from Instruments
Remove `dynamic` mode option and its config (candidate_range, velocity_weight, imbalance_weight, volume_weight) from Instruments tab.

### 4.10 Force Fetch Flags — REMOVE from System/Broker
Remove the `force_fetch` toggles (login, nifty50, instruments) from the Broker tab in System page.

---

## 5. Frontend Changes

### 5.1 New Sidebar Menu Structure

**Current (9 items)**:
```
Dashboard, Trades, Status, Strategy, System, Credentials, Logs, Connections, Settings
```

**New (10 items)**:
```
Dashboard          — Live overview + trading controls
Trades             — Active + closed positions
Analytics          — Leaderboard snapshots + overtake logs
Reports            — Historical data + Excel download
Status             — Service health + runtime info
Strategy           — Trading strategy configuration
System             — System configuration
Credentials        — API keys (Upstox only)
Logs               — Log viewer
Connections        — Backend connectivity + system controls
```

**Removed**: Settings (merge into System or a new Frontend Config tab within System)

### 5.2 Progress Bar: Load ALL Backend Data First

**Current**: Frontend renders immediately, then polls for data → UI shows empty/loading states.

**New**: On login/connect, show a progress bar that:
1. Fetches `/status` — system state, market data, capital
2. Fetches `/positions?status_filter=all` — all positions
3. Fetches `/config/file/strategy_configs` — strategy config
4. Fetches `/config/file/system_configs` — system config
5. Fetches `/scheduler/status` — scheduler state
6. Fetches `/market/data` — leaderboard, nifty index

Only after ALL 6 requests complete successfully does the UI render the main layout. Show progress: "Loading system status... Loading positions... Loading market data..." etc.

**Files to modify:**
- `state/RuntimeContext.tsx` — add `initialLoadComplete` flag
- `App.tsx` — show `<LoadingScreen>` until initialLoadComplete
- New component: `components/LoadingScreen.tsx` — progress bar + status text

### 5.3 Dashboard Redesign

**Current layout**:
```
[Market Overview Bar: Nifty LTP, Change%, Status, Mode, Trading]
[Resume/Pause] [Exit All]
[Positions Card] [P&L Card] [Capital Card] [Session Card]
[Strategy Activity] [Nifty 50 Index]  ← REMOVE Nifty 50 Index
```

**New layout**:
```
┌─────────────────────────────────────────────────────────────────┐
│  TRADING CONTROLS (CTA Bar)                                     │
│  [Resume/Pause Trading]  [Exit All Positions]  [Kill Switch]    │
│  Trading Status Indicator: 🟢 ONLINE / 🔴 OFFLINE / ⏸ PAUSED   │
└─────────────────────────────────────────────────────────────────┘

┌──────────────┐ ┌──────────────┐ ┌──────────────┐ ┌──────────────┐
│  POSITIONS   │ │    P & L     │ │   CAPITAL    │ │   SESSION    │
│  Active: 2   │ │ Total: +18K  │ │ Upstox: 5L   │ │ Phase: TRADE │
│  Closed: 15  │ │ Profit: +25K │ │ Used: 1.2L   │ │ Mode: Paper  │
│  Wins: 12    │ │ Loss: -7K    │ │ Available: 4L│ │ Signals: 42  │
│  Losses: 3   │ │ WinRate: 80% │ │ Span: 80K    │ │ Market: OPEN │
└──────────────┘ └──────────────┘ └──────────────┘ └──────────────┘

┌─────────────────────────────────────────────────────────────────┐
│  STRATEGY ACTIVITY                                              │
│  Signals Generated: 42 | Rejected: 35 | Executed: 7 | Active: 2│
└─────────────────────────────────────────────────────────────────┘
```

**Changes**:
1. **CTA Bar**: Add Kill Switch button (halts trading for the rest of today — sets `trading_active=false` + `is_halted=true`)
2. **Trading Status Indicator**: Persistent badge showing ONLINE (green) / OFFLINE (red) / PAUSED (yellow)
3. **Capital Card**: Replace "Net P&L" (duplicate) with **Upstox Capital** data:
   - Paper mode: Starting Capital, Current Capital
   - Live mode: Available Margin, Used Margin, Span Margin from `state["capital"]["equity"]`
4. **Remove Nifty 50 Index card** — replace the bottom-right with a wider Strategy Activity section, or leave as single full-width row

**New API endpoint needed**: `POST /control/kill_switch` — sets `trading_active=false`, `is_halted=true`, `halt_reason="KILL_SWITCH"`. Prevents re-enabling until next day reset.

### 5.4 Strategy Page Redesign

**Current tabs (8)**:
```
Trading Mode | Paper Trading | Leaderboard | Entry Filters | Direction | Instruments | Exit Conditions | Positions
```

**New tabs (6)**:
```
Trading Mode | Leaderboard | Entry Filters | Direction | Instruments | Exit & Positions
```

#### Tab: Trading Mode (MERGED)
Combines current "Trading Mode" + "Paper Trading" into one:
```
┌─ Mode ─────────────────────────────┐
│ [Paper] / [Live]  toggle           │
│                                     │
│ ── Paper Trading Settings ──        │  ← shown only when mode=paper
│ Starting Capital: [500000]          │
│ Simulate Charges: [✓]              │
│ Show Realistic PnL: [✓]            │
│                                     │
│ ── Live Trading Settings ──         │  ← shown only when mode=live
│ Place Actual Orders: [✓]           │
│ Require Broker Confirmation: [✓]   │
│                                     │
│ ── Order Placement ──               │  ← moved here from Instruments
│ Entry Price Source: [ask ▼]         │  ← applies to both modes
│ Entry Slippage Buffer %: [0.1]     │
│ Exit Price Source: [bid ▼]          │
│ Exit Slippage Buffer %: [0.1]      │
│ Disable Slippage (no OB): [✓]      │  ← only relevant for paper
└─────────────────────────────────────┘
```

**Rationale**: Order placement slippage settings are closely tied to trading mode. `disable_slippage_when_no_orderbook` is a paper-mode convenience — group it here.

#### Tab: Leaderboard (SIMPLIFIED)
```
┌─ Leaderboard Settings ─────────────┐
│ Enabled: [✓]                       │
│ Exclude Circuit Limits: [✓]        │
│ Circuit Limit Threshold %: [20.0]  │
│ Exclude Suspended Stocks: [✓]      │
└─────────────────────────────────────┘
```

Removed: `top_count`, `bottom_count`, `update_interval_ms`, `min_stocks_for_ranking`, `max_history_snapshots`.

#### Tab: Entry Filters (SIMPLIFIED)
```
┌─ Bootstrap Orders ──────────────────┐
│ Enabled: [✓]                        │
│ Wait for First Tick: [✓]            │
└─────────────────────────────────────┘

┌─ Change % Threshold ────────────────┐
│ Enabled: [✓]                        │
│ Mode: [auto_premarket ▼]            │
│ Gainer Min %: [1.5]                 │  ← shown when mode=custom
│ Loser Min %: [1.5]                  │  ← shown when mode=custom
│ Auto Premarket Snapshot Time: [09:10]│  ← shown when mode=auto
│ Use Rank 1 %: [✓]                   │  ← shown when mode=auto
└──────────────────────────────────────┘

┌─ Discard Overtakes ─────────────────┐
│ Enabled: [✓]                        │
│ Reject Pair Flip: [✓]              │
│ Pair Cooldown (s): [0.0]           │
│ Symbol Cooldown (s): [0.0]         │
└──────────────────────────────────────┘

┌─ Premium Range ─────────────────────┐
│ Enabled: [✓]                        │
│ Min LTP: [40]                       │
│ Max LTP: [450]                      │
└──────────────────────────────────────┘
```

Removed: Spread filter, Volume filter.

#### Tab: Direction (SINGLE SECTION)
No mode selector. Just the configuration for `post_settlement_bias` (the only meaningful mode besides `basic`):

```
┌─ Direction Prediction ──────────────┐
│ Mode: [post_settlement_bias ▼]      │  ← basic | post_settlement_bias
│ Reject on Conflict: [✗]            │
│ Allow Neutral: [✓]                  │
│                                      │
│ ── Post-Settlement Bias ──           │  ← shown when mode=post_settlement
│ Bucket: [ITM ▼]                     │  ← ATM | OTM | ITM
│ Strike Offset: [0]                  │
│ Threshold %: [0.5]                  │
│ Strike Count: [3]                   │
│                                      │
│ Smoothing Enabled: [✗]             │
│ Smoothing Periods: [3]             │
└──────────────────────────────────────┘
```

#### Tab: Instruments (SIMPLIFIED)
```
┌─ Strike Selection ──────────────────┐
│ Strike Offset: [2]                  │
│ Strike Reference: [ITM ▼]          │  ← ATM | OTM | ITM
└──────────────────────────────────────┘
```

Removed: `mode` (always custom), `dynamic` section, `order_placement` (moved to Trading Mode).

#### Tab: Exit & Positions (MERGED)
```
┌─ Exit Conditions ───────────────────┐    ┌─ Position Limits ───────────────┐
│ Stop Loss                            │    │ Max Positions: [10]             │
│   Enabled: [✓]  Percentage: [-20%]  │    │ Size (Lots): [10]              │
│ Target                               │    │ Max Per Symbol: [1]            │
│   Enabled: [✓]  Percentage: [15%]   │    │ Monitor Interval (ms): [25]    │
│ Trailing Stop                        │    │ Confirm Timeout (s): [3]       │
│   Enabled: [✓]  Activation: [7%]    │    │ Exit Retry Attempts: [3]       │
│   Trail Distance: [3%]              │    │ Exit Timeout (s): [30]         │
│ Trailing Target                      │    │                                │
│   Enabled: [✓]  Activation: [15%]   │    │ ── Broker Sync ──              │
│   Extend Distance: [5%]             │    │ Enabled: [✓]                   │
│   Max Extension: [30%]              │    │ Manual Detection: [✓]          │
│ Time Exit                            │    │ Poll Interval (s): [1]         │
│   Enabled: [✓]  Holding (s): [1200] │    └─────────────────────────────────┘
│ EOD Exit                             │
│   Enabled: [✓]  Time: [15:28]       │
└──────────────────────────────────────┘
```

### 5.5 System Page Redesign

**Current tabs (9)**:
```
Broker | Auth | Market | Data | Snapshots | Terminal | Google Sheets | Services | API Server
```

**New tabs (6)**:
```
Broker | Auth | Market | Data | Snapshots | Services | Frontend
```

#### Tab: Broker (SIMPLIFIED)
```
┌─ API Timeouts ──────────────────────┐
│ Order Rate Limit: [20]              │
│ Position Rate Limit: [20]           │
│ Order Request Timeout: [10]         │
│ Position Sync Timeout: [10]         │
│ Nifty Fetch Timeout: [10]           │
│ Master Contract Timeout: [60]       │
│ Browser Auth Timeout (ms): [60000]  │
└──────────────────────────────────────┘
```

Removed: `force_fetch` section (login, nifty50, instruments).

#### Tab: Snapshots (DYNAMIC TIMING)
```
┌─ Snapshot Schedule ─────────────────────────────────────────────┐
│                                                                  │
│  Pre Market Leaderboard                                          │
│    Enabled: [✓]                                                  │
│    Offset From: [market_open]  Offset Minutes: [-7]              │
│    Fallback Time: [09:08:00]                                     │
│    Calculated Time: 09:08:00 (from API: market_open=09:15)       │
│                                                                  │
│  Post Settlement                                                 │
│    Enabled: [✓]                                                  │
│    Offset From: [market_open]  Offset Minutes: [-6]              │
│    Fallback Time: [09:09:00]                                     │
│    Calculated Time: 09:09:00                                     │
│                                                                  │
│  Market Open                                                     │
│    Enabled: [✓]                                                  │
│    Offset From: [market_open]  Offset Minutes: [0]               │
│    Fallback Time: [09:15:00]                                     │
│    Calculated Time: 09:15:00                                     │
│                                                                  │
│  Market End / EOD                                                │
│    Enabled: [✓]                                                  │
│    Offset From: [market_close]  Offset Minutes: [0]              │
│    Offset Seconds: [15]                                          │
│    Fallback Time: [15:30:15]                                     │
│    Calculated Time: 15:30:15                                     │
│                                                                  │
│  Live Leaderboard                                                │
│    Enabled: [✓]                                                  │
│    Update Interval (s): [1]                                      │
│                                                                  │
└──────────────────────────────────────────────────────────────────┘
```

#### Tab: Services (ACTUAL SERVICE CONFIGS)
```
┌─ Background Service ────────────────┐
│ Capital Sync Interval (s): [1]      │
│ Off-Hours Sync Interval (s): [60]   │  ← NEW
└──────────────────────────────────────┘

┌─ Session Management ────────────────┐
│ Resume on Restart: [✓]             │
│ Close Positions on Startup: [✗]    │
└──────────────────────────────────────┘

┌─ System Status ─────────────────────┐
│ Enabled: [✓]                        │
│ Update Interval (s): [10]           │
└──────────────────────────────────────┘

┌─ Daily Scheduler ───────────────────┐
│ Enabled: [✓]                        │
│ Premarket Check Time: [08:00:00]    │
│ Trading Start Offset (min): [30]    │
│ Auto Continue Daily: [✓]           │
│ Use Manual Timings: [✗]            │
│ Manual Premarket Time: [08:00:00]   │  ← shown when manual=true
│ Manual Trading Start: [08:45:00]    │  ← shown when manual=true
│ Manual Auto Shutdown: [15:45:00]    │  ← shown when manual=true
└──────────────────────────────────────┘
```

#### Tab: Frontend (NEW — replaces Settings page)
```
┌─ Polling Intervals ────────────────┐
│ Status Poll (ms): [3000]           │
│ Positions Poll (ms): [3000]        │
│ Logs Poll (ms): [5000]             │
│ Live Leaderboard Poll (ms): [2000] │  ← NEW for Analytics page
└─────────────────────────────────────┘

┌─ Appearance ───────────────────────┐
│ Theme: [Deep Ocean ▼]              │
│ Auto Refresh: [✓]                  │
└─────────────────────────────────────┘

┌─ Backend Connection ───────────────┐
│ Base URL: [http://127.0.0.1:8080]  │
│ Username: [admin]                  │
│ Password: [••••••••]               │
└─────────────────────────────────────┘
```

### 5.6 Credentials Page — Simplified

**Current tabs**: Upstox | Google Sheets

**New**: Single page, no tabs (Google Sheets removed):
```
┌─ Upstox API Credentials ───────────┐
│ API Key: [••••••••]                 │
│ API Secret: [••••••••]              │
│ Redirect URI: [https://...]         │
│ TOTP Key: [••••••••]                │
│ Mobile Number: [••••••••]           │
│ PIN: [••••]                         │
│                                      │
│ [Test Connection]  [Save]            │
└──────────────────────────────────────┘
```

### 5.7 Logs Page — Compact Filter Row

**Current**: System/Strategy log selection below the filter bar, taking extra vertical space.

**New**: All controls in ONE horizontal row:
```
┌─────────────────────────────────────────────────────────────────────┐
│ Log: [System ▼]  Level: [ALL ▼]  Search: [________]  Tags: [___]  │
│ [Apply]                                                              │
└─────────────────────────────────────────────────────────────────────┘
│                                                                      │
│  2026-03-16 09:15:30.123 | INFO | [SVC] WebSocket connected        │
│  2026-03-16 09:15:31.456 | INFO | [TRADE] Entry: RELIANCE CE 2600  │
│  ...                                                                 │
└──────────────────────────────────────────────────────────────────────┘
```

The log file selector becomes a dropdown in the same row as level/search/tags.

### 5.8 Connections Page — Add Backend Config

Add a "Backend Connection" section (currently only in Settings):
```
┌─ Backend Connection ────────────────┐
│ Status: 🟢 Connected                │
│ Base URL: http://127.0.0.1:8080     │
│ Latency: 12ms                       │
│ [Test Connection]                    │
└──────────────────────────────────────┘
```

Remove Google Sheets connectivity card. Keep Upstox API card.

### 5.9 Analytics Page (NEW)

**Purpose**: Display all leaderboard snapshots and overtake logs — replaces the Google Sheets tabs.

**Layout**:
```
┌─────────────────────────────────────────────────────────────────────┐
│  Analytics                                                           │
│                                                                      │
│  Tab: [Live LB] [Pre Market] [Post Settlement] [Market Open] [EOD] │
│       [Overtake Logs]                                                │
└─────────────────────────────────────────────────────────────────────┘
```

**Each tab displays**:

| Tab | Data Source | Content |
|-----|------------|---------|
| **Live Leaderboard** | `/market/data` → leaderboard | Top 50 gainers + losers, live updating (poll interval configurable) |
| **Pre Market** | `/snapshots/pre_market` | Leaderboard snapshot from ~09:08 |
| **Post Settlement** | `/snapshots/post_settlement` | Option premiums snapshot from ~09:09 |
| **Market Open** | `/snapshots/market_open` | Leaderboard at 09:15 |
| **EOD** | `/snapshots/eod` | End-of-day leaderboard + final state |
| **Overtake Logs** | `/analytics/overtakes` | All rank-1 overtake events with timestamps, symbols, change% |

**New API endpoints needed**:
- `GET /snapshots/{snapshot_name}` — returns saved snapshot CSV data as JSON
- `GET /analytics/overtakes` — returns overtake event history from `state["strategy"]["state"]["overtake_churn_tracker"]` plus any accumulated log

### 5.10 Reports Page (NEW)

**Purpose**: Historical data access, date-based filtering, Excel download.

**Layout**:
```
┌─────────────────────────────────────────────────────────────────────┐
│  Reports                                                             │
│                                                                      │
│  Date: [2026-03-16 ▼]  ← date picker, lists available dates         │
│                                                                      │
│  Tab: [Positions Summary] [Trades Detail] [Signals Log]              │
│                                                                      │
│  [Download Excel Bundle]  ← downloads all tabs for selected date     │
└─────────────────────────────────────────────────────────────────────┘
```

**Each tab displays**:

| Tab | Content |
|-----|---------|
| **Positions Summary** | All closed positions for selected date — P&L, win/loss, totals |
| **Trades Detail** | Full trade-by-trade breakdown with entry/exit times, prices, triggers |
| **Signals Log** | All signals generated (passed + rejected) with filter results |

**Backend data source**: CSV files already saved per session in the data directory. Need new API endpoints:
- `GET /reports/dates` — list available report dates (based on saved session CSVs)
- `GET /reports/{date}/positions` — return positions for that date
- `GET /reports/{date}/trades` — return trades for that date
- `GET /reports/{date}/signals` — return signals log for that date
- `GET /reports/{date}/download` — return bundled Excel file (use `openpyxl` to create xlsx with multiple sheets)

### 5.11 Trades Page Improvements

#### Closed Positions: Entry Time instead of Lots
```
Current columns: Mode | Symbol | Type | Strike | Entry Price | Exit Price | PnL% | Trigger | Hold Time
New columns:     Mode | Symbol | Type | Strike | Entry Price | Exit Price | PnL% | Trigger | Entry Time
```

Replace "Hold Time" or "Lots" (whichever is less useful) with `entry_details.fill_time_ist` formatted as "HH:MM:SS".

#### Expandable Row Detail
When clicking the dropdown arrow on a closed trade, show a detail panel with **switchable column groups** based on the position SSOT schema categories:

```
┌─ RELIANCE CE 2600 — Closed ─────────────────────────────────────────┐
│                                                                      │
│  View: [Position Details] [Entry Details] [Exit Details]             │
│        [Position Stats] [Advanced Details]                           │
│                                                                      │
│  ── Position Details ──                                              │
│  ID: POS_1710583850_RELIANCE                                         │
│  Status: CLOSED    Mode: paper    Category: GAINER                   │
│  Direction: BULLISH    Outcome: WIN    Worker: 2                     │
│  Created: 09:15:30    Closed: 09:16:40                               │
│                                                                      │
└──────────────────────────────────────────────────────────────────────┘
```

Each view button switches the detail content to show the fields from that SSOT category.

### 5.12 Status Page Improvements

#### Services: Horizontal Cards
**Current**: Small square cards in a grid.

**New**: Full-width horizontal cards:
```
┌─────────────────────────────────────────────────────────────────────┐
│ 🟢 WebSocket IO          Running    Heartbeat: 2s ago    Thread     │
├─────────────────────────────────────────────────────────────────────┤
│ 🟢 WebSocket Processor   Running    Heartbeat: 2s ago    Thread     │
├─────────────────────────────────────────────────────────────────────┤
│ 🟢 Leaderboard Engine    Running    Heartbeat: 1s ago    Thread     │
├─────────────────────────────────────────────────────────────────────┤
│ 🟢 Signal Generator      Running    Heartbeat: 1s ago    Thread     │
├─────────────────────────────────────────────────────────────────────┤
│ 🟢 Position Workers (4)  Running    Heartbeat: 1s ago    Thread     │
├─────────────────────────────────────────────────────────────────────┤
│ 🟢 Background Service    Running    Heartbeat: 3s ago    Thread     │
├─────────────────────────────────────────────────────────────────────┤
│ 🟢 Snapshot Service      Running    Heartbeat: 5s ago    Thread     │
├─────────────────────────────────────────────────────────────────────┤
│ 🟢 API Server            Running    Port: 8080           FastAPI    │
└─────────────────────────────────────────────────────────────────────┘
```

Removed: Google Sheets service card.

#### Runtime: Better Category Headers
```
┌─ SYSTEM ────────────────────────────────────────────────────────────┐
│  Is Running: ✓    Trading Active: ✓    Mode: paper                  │
│  Market Status: OPEN    Session Date: 2026-03-16                    │
├─ PERFORMANCE ───────────────────────────────────────────────────────┤
│  Positions: 2 active / 15 closed    Total PnL: +18,500             │
│  Realized: +20,200    Unrealized: -1,700                            │
├─ SCHEDULER ─────────────────────────────────────────────────────────┤
│  Phase: PHASE_2    Auto Continue: ✓                                 │
├─ CONNECTIVITY ──────────────────────────────────────────────────────┤
│  Backend: Connected    Last Status Poll: 2s ago                     │
│  Last Positions Poll: 3s ago                                        │
└──────────────────────────────────────────────────────────────────────┘
```

Headers/category dividers are visually prominent (bold, accent color, horizontal rule).

### 5.13 Frontend 8AM Flow

**Flow when daily reset occurs at 08:00**:

1. Backend resets session data (positions → empty, signals → empty, snapshots → reset flags)
2. Frontend detects `session_date` change in status poll
3. Frontend shows brief "Session Reset — Loading new day..." overlay
4. Frontend re-fetches all data (same flow as initial load)
5. UI renders with empty/zeroed data (no positions, no signals, no PnL)
6. As Phase 1 completes and Phase 2 starts, data populates naturally through polls
7. Snapshots appear as they're captured (post-settlement, market open, etc.)

**Key**: The frontend should NEVER show stale yesterday data after 08:00. If session_date changes, clear local state and re-fetch.

---

## 6. Config File Changes

### 6.1 system_configs.json — Final Structure

```jsonc
{
  "broker": {
    "name": "upstox",
    "api": {
      "order_rate_limit": 20,
      "position_rate_limit": 20,
      "order_request_timeout": 10,
      "position_sync_timeout": 10,
      "nifty_fetch_timeout": 10,
      "master_contract_timeout": 60,
      "browser_auth_timeout_ms": 60000
    }
    // REMOVED: force_fetch
  },

  "auth": {
    "token_reset_time": "03:30",
    "token_expiry_buffer_min": 5,
    "headless": true,
    "login_timeout_sec": 60,
    "playwright_args": ["--disable-web-security", "--no-sandbox", "--disable-blink-features=AutomationControlled"]
  },

  "market": {
    "ignore_market_hours": false,
    "timing": {
      "market_open": "09:15:00",
      "market_close": "15:30:00",
      "square_off_time": "15:28:00"
    },
    "market_calendar": {
      "enabled": true,
      "ignore_market_day": false,
      "use_api_timings": true,
      "exchange": "NFO",
      "api_timeout_seconds": 10,
      "fallback_to_config_on_error": true
    },
    "nifty_fetcher": {
      "csv_url": "https://www.niftyindices.com/IndexConstituent/ind_nifty50list.csv",
      "expected_symbols": 50,
      "cache_filename": "ind_nifty50list.csv",
      "user_agent": "Mozilla/5.0 ..."
      // REMOVED: status_update_enabled (no terminal display)
    },
    "instruments": {
      "master_filename": "master.json",
      "master_gz_filename": "master.json.gz",
      "atm_strike_range": 6,
      "segments": {"stocks": "NSE_EQ", "options": "NSE_FO"},
      "option_types": ["CE", "PE"],
      "expiry_days_ahead": 7,
      "weekly_only": false,
      "default_strike_step": 0.05
      // REMOVED: status_update_enabled
    },
    "websocket": {
      "subscription_mode": "full",
      "heartbeat_interval_seconds": 15,
      "log_interval_seconds": 60,
      "off_hours_reconnect_interval_seconds": 3600  // NEW: reconnect once/hour
      // REMOVED: smart_buffer (ring buffers gone)
    }
  },

  "data": {
    "logging": {
      "level": "INFO",
      "rotation_size_mb": 10,
      "retention_days": 7
    },
    "clear_on_startup": {
      "enabled": true,
      "clear_logs": true,
      "clear_snapshots": true,
      "clear_session_state": true,
      "time_window": {
        "enabled": true,
        "earliest": "08:30:00",
        "latest": "08:45:00"
      }
    },
    "data_cleanup": {
      "enabled": true,
      "retention_days": 3
    }
  },

  "snapshots": {
    "pre_market_leaderboard": {
      "enabled": true,
      "offset_from": "market_open",
      "offset_minutes": -7,
      "fallback_time": "09:08:00",
      "window_seconds": 200,
      "format": "csv",
      "filename": "pre_market_leaderboard.csv"
    },
    "post_settlement": {
      "enabled": true,
      "offset_from": "market_open",
      "offset_minutes": -6,
      "fallback_time": "09:09:00",
      "window_seconds": 300,
      "format": "csv",
      "filename": "post_settlement.csv"
    },
    "market_open": {
      "enabled": true,
      "offset_from": "market_open",
      "offset_minutes": 0,
      "fallback_time": "09:15:00",
      "window_seconds": 2,
      "format": "csv",
      "filename": "market_open.csv"
    },
    "eod": {
      "enabled": true,
      "offset_from": "market_close",
      "offset_minutes": 0,
      "offset_seconds": 15,
      "fallback_time": "15:30:15",
      "window_seconds": 600,
      "format": "csv",
      "filename": "EOD.csv"
    },
    "live_leaderboard": {
      "enabled": true,
      "update_interval_seconds": 1,
      "filename": "live_leaderboard.csv"
    }
  },

  // REMOVED: display (terminal gone)
  // REMOVED: google_sheets (completely gone)

  "services": {
    "background_service": {
      "capital_sync_interval_seconds": 1,
      "off_hours_sync_interval_seconds": 60  // NEW
    },
    "resume": {
      "resume_on_restart": true,
      "close_positions_on_startup": false
    },
    // REMOVED: startup_diagnostics
    // REMOVED: ssot_dump
    "system_status": {
      "enabled": true,
      "update_interval_seconds": 10
    }
  },

  "api_server": {
    "enabled": true,
    "host": "0.0.0.0",
    "port": 8080,
    "instance_id": "local",
    "cors_origins": ["*"],
    "state_broadcast_interval_seconds": 3
  },

  "gui_auth": {
    "username": "admin",
    "password": "trading123"
  },

  "daily_scheduler": {
    "enabled": true,
    "premarket_check_time": "08:00:00",
    "trading_start_offset_minutes": 30,
    "auto_continue_daily": true,
    "use_manual_timings": false,
    "manual_premarket_time": "08:00:00",
    "manual_trading_start_time": "08:45:00",
    "manual_auto_shutdown_time": "15:45:00"
  }
}
```

### 6.2 strategy_configs.json — Final Structure

```jsonc
{
  "trading_mode": {
    "mode": "paper",
    "place_actual_orders": false,
    "require_broker_confirmation": false
  },

  "leaderboard": {
    "enabled": true,
    // REMOVED: update_interval_ms (hardcode 50ms in code)
    // REMOVED: top_count, bottom_count (always 50)
    // REMOVED: min_stocks_for_ranking (always rank all available)
    // REMOVED: max_history_snapshots (no history accumulation)
    "exclude_circuit_limits": true,
    "circuit_limit_threshold_pct": 20.0,
    "exclude_suspended_stocks": true
  },

  "entry_filters": {
    "bootstrap_orders": {
      "enabled": true,
      "wait_for_first_tick": true
    },
    "change_pct_threshold": {
      "enabled": false,
      "mode": "auto_premarket",
      "gainer_min_pct": 1.5,
      "loser_min_pct": 1.5,
      "auto_premarket": {
        "snapshot_time": "09:10",
        "use_rank_1_pct": true
      }
    },
    "discard_overtakes": {
      "enabled": true,
      "reject_pair_flip": true,
      "pair_cooldown_seconds": 0.0,
      "symbol_cooldown_seconds": 0.0
    },
    // REMOVED: spread
    // REMOVED: volume
    "premium": {
      "enabled": false,
      "min_ltp": 40,
      "max_ltp": 450
    }
  },

  "direction_prediction": {
    "mode": "post_settlement_bias",  // "basic" | "post_settlement_bias"
    "reject_on_conflict": false,
    "allow_neutral": true,
    "post_settlement_bias": {
      "bucket": "ITM",
      "strike_offset": 0,
      "threshold_pct": 0.5,
      "strike_count": 3
    },
    // REMOVED: ring_buffer_bias
    "smoothing_enabled": false,
    "smoothing_periods": 3
  },

  "instrument_selection": {
    // REMOVED: mode (always custom)
    "strike_offset": 2,
    "strike_reference": "ITM",
    // REMOVED: dynamic section
    "order_placement": {
      "entry_price_source": "ask",
      "entry_slippage_buffer_pct": 0.1,
      "exit_price_source": "bid",
      "exit_slippage_buffer_pct": 0.1,
      "disable_slippage_when_no_orderbook": true
    }
  },

  "exit_conditions": {
    "stop_loss": {
      "enabled": true,
      "percentage": -20.0
    },
    "target": {
      "enabled": true,
      "percentage": 15.0
    },
    "trailing_stop": {
      "enabled": true,
      "activation_pct": 7.0,
      "trail_distance_pct": 3.0
    },
    "trailing_target": {
      "enabled": true,
      "activation_pct": 15.0,
      "extend_distance_pct": 5.0,
      "max_extension_pct": 30.0
    },
    "time_exit": {
      "enabled": true,
      "holding_seconds": 1200
    },
    "eod_exit": {
      "enabled": true,
      "square_off_time": "15:28:00"
    }
    // REMOVED: dynamic_exit (never implemented)
  },

  "positions": {
    "max_positions": 10,
    "position_size_lots": 10,
    "max_positions_per_symbol": 1,
    "monitor_interval_ms": 25,
    "confirmation_timeout_seconds": 3,
    "exit_retry_attempts": 3,
    "exit_timeout_seconds": 30,
    "broker_sync": {
      "enabled": true,
      "manual_detection_enabled": true,
      "poll_interval_seconds": 1
    }
  },

  "paper_trading": {
    "starting_capital": "500000",
    "simulate_charges": true,
    "show_realistic_pnl": true
  }
}
```

---

## 7. SSOT Schema Changes

### Removals from SSOT

```python
# state["market_data"]
del state["market_data"]["_raw_feeds"]  # No more raw buffer
# leaderboard.history removed (no ML snapshot accumulation)

# state["system"]["heartbeats"]
del state["system"]["heartbeats"]["google_sheets"]  # Service removed
```

### Additions to SSOT

```python
# state["system"]
state["system"]["kill_switch_active"] = False  # NEW: kill switch flag (persists until next day reset)

# state["snapshots_data"] — NEW section for serving snapshot data via API
state["snapshots_data"] = {
    "pre_market_leaderboard": None,  # Populated when snapshot captured
    "post_settlement": None,
    "market_open": None,
    "eod": None,
    "live_leaderboard": None
}

# state["analytics"] — NEW section for overtake logs
state["analytics"] = {
    "overtake_log": []  # List of all overtake events today
    # Each entry: {timestamp_ist, symbol, category, prev_rank, new_rank, change_pct, prev_symbol}
}
```

### SSOT Lock Mapping (unchanged)

```python
state["locks"] = {
    "config": RLock(),
    "system": RLock(),
    "market_data": RLock(),
    "strategy": RLock(),
    "signals": RLock(),
    "positions": RLock(),
    "capital": RLock()
}
```

`snapshots_data` uses `market_data` lock (read-heavy, write-once).
`analytics` uses `strategy` lock (written by signal generator).

---

## 8. Implementation Order & Dependencies

### Phase 1: Backend Cleanup (remove dead code)

```
Step 1.1: Remove Google Sheets
  - Delete modules/google_sheets/ directory
  - Delete services/google_sheets_service.py
  - Remove from orchestrator.py, daily_scheduler.py, initialize_state.py
  - Remove from system_configs.json, credentials.json
  - Remove from api_server.py (connectivity test)

Step 1.2: Remove Ring Buffers
  - Strip SmartSnapshot from websocket_data.py
  - Remove ring_buffer_bias from direction_prediction.py
  - Remove dynamic mode from instrument_selection.py
  - Remove smart_buffer from system_configs.json
  - Remove ring_buffer_bias and dynamic sections from strategy_configs.json

Step 1.3: Remove Spread & Volume Filters
  - Remove from entry_filters.py
  - Remove from strategy_configs.json

Step 1.4: Remove Terminal Display
  - Delete terminal_display.py
  - Remove from orchestrator.py
  - Remove display section from system_configs.json

Step 1.5: Remove Force Fetch, SSOT Dump, Startup Diagnostics
  - Remove force_fetch from system_configs.json and orchestrator.py
  - Remove ssot_dump from background_service.py and system_configs.json
  - Remove startup_diagnostics from system_configs.json and orchestrator.py

Step 1.6: Remove Leaderboard History
  - Remove history accumulation from leaderboard module
  - Remove max_history_snapshots from strategy_configs.json
```

**Dependency**: None. These are pure removals. Test after each step that the system still boots.

### Phase 2: Backend Enhancements

```
Step 2.1: WebSocket Direct Write
  - Rewrite websocket_data.py to write formatted data directly to SSOT
  - Remove _raw_feeds from initialize_state.py
  - Update websocket IO to call processor directly (or remove intermediate dict)

Step 2.2: Remove WebSocket Sleep
  - Replace time.sleep(0.001) with time.sleep(0) or event-driven processing

Step 2.3: Always-On Services
  - Add smart-sleep loops to all services
  - Add off_hours_reconnect_interval to websocket config
  - Add off_hours_sync_interval to background service config
  - Ensure services never exit their threads

Step 2.4: Unified Boot/Reset Flow
  - Merge orchestrator main() and start_trading_session()
  - Daily scheduler becomes: reset → re-init → services already running

Step 2.5: Dynamic Snapshot Timing
  - Update snapshot config schema (offset_from, offset_minutes, fallback_time)
  - Update snapshot_service.py to calculate times from market_day API data

Step 2.6: New API Endpoints
  - POST /control/kill_switch
  - GET /snapshots/{name}
  - GET /analytics/overtakes
  - GET /reports/dates
  - GET /reports/{date}/positions
  - GET /reports/{date}/trades
  - GET /reports/{date}/signals
  - GET /reports/{date}/download

Step 2.7: SSOT Updates
  - Add snapshots_data section
  - Add analytics section (overtake_log)
  - Add kill_switch_active flag
  - Write overtake events to analytics.overtake_log
```

**Dependencies**: 2.1 before 2.2. 2.3 depends on 2.1 (services need to know about new WS model). 2.6 depends on 2.5 and 2.7.

### Phase 3: Frontend Overhaul

```
Step 3.1: Progress Bar / Loading Screen
  - New LoadingScreen component
  - RuntimeContext initialLoadComplete flag
  - App.tsx gating

Step 3.2: Sidebar Restructure
  - Update App.tsx routes: add Analytics, Reports
  - Update Sidebar.tsx: new menu items

Step 3.3: Dashboard Redesign
  - Add CTA bar (Kill Switch, Trading Indicator)
  - Replace Capital card content (Upstox Capital)
  - Remove Nifty 50 Index card

Step 3.4: Strategy Page Redesign
  - Merge Trading Mode + Paper Trading tabs
  - Move Order Placement to Trading Mode
  - Simplify Leaderboard, Entry Filters, Direction, Instruments tabs
  - Merge Exit + Positions tabs

Step 3.5: System Page Redesign
  - Remove Terminal, Google Sheets, API Server tabs
  - Add Frontend tab (polling, appearance, connection)
  - Update Snapshots tab (dynamic timing UI)
  - Update Services tab (actual configs)

Step 3.6: Credentials Page Simplification
  - Remove Google Sheets tab
  - Single page layout

Step 3.7: Logs Page Compact Layout
  - Move file selector to dropdown in filter row

Step 3.8: Analytics Page (NEW)
  - 6 sub-tabs for leaderboard snapshots + overtake logs
  - Polling for live leaderboard

Step 3.9: Reports Page (NEW)
  - Date picker
  - Positions summary, trades detail, signals log tabs
  - Excel download button

Step 3.10: Trades Page Improvements
  - Entry time in closed positions
  - Expandable row with switchable column groups

Step 3.11: Status Page Improvements
  - Horizontal service cards
  - Category-highlighted runtime info

Step 3.12: Session Reset Detection
  - Detect session_date change
  - Clear local state + re-fetch

Step 3.13: Remove Settings Page
  - Merge all settings into System > Frontend tab
  - Remove Settings from sidebar
```

**Dependencies**: 3.1 before 3.2 (loading needs to work before new pages). 3.2 before 3.8/3.9 (routes must exist). 3.5 before 3.13 (Frontend tab must exist before removing Settings).

---

## 9. Discussion: Order Placement & Retries

### Current Order Flow
```
Signal → calculate limit price (ask + slippage) → place LIMIT order → confirm fill
Paper: instant fill at limit price
Live: poll /v2/order/details until status=complete or timeout (3s)
```

### Your Question: IOC with Multi-Level Best Bids/Asks?

**Idea**: Use IOC (Immediate or Cancel) order type. Place at best few ask levels to ensure fill. If partial fill, handle remainder.

**Analysis**:

**Pros**:
- Faster fill (no waiting for limit to match)
- More realistic pricing (market impact included)

**Cons / Risks**:
1. **Partial fills**: IOC may fill 300 of 1000 qty → need to manage partial position + retry for remaining
2. **Sell-side danger**: If you place IOC sell at multiple bid levels, you could accidentally sell MORE than you own (if fills happen faster than expected)
3. **Broker confirmation latency**: Upstox HFT endpoint is fast (~50-100ms), but you still need to confirm the order status before you can act on it. This creates a state where you have an "in-flight" order.
4. **Complexity**: Managing partial fills, retries, and position accounting for partial quantities is significantly more complex than the current "all-or-nothing at limit" approach.

**Recommendation**: **Stay with current LIMIT approach for now.** Here's why:

1. The current approach works: LIMIT at ask + 0.1% slippage fills within 50-100ms on the HFT endpoint for liquid Nifty 50 options.
2. Your holding period is 20 minutes (1200s time exit). The 50-100ms fill latency is negligible.
3. IOC multi-level adds ~200 lines of complex state management code for a marginal latency improvement.
4. The risk of partial fills and dangling sell orders in production is real and hard to test thoroughly in paper mode.

**If you want to pursue this later**: Implement it as a separate `order_strategy` config option ("limit" vs "ioc_aggressive") that can be toggled independently. But for v3 launch, keep it simple.

### Retry Logic (Current)
```
Entry: 1 attempt, 3s timeout → reject signal if fails
Exit: 3 retry attempts, 30s total timeout → force market order on final retry
```

This is sensible. The exit retry with escalation to market order is important for risk management (you MUST be able to exit). Keep as-is.

---

## Summary: File Change Count

### Backend

| Action | Count | Files |
|--------|-------|-------|
| **Delete** | 8 | 6× google_sheets/, google_sheets_service.py, terminal_display.py |
| **Major rewrite** | 3 | websocket_data.py, orchestrator.py, daily_scheduler.py |
| **Moderate edit** | 8 | entry_filters.py, direction_prediction.py, instrument_selection.py, background_service.py, strategy_service.py, snapshot_service.py, websocket_service.py, api_server.py |
| **Config edit** | 2 | system_configs.json, strategy_configs.json |
| **Minor edit** | 4 | initialize_state.py, shutdown.py, schedule_service.py, config_loader.py |
| **New files** | 0 | (all changes are in existing files + new API endpoints in api_server.py) |

### Frontend

| Action | Count | Files |
|--------|-------|-------|
| **New pages** | 2 | AnalyticsPage.tsx, ReportsPage.tsx |
| **New components** | 1 | LoadingScreen.tsx |
| **Major rewrite** | 5 | DashboardPage.tsx, StrategyPage.tsx, SystemPage.tsx, TradesPage.tsx, StatusPage.tsx |
| **Moderate edit** | 4 | App.tsx, Sidebar.tsx, CredentialsPage.tsx, LogsPage.tsx |
| **Minor edit** | 3 | RuntimeContext.tsx, client.ts (new endpoints), ConnectionsPage.tsx |
| **Delete** | 1 | SettingsPage.tsx (merged into System > Frontend) |
| **Total** | 16 | |

---

## Appendix: Contradictions & Issues Resolved

| Issue | Resolution |
|-------|-----------|
| Ring buffer used for direction prediction but ring buffer being removed | Direction falls back to `post_settlement_bias` (uses 09:10 snapshot, no ring buffer needed) or `basic` mode |
| Dynamic instrument scoring uses ring buffer velocity | Removed. Always use custom ATM ± offset selection. |
| Force fetch flags redundant with daily Phase 1 | Removed. Always re-auth and re-fetch on every Phase 1 / boot. |
| Google Sheets 9 tabs being removed but data still needed | Analytics page serves same data (leaderboard snapshots, overtakes). Reports page serves position/trade history. |
| Terminal display being removed but operators need visibility | Minimal loguru output for service start/stop/fail. Full data access via frontend. |
| SSOT dump to disk being removed | API serves all state. Session state auto-saves for crash recovery. |
| `_raw_feeds` intermediate dict is wasteful | Direct SSOT write from WS data processor. |
| Services exit on shutdown, frontend has no data between sessions | Services run 24/7 with smart sleep. Frontend always has data to display. |
| Snapshot times hardcoded vs API-derived | New offset-based config with dynamic calculation and fallback. |
| `disable_slippage_when_no_orderbook` in instruments but is paper-mode concern | Moved to Trading Mode tab alongside paper/live config. |
