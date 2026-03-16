# Technical Design Document — Rank Momentum v3

**System:** Rank Momentum v3 — Automated Intraday Options Trading
**Broker:** Upstox v2
**Instrument:** Nifty 50 options (NSE Futures & Options segment)
**Deployment:** AWS EC2 Ubuntu + Tauri desktop frontend
**Last updated:** 2026-03-16

---

## Table of Contents

1. [Overview](#1-overview)
2. [State Architecture (SSOT)](#2-state-architecture-ssot)
3. [Thread Model](#3-thread-model)
4. [13-Step Startup Sequence](#4-13-step-startup-sequence)
5. [Daily Scheduler](#5-daily-scheduler)
6. [Module Reference](#6-module-reference)
7. [Key Data Flows](#7-key-data-flows)
8. [REST API Reference](#8-rest-api-reference)
9. [Configuration Reference](#9-configuration-reference)
10. [Premarket Checks](#10-premarket-checks)
11. [Logging and Persistence](#11-logging-and-persistence)
12. [Python Path and IDE Setup](#12-python-path-and-ide-setup)

---

## 1. Overview

Rank Momentum v3 is a fully automated intraday options trading system for the Indian equity derivatives market. It monitors all 50 Nifty 50 constituent stocks in real time via the Upstox WebSocket feed, detects when a stock displaces another from the #1 gainer or #1 loser position on the live leaderboard, and uses that overtake event as a momentum signal to enter ATM call or put options. Positions are managed autonomously with configurable stop-loss, target, trailing stop, time exit, and end-of-day square-off conditions.

**Stack:**
- Python 3.10+ backend on AWS EC2 Ubuntu
- Tauri desktop application (React + TypeScript) as the control and monitoring interface
- FastAPI REST server on port 8080 connecting the two layers
- Upstox v2 REST API and WebSocket for market data and order execution

**High-level architecture:**

```
┌─────────────────────────────────────────────────────────────┐
│  Tauri Desktop App  (React + TypeScript)                    │
│  Dashboard · Trades · Analytics · Reports · Strategy ·      │
│  System · Credentials · Logs · Connections · Status         │
└──────────────────────┬──────────────────────────────────────┘
                       │  HTTP REST  :8080
┌──────────────────────▼──────────────────────────────────────┐
│  FastAPI Server  (api_server.py)                            │
│  /status · /positions · /control/* · /config/* · /logs      │
│  /scheduler/status · /analytics · /artifacts · /reports     │
└──────────┬────────────────────┬─────────────────────────────┘
           │                    │
┌──────────▼──────────┐  ┌──────▼────────────────────────────┐
│  Orchestrator       │  │  Daily Scheduler                  │
│  13-step startup    │  │  Phase 1 @ 08:00 · Phase 2 @ 08:45│
│  (orchestrator.py)  │  │  (daily_scheduler.py)             │
└──────┬──────┬───────┘  └───────────────────────────────────┘
       │      │
  ┌────▼──┐ ┌─▼──────────────────┐ ┌─────────────────────────┐
  │  WS   │ │  Strategy Service  │ │  Snapshot Service       │
  │Service│ │  Leaderboard 50ms  │ │  09:09 · 09:15 · EOD    │
  │       │ │  SignalGen  50ms   │ │                         │
  │Upstox │ │  PositionEval 25ms │ │  Background Service     │
  │ticks  │ └────────────────────┘ │  Capital sync · broker  │
  └───────┘                        │  position poll          │
                                   └─────────────────────────┘
```

**Entry points:**

| Entry Point | Use Case |
|---|---|
| `Backend/trading_automation_service.py` | Production — crash-recovery loop + daily scheduler |
| `Backend/services/orchestrator.py` | Development / single-shot — no crash recovery |

---

## 2. State Architecture (SSOT)

### 2.1 Design Principle

The entire system uses a single in-memory Python dictionary `state` as the Single Source of Truth (SSOT). There is no shared mutable global other than this dict. All services, threads, and API endpoints read from and write to `state` exclusively. The dict is created once at startup by `initialize_state()` and passed by reference to every service.

### 2.2 Top-Level Schema

```python
state = {
    "config":          { ... },   # All loaded configuration (system + strategy + credentials)
    "system":          { ... },   # Runtime flags, heartbeats, market_day, scheduler_phase
    "market_data":     { ... },   # Stock/option LTPs, leaderboard, Nifty index, raw feeds
    "strategy":        { ... },   # evaluation_queue, market_metrics, overtake churn state
    "signals":         { ... },   # signal_queue (Queue), summary_rows, stats
    "capital":         { ... },   # Live broker equity margins + paper trading wallet
    "positions":       { ... },   # Unified position list, PnL aggregates, stats, API rate state
    "snapshot_flags":  { ... },   # One-shot trigger guards for timed snapshots
    "snapshot_queues": { ... },   # Deferred snapshot work items
    "locks":           { ... },   # 7 threading.RLock instances (one per protected section)
}
```

### 2.3 Section Details

#### state["config"]

Populated by `config_loader.py` at startup from three JSON files. Contains a flat merged view:

- `state["config"]["strategy"]` — full strategy_configs.json content
- `state["config"]["api_server"]`, `state["config"]["market"]`, etc. — all system_configs.json sections flattened
- `state["config"]["headers"]` — Upstox authorization headers after auth
- `state["config"]["mode"]` — `"PAPER"` or `"LIVE"` (derived from strategy trading_mode)
- `state["config"]["nifty_50_symbols"]` — list of current Nifty 50 symbols
- `state["config"]["instrument_maps"]` — option chain maps built from NSE master contract

#### state["system"]

Runtime control and monitoring flags:

```python
{
    "app_id":             "VijayTrading_{epoch}",
    "session_date":       "YYYY-MM-DD",          # IST date at startup
    "session_started_at": 0.0,                   # epoch; set by start_session()
    "is_running":         False,                 # False triggers graceful shutdown
    "trading_active":     True,                  # False = infra up, no new entries
    "manual_pause":       False,                 # set by /control/stop
    "market_status":      "CLOSED",              # "PRE_MARKET"|"OPEN"|"CLOSED"|"HOLIDAY"
    "scheduler_phase":    "N/A",                 # see Daily Scheduler section
    "preflight_result":   None,                  # premarket check results dict
    "explicit_shutdown_requested": False,        # set by /control/shutdown
    "kill_switch_active": False,                 # set by /control/kill_switch

    "heartbeats": {                              # epoch timestamps; stale = service dead
        "websocket_io":        0.0,
        "websocket_processor": 0.0,
        "signal_generation":   0.0,
        "snapshot_service":    0.0,
        "broker_sync":         0.0,
        "background":          0.0,
        "schedule":            0.0
    },

    "metrics": {
        "total_signals_generated": 0,
        "total_trades_executed":   0,
        "total_api_calls":         0,
        "total_api_errors":        0,
        "avg_api_latency_ms":      0.0
    },

    "risk_state": {
        "daily_pnl":          0.0,
        "daily_trades_count": 0,
        "consecutive_wins":   0,
        "consecutive_losses": 0,
        "is_halted":          False,
        "halt_reason":        None
    },

    "market_day": {                              # fetched once at startup
        "is_trading_day": True,
        "reason":         "UNKNOWN",
        "open_time":      "09:15:00",
        "close_time":     "15:30:00",
        "holiday_name":   None,
        "api_used":       False,
        "fetched_at":     0.0
    }
}
```

**Key flag semantics:**

| Flag | Meaning | Who Sets It |
|---|---|---|
| `is_running=False` | Full graceful shutdown — all threads wind down | SIGINT/SIGTERM, `/control/shutdown` |
| `trading_active=False` + `manual_pause=True` | Pause new entries; infrastructure stays up | `/control/stop` |
| `trading_active=True` | New signals accepted (subject to market hours) | `/control/start`, `schedule_service` |
| `kill_switch_active=True` | Prevents any new entries after kill switch fires | `/control/kill_switch` |

#### state["market_data"]

```python
{
    "_raw_feeds": {},    # instrument_key -> raw protobuf feed dict (debug only)
    "stocks":     {},    # symbol -> {ltp, prev_close, open, high, low, volume, change_pct, ...}
    "options":    {},    # instrument_key -> {ltp, oi, volume, bid/ask levels, ...}

    "nifty_index": {
        "ltp": 0.0, "prev_close": 0.0, "open": 0.0,
        "high": 0.0, "low": 0.0, "change_pct": 0.0
    },

    "leaderboard": {
        "top_gainers":  [],     # sorted list of {symbol, change_pct, ltp, rank, ...}
        "top_losers":   [],     # sorted list of {symbol, change_pct, ltp, rank, ...}
        "most_active":  [],     # sorted by volume
        "last_updated": 0.0,    # epoch of last leaderboard cycle
        "history":      []      # recent overtake events for analytics
    },

    "pre_settlement_option_premiums": {},  # {symbol: {"CE": {strike: ltp}, "PE": {strike: ltp}}}
    "pre_settlement_leaderboard":     {}   # {"top_gainer_pct": float, "top_loser_pct": float}
}
```

The `pre_settlement_*` fields are populated at 09:10 IST by `pre_market_settlement.py` and are used by direction prediction mode `post_settlement_bias` and by the `auto_premarket` change_pct threshold feature.

#### state["strategy"]

```python
{
    "evaluation_queue": [],    # list of {queue_id, overtake, status, reject_reason}

    "market_metrics": {
        "symbol_metrics": {}   # per-symbol stats: overtake_count, last_overtake_ts, etc.
    },

    "state": {
        "market_open_bootstrap_done": False,
        "overtake_churn_tracker": {
            "last_by_category": {},    # "GAINER"|"LOSER" -> last overtaking symbol
            "last_pair_ts":     {},    # "SYMBOL_A:SYMBOL_B" -> last overtake epoch
            "last_symbol_ts":   {}     # symbol -> last time it triggered an overtake
        }
    }
}
```

#### state["signals"]

```python
{
    "signal_queue": queue.Queue(),  # runtime-only; put() by signal_generator, get() by position workers
    "summary_rows": [],             # list of dicts written to signals.csv at EOD
    "stats": {
        "total_generated": 0,
        "total_rejected":  0
    }
}
```

#### state["capital"]

```python
{
    "equity": {                       # live broker margins (live mode only)
        "available_margin": 0.0,
        "used_margin":      0.0,
        "payin_amount":     0.0,
        "span_margin":      0.0,
        "adhoc_margin":     0.0,
        "notional_cash":    0.0,
        "exposure_margin":  0.0
    },
    "commodity": {
        "available_margin": 0.0,
        "used_margin":      0.0
    },
    "paper": {                        # virtual wallet (paper mode)
        "starting_capital": 500000.0,
        "current_capital":  500000.0,
        "total_pnl":        0.0,      # gross PnL before charges
        "total_charges":    0.0,      # cumulative simulated charges
        "total_pnl_net":    0.0,      # net PnL after charges
        "trades_count":     0,
        "wins":             0,
        "losses":           0
    },
    "last_updated": 0.0
}
```

#### state["positions"]

```python
{
    "positions": [],         # unified list of all position dicts (ACTIVE + CLOSED + FAILED)
    "pnl": {
        "realized":   0.0,
        "unrealized": 0.0,
        "total":      0.0
    },
    "stats": {               # session-level trade statistics
        "total_entries_attempted":  0,
        "total_entries_confirmed":  0,
        "total_entries_rejected":   0,
        "total_exits_attempted":    0,
        "total_exits_confirmed":    0,
        "total_exits_failed":       0,
        "avg_holding_time_seconds": 0.0,
        "win_rate":                 0.0,
        "avg_win_pct":              0.0,
        "avg_loss_pct":             0.0,
        "largest_win":              0.0,
        "largest_loss":             0.0,
        "consecutive_wins":         0,
        "consecutive_losses":       0
    },
    "api_state": {           # rate-limit tracking for Upstox order API
        "last_request_second":           0,
        "order_requests_this_second":    0,
        "position_requests_this_second": 0,
        "last_position_sync":            0.0,
        "last_order_place":              0.0
    }
}
```

### 2.4 Position Schema

Each entry in `state["positions"]["positions"]` is a dict created by `create_position_template()`. The schema has six categorical sub-dicts:

| Category | Contents |
|---|---|
| `position_details` | Identity (id, signal_id), mode, status, category (GAINER/LOSER), direction, outcome, worker_id, timestamps |
| `instrument_details` | Underlying symbol, option_type (CE/PE), strike, broker token, trading_symbol, lot_size, lots, quantity |
| `entry_details` | Signal price/time, spot price at entry, order ID, order type, limit price, fill price/qty/time, status, broker_confirmed |
| `exit_details` | Exit trigger type, trigger time/price, order ID, fill price/qty/time, status, manual_source, retry_count |
| `position_stats` | SL/target/trailing levels, current LTP/spot, peak/low, PnL (theoretical + realistic + final), charges, holding OHLC, broker PnL |
| `advanced_details` | Overtake event dict, option snapshot at entry, direction evidence, filter_results, latency milestones (ms), raw API responses, strategy config snapshot |

**Exit trigger values:** `STOP_LOSS`, `TARGET`, `TRAILING_TARGET`, `TRAILING_SL`, `TIME_EXIT`, `EOD_SQUAREOFF`, `MANUAL`, `KILL_SWITCH`, `DYNAMIC`

**Position status values:** `ACTIVE`, `CLOSED`, `FAILED`

### 2.5 Lock Architecture

Every mutable top-level section has a dedicated `threading.RLock`. All reads and writes to a section must be performed under its lock:

```python
# Read pattern
with state["locks"]["market_data"]:
    ltp = state["market_data"]["stocks"].get("RELIANCE", {}).get("ltp", 0.0)

# Write pattern
with state["locks"]["positions"]:
    state["positions"]["positions"].append(new_position)
```

**Lock inventory:**

| Lock Key | Protects |
|---|---|
| `config` | `state["config"]` |
| `system` | `state["system"]` |
| `market_data` | `state["market_data"]` |
| `strategy` | `state["strategy"]` |
| `signals` | `state["signals"]` |
| `positions` | `state["positions"]` |
| `capital` | `state["capital"]` |

`snapshot_flags` and `snapshot_queues` are written atomically from a single scheduler thread and do not require their own lock beyond the `system` lock where needed.

---

## 3. Thread Model

### 3.1 Thread Inventory

| Thread Name | Cycle / Mode | Role |
|---|---|---|
| `APIServer` | event-driven (uvicorn) | FastAPI HTTP on :8080; started early before auth |
| `WS_IO` | event-driven | Upstox WebSocket tick reception |
| `WS_DataProcessor` | event-driven | Parse protobuf ticks → `state["market_data"]` |
| `Leaderboard` | 50 ms | Rank all 50 stocks by change %, detect overtakes |
| `SignalGenerator` | 50 ms | Process evaluation_queue, run entry filters, emit signals |
| `PositionEval-N` | 25 ms | Per-position monitor loop; one thread per open position |
| `SnapshotService` | scheduled | Timed CSV snapshots at 09:09, 09:15, 15:30; live leaderboard every 1 s |
| `BackgroundService` | 1–10 s | Capital sync, broker position poll (live), write system_status.json |
| `ScheduleService` | 1 s | Gate `trading_active` by market hours; update `market_status` |
| `DailyScheduler` | scheduled | 2-phase lifecycle management |

### 3.2 Thread Lifecycle

All threads are daemon threads (die with the main process). The main thread runs the keep-alive loop `while state["system"]["is_running"]: time.sleep(1)`. When `is_running` becomes `False`, `graceful_shutdown()` is called to drain threads and write final artifacts.

### 3.3 Heartbeat Monitoring

Each long-running service writes its current epoch timestamp to `state["system"]["heartbeats"][thread_name]` on every cycle. The `BackgroundService` checks these timestamps and logs warnings when a thread has not heartbeated within its expected interval.

---

## 4. 13-Step Startup Sequence

The orchestrator (`Backend/services/orchestrator.py`) runs these steps sequentially. A failure in any critical step aborts startup.

| Step | Function / Module | Description | Critical |
|---|---|---|---|
| 1 | `initialize_state()` | Build the SSOT dict with all sections, locks, and runtime queues | Yes |
| 2 | `_initialize_system()` | Load configs → create data dirs → configure loguru log files → bind SIGINT/SIGTERM | Yes |
| 3 | `start_api_server()` | Launch FastAPI + uvicorn in daemon thread — frontend can connect immediately | No |
| 4 | `authenticate_upstox()` | Load cached token or Playwright headless TOTP 2FA → set `state["config"]["headers"]` | Yes |
| 5 | `fetch_market_day_info()` | Fetch holiday/timing info from Upstox calendar API; populate `state["system"]["market_day"]` | No (fallback) |
| 6 | `fetch_nifty_50()` | Load Nifty 50 symbol list from cached CSV or fresh Upstox fetch | Yes |
| 7 | `fetch_master_contract()` | Download or use cached NSE master contract JSON.GZ | Yes |
| 8 | `build_instrument_maps()` | Map stocks + option strikes into `state["config"]["instrument_maps"]`; seed `state["market_data"]` | Yes |
| 9 | `restore_session()` | If `resume_on_restart=true`, reload active positions from last session's CSV; start PositionEval workers | No |
| 9b | `cleanup_old_data()` | Delete data folders older than `retention_days` from `Backend/data/` | No |
| 10 | `start_session()` | Set `is_running=True`, record `session_started_at` epoch | Yes |
| 11 | `start_schedule_service()` | Start ScheduleService thread (market hours gating) | Yes |
| 12 | `start_websocket_service()` | Launch WS_IO + WS_DataProcessor threads; connect to Upstox WebSocket | Yes |
| 12b | `time.sleep(3)` | Wait 3 s for initial tick data to flow into `market_data` | — |
| 12c | `run_preflight_checks()` | Startup readiness checks (data health, WS health) | No |
| 12d | `run_system_checkup()` | Health checks + optional `close_positions_on_startup` cleanup | No |
| 13 | `start_strategy_service()` | Launch Leaderboard + SignalGenerator + PositionEval worker threads | Yes |
| 13b | `start_snapshot_service()` | Launch timed snapshot thread | No |
| 13c | `start_background_service()` | Launch capital sync + broker poll + status writer | No |
| — | Keep-alive loop | `while is_running: sleep(1)` → then `graceful_shutdown()` | — |

### 4.1 Phase 2 Entry (Daily Scheduler path)

When the daily scheduler triggers Phase 2, it calls `start_trading_session(state)` instead of `main()`. This function skips steps 4–8 (already done in Phase 1) and picks up from step 9 (`restore_session`) onwards:

```python
def start_trading_session(state: dict) -> None:
    restore_session(state)
    cleanup_old_data(state)
    start_session(state)
    start_schedule_service(state)
    start_websocket_service(state)
    time.sleep(3)
    run_preflight_checks(state)
    run_system_checkup(state)
    start_strategy_service(state)
    start_snapshot_service(state)
    start_background_service(state)
    while state["system"]["is_running"]:
        time.sleep(1)
    graceful_shutdown(state)
```

---

## 5. Daily Scheduler

### 5.1 Purpose

The daily scheduler manages the complete daily lifecycle internally. No external cron job or systemd timer is required. The backend process runs 24/7 under systemd with `Restart=always`, and the scheduler handles all timing.

### 5.2 Two-Phase System

| Phase | Default Time | Actions |
|---|---|---|
| Phase 1 | 08:00 IST | Upstox auth, fetch Nifty 50, build instrument maps, run 6 preflight connectivity checks |
| Phase 2 | 08:45 IST (market open − 30 min) | Start full trading session; skip all Phase 1 fetches |

### 5.3 Phase State Machine

```
IDLE → PHASE_1 → PHASE_1_DONE → PHASE_2 → STOPPED
                      │
                      └──→ PHASE_1_FAIL   (no trading today; reason in preflight_result)
```

Stored in `state["system"]["scheduler_phase"]`.

### 5.4 Configuration

All scheduler settings live in `system_configs.json` under the `daily_scheduler` section:

| Setting | Description |
|---|---|
| `enabled` | Enable/disable the scheduler entirely |
| `premarket_check_time` | Phase 1 trigger time (default `"08:00:00"` IST) |
| `phase2_offset_minutes` | Minutes before market open to trigger Phase 2 (default `30`) |
| `auto_continue_daily` | If true, resets automatically for the next trading day after `STOPPED` |
| `use_manual_timings` | Override both phase times for testing |
| `manual_phase1_time` | Override for Phase 1 (used when `use_manual_timings=true`) |
| `manual_phase2_time` | Override for Phase 2 (used when `use_manual_timings=true`) |

### 5.5 First-Run Behavior

When `trading_automation_service.py` starts for the first time on a given day, the `_first_run=True` flag causes immediate Phase 1 execution if the current time is past the normal Phase 1 time. This handles late restarts during trading hours without waiting until 08:00 the next day.

### 5.6 Scheduler API Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/scheduler/status` | Current phase, preflight result summary, auto_continue flag, manual timing settings |
| `POST` | `/control/start_day` | Manually trigger Phase 1 (blocked if Phase 2 already running) |
| `POST` | `/control/auto_continue` | Toggle `auto_continue_daily`; body: `{"enabled": true}` |

---

## 6. Module Reference

### 6.1 services/

| File | Description |
|---|---|
| `orchestrator.py` | 13-step startup sequence; also exposes `start_trading_session()` for Phase 2 |
| `api_server.py` | FastAPI on :8080; all REST endpoints; started early so frontend can connect during init |
| `daily_scheduler.py` | 2-phase daily lifecycle; Phase 1 at 08:00, Phase 2 at 08:45 IST |
| `schedule_service.py` | 1 s loop; updates `trading_active` and `market_status` based on IST market hours |
| `websocket_service.py` | Launches WS_IO + WS_DataProcessor threads; handles reconnection on drop |
| `strategy_service.py` | Launches Leaderboard thread, SignalGenerator thread, PositionEval worker pool |
| `snapshot_service.py` | Timed CSV snapshots at configured times; live leaderboard CSV every 1 s |
| `background_service.py` | Capital sync from broker, broker position poll (live mode), writes `system_status.json` |
| `google_sheets_service.py` | Legacy; not active in v3 |

### 6.2 modules/strategy/

| File | Description |
|---|---|
| `signal_generator.py` | Consumes `evaluation_queue`; runs entry filters; emits valid signals to `signal_queue` |
| `entry_filters.py` | Sequential gate: bootstrap guard → change% threshold → cooldown → premium range → direction gate |
| `direction_prediction.py` | Two modes: `basic` (gainer→CE, loser→PE) and `post_settlement_bias` (uses pre-market option premium deltas) |
| `instrument_selection.py` | ATM strike selection from instrument maps; respects strike offset config; computes entry/exit slippage buffers |
| `position_evaluation.py` | Full position lifecycle: entry order → fill confirm → 25 ms monitor loop → exit trigger → exit order → cleanup |
| `exit_condition.py` | Pure function: evaluates all exit conditions against current position state; returns trigger or None |
| `order_management.py` | Paper simulation (immediate synthetic fill) or live Upstox order placement + confirmation polling |

#### Entry Filter Pipeline (`entry_filters.py`)

Filters run sequentially. Any failure short-circuits the pipeline and records a `reject_reason`:

1. **Bootstrap guard** — discards overtakes during the first N seconds of market open (configurable)
2. **Change % threshold** — minimum momentum strength; can use `auto_premarket` mode where threshold is derived from pre-settlement leaderboard data
3. **Cooldown** — minimum seconds between consecutive signals for the same symbol or same overtake pair (anti-churn)
4. **Premium range** — option premium must be within a configured min/max band (rejects illiquid or overpriced options)
5. **Direction gate** — direction prediction must resolve to CE or PE (not NEUTRAL, if `allow_neutral=false`)

#### Position Monitor Loop (`position_evaluation.py`)

```
signal_queue.get()  →  symbol already active? skip
  → select_instrument()   (ATM strike, token lookup)
  → place_entry_order()   (paper: synthetic fill; live: LIMIT order + confirmation poll)
  → monitor loop (25 ms):
       with locks["market_data"]:
           current_ltp = options[instrument_key]["ltp"]
       with locks["positions"]:
           update current_ltp, pnl, peak, OHLC, trailing levels
       exit_result = evaluate_exit_criteria(position, config)
       if exit_result:
           break
  → place_exit_order()
  → cleanup (write JSON snapshot, update paper wallet, log to signals.csv)
```

#### Exit Condition Priority (`exit_condition.py`)

Evaluated in this order on every 25 ms tick:

1. Kill switch active
2. Manual trigger set
3. EOD square-off time reached
4. Time exit (max holding duration exceeded)
5. Stop loss hit
6. Trailing stop loss hit (if armed)
7. Target hit
8. Trailing target hit (if armed)
9. Dynamic exit (custom logic)

### 6.3 modules/data_management/

| File | Description |
|---|---|
| `leaderboard.py` | 50 ms rank cycle: reads all stock LTPs, computes change_pct, filters circuits/suspended, sorts, detects rank-1 overtakes, pushes to `evaluation_queue` |
| `instruments_manager.py` | Downloads/caches NSE master contract JSON.GZ; builds `instrument_maps` dict keyed by symbol+expiry+strike+type |
| `nifty_50_fetcher.py` | Fetches current Nifty 50 constituent list from Upstox API; caches to CSV |
| `websocket_data.py` | Parses Upstox protobuf tick packets; writes decoded data under `state["locks"]["market_data"]` to `stocks`, `options`, or `nifty_index` |

#### Leaderboard Cycle Detail

```python
# Every 50 ms:
with state["locks"]["market_data"]:
    stocks = state["market_data"]["stocks"]

ranked = []
for symbol, data in stocks.items():
    if data["volume"] == 0: continue
    if abs(data["change_pct"]) >= circuit_limit: continue   # e.g. ±20%
    ranked.append((symbol, data["change_pct"], data["ltp"]))

gainers = sorted(ranked, key=lambda x: x[1], reverse=True)
losers  = sorted(ranked, key=lambda x: x[1])

# Overtake detection
if gainers[0][0] != prev_rank1_gainer:
    push evaluation_queue entry (category=GAINER, new_symbol, old_symbol, change_pct)
if losers[0][0]  != prev_rank1_loser:
    push evaluation_queue entry (category=LOSER,  new_symbol, old_symbol, change_pct)
```

### 6.4 modules/utils/

| File | Description |
|---|---|
| `initialize_state.py` | SSOT factory: `initialize_state()`, `create_position_template()`, `start_session()` |
| `config_loader.py` | JSON config loader; merges system + strategy + credentials into `state["config"]`; `normalize_strategy_config()` |
| `premarket_checks.py` | Runs 6 Phase 1 preflight checks; returns structured result stored in `state["system"]["preflight_result"]` |
| `upstox_auth.py` | Playwright headless Chromium TOTP 2FA → OAuth token exchange; caches token with expiry |
| `session_restore.py` | Reads last session's position JSON files; resumes monitoring active positions on restart |
| `system_checkup.py` | Data health checks (ticks flowing), WS health, optional `close_positions_on_startup` |
| `setup_schema.py` | Creates `data/{date}/logs/`, `snapshots/`, `orders/`, `positions/` directories |
| `logging_setup.py` | Switches loguru to module-aware file + console format; opens rotating log files |
| `shutdown.py` | `register_signal_handlers()` (SIGINT/SIGTERM → `is_running=False`); `graceful_shutdown()` |
| `market_calendar.py` | Fetches market day info (holiday, timing) from Upstox API |
| `data_cleanup.py` | Deletes `data/` subdirs older than `retention_days` |
| `artifacts.py` | Generates session artifacts (CSV, XLSX) for download |
| `utilities.py` | Misc helpers: `is_market_active()`, IST time formatting, etc. |

### 6.5 modules/snapshots/

| File | Description |
|---|---|
| `pre_market_settlement.py` | 09:09 IST snapshot: captures all stock LTPs + leaderboard; populates `pre_settlement_option_premiums` and `pre_settlement_leaderboard` for direction bias mode |
| `market_open_leaderboard.py` | 09:15 IST snapshot: captures market-open leaderboard state to CSV |
| `eod_leaderboard.py` | 15:30 IST EOD snapshot: final leaderboard + session summary to CSV |

### 6.6 brokers/upstox/

Thin wrapper modules over the Upstox v2 REST API:

| Module | Endpoints Wrapped |
|---|---|
| `capital.py` | `GET /v2/user/get-funds-and-margin` |
| `orders.py` | `POST /v2/order/place`, `GET /v2/order/details` |
| `positions.py` | `GET /v2/portfolio/short-term-positions` |
| `websocket.py` | `upstox_client.MarketDataStreamerV3` wrapper |

All modules accept the `headers` dict from `state["config"]["headers"]` and respect the rate-limit tracking in `state["positions"]["api_state"]`.

---

## 7. Key Data Flows

### 7.1 Tick → Market Data

```
Upstox WebSocket
  → raw protobuf bytes
  → WS_IO thread: enqueues raw bytes to internal tick queue

WS_DataProcessor thread (event-driven):
  → decode protobuf: instrument_key, feed_type, ltp, volume, oi, bid/ask levels
  → classify: stock | option | NSE_INDEX
  → with state["locks"]["market_data"]:
       if stock:
           state["market_data"]["stocks"][symbol].update({
               "ltp": ..., "volume": ..., "change_pct": ..., ...
           })
       elif option:
           state["market_data"]["options"][instrument_key].update({
               "ltp": ..., "oi": ..., "bid_price": ..., "ask_price": ..., ...
           })
       elif index:
           state["market_data"]["nifty_index"].update({...})
```

### 7.2 Leaderboard → Signal

```
Leaderboard thread (every 50 ms):
  1. Read all stocks under market_data lock
  2. Compute change_pct = (ltp - prev_close) / prev_close * 100
  3. Filter: circuit ±20%, volume==0, suspended symbols
  4. Sort descending → top_gainers; sort ascending → top_losers
  5. Write updated leaderboard to state["market_data"]["leaderboard"] under lock
  6. Compare rank-1 gainer/loser against previous cycle:
     If changed → create overtake event dict → append to state["strategy"]["evaluation_queue"]

SignalGenerator thread (every 50 ms):
  1. with state["locks"]["strategy"]:
       drain state["strategy"]["evaluation_queue"]
  2. For each overtake event:
     a. Run entry_filters pipeline (5 sequential gates)
     b. If all pass:
        - Call direction_prediction() → "CE" or "PE"
        - Build signal dict {signal_id, symbol, option_type, overtake_event, ...}
        - state["signals"]["signal_queue"].put(signal)
        - Increment state["signals"]["stats"]["total_generated"]
     c. If any fail:
        - Record reject_reason on evaluation_queue entry
        - Increment state["signals"]["stats"]["total_rejected"]
```

### 7.3 Signal → Position

```
PositionEval worker thread (blocks on signal_queue.get()):
  1. signal = state["signals"]["signal_queue"].get(timeout=1)
  2. Gate: is symbol already in an ACTIVE position? skip if yes
  3. Gate: kill_switch_active? skip
  4. instrument = select_instrument(symbol, option_type, state)
       → look up ATM strike from instrument_maps
       → verify option LTP is within premium range
  5. position = create_position_template()
       → populate position_details, instrument_details, entry_details
  6. place_entry_order(position, state):
       Paper: synthetic fill at signal_price + slippage buffer
       Live:  POST /v2/order/place (LIMIT) → poll for COMPLETE status → record fill price
  7. Append position to state["positions"]["positions"] under lock
  8. Monitor loop (every 25 ms):
     a. with locks["market_data"]:
           current_ltp = state["market_data"]["options"][instrument_key]["ltp"]
     b. with locks["positions"]:
           update position_stats (ltp, pnl, peak, OHLC, trailing levels)
     c. exit_trigger = evaluate_exit_criteria(position, config)
     d. if exit_trigger:
           position["exit_details"]["trigger"] = exit_trigger
           break
  9. place_exit_order(position, state):
       Paper: synthetic fill at current_ltp - slippage buffer
       Live:  POST /v2/order/place (LIMIT) → poll for COMPLETE → record fill
 10. Cleanup:
       - Set position_details.status = "CLOSED"
       - Set position_details.outcome = "WIN" | "LOSS" | "BREAKEVEN"
       - Compute final_pnl, final_pnl_realistic, charges_simulated
       - Update paper wallet (current_capital, total_pnl, wins, losses)
       - Write position JSON to data/{date}/positions/{position_id}.json
       - Append row to signals.csv summary
```

### 7.4 Config Live-Update Flow

When the frontend writes a config change via `POST /config/file/{name}` or `PATCH /config/live/{name}`:

```
1. Validate + normalize body (normalize_strategy_config for strategy)
2. Update SSOT under state["locks"]["config"]:
   - strategy: state["config"]["strategy"].update(body)
   - system: apply_system_config_to_ssot() (selective merge)
3. Write normalized JSON to disk (Backend/source/{name}_configs.json)
4. Return {ok: true}
```

No restart is required. Running threads read config from `state["config"]` on each cycle, so changes take effect within one cycle interval (50 ms for strategy, 1 s for schedule/background).

---

## 8. REST API Reference

The API server (`api_server.py`) runs on FastAPI + uvicorn at `0.0.0.0:8080`. All endpoints return JSON. CORS is configured to allow all origins by default (restrict in production via `system_configs.json → api_server.cors_origins`).

Authentication: `POST /auth/login` validates against `system_configs.json → gui_auth`. All other endpoints are currently unauthenticated at the HTTP layer (rely on network-level access control via AWS Security Group).

Interactive API docs are available at `http://{host}:8080/docs` (FastAPI Swagger UI).

### 8.1 Auth and Health

| Method | Path | Body | Description |
|---|---|---|---|
| `POST` | `/auth/login` | `{username, password}` | Returns `{ok: true}` or HTTP 401 |
| `GET` | `/health` | — | Liveness: `{status, is_running, instance_id, timestamp}` |

### 8.2 Status

| Method | Path | Description |
|---|---|---|
| `GET` | `/status` | Full system status: is_running, trading_active, manual_pause, market_status, mode, heartbeats, active/closed position counts, PnL summary (theoretical + realistic), capital (broker equity + paper wallet), signal metrics, scheduler_phase, preflight_result summary, auto_continue_daily |

### 8.3 Market Data

| Method | Path | Description |
|---|---|---|
| `GET` | `/market/data` | Live leaderboard (top_gainers, top_losers, most_active), Nifty index, market_day info, market_status |

### 8.4 Positions

| Method | Path | Query | Description |
|---|---|---|---|
| `GET` | `/positions` | `status_filter=all\|active\|closed` | All positions or filtered by status |

### 8.5 Configuration

| Method | Path | Description |
|---|---|---|
| `GET` | `/config/file/{name}` | Read config file as JSON. `name`: `strategy`, `system`, `credentials` |
| `POST` | `/config/file/{name}` | Write full config JSON. Updates SSOT then writes to disk. |
| `PATCH` | `/config/live/{name}` | Patch single key by dot-path. Body: `{"key_path": "exit_conditions.stop_loss.percentage", "value": -8.0}`. Updates SSOT then disk. |

### 8.6 Control

| Method | Path | Body | Description |
|---|---|---|---|
| `POST` | `/control/start` | — | Clear manual_pause; set trading_active=true if market is currently active |
| `POST` | `/control/stop` | — | Set manual_pause=true, trading_active=false (pause new entries; infra stays up) |
| `POST` | `/control/shutdown` | — | Set is_running=false, triggers graceful shutdown of all threads |
| `POST` | `/control/restart` | — | Signals crash-recovery wrapper to restart after shutdown |
| `POST` | `/control/kill_switch` | — | Emergency: pause + mark all active positions with KILL_SWITCH exit trigger + prevent new entries |
| `POST` | `/control/exit_position/{id}` | — | Set MANUAL exit trigger on one active position by ID |
| `POST` | `/control/exit_positions` | — | Set MANUAL exit trigger on all active positions |
| `POST` | `/control/start_day` | — | Manually trigger Phase 1 premarket checks |
| `POST` | `/control/auto_continue` | `{"enabled": bool}` | Toggle auto_continue_daily in config SSOT |

### 8.7 Scheduler

| Method | Path | Description |
|---|---|---|
| `GET` | `/scheduler/status` | Phase, auto_continue_daily, use_manual_timings, premarket_check_time, preflight_result summary |

### 8.8 Analytics

| Method | Path | Description |
|---|---|---|
| `GET` | `/analytics/overtakes` | Returns evaluation_queue entries with overtake details, status, and reject_reason |

### 8.9 Snapshots

| Method | Path | Description |
|---|---|---|
| `GET` | `/snapshots/{name}` | Read snapshot CSV as JSON array. Names: `pre_market`, `post_settlement`, `market_open`, `eod`, `live_leaderboard` |

### 8.10 Reports

| Method | Path | Description |
|---|---|---|
| `GET` | `/reports/dates` | List available report date subdirs in `Backend/data/` |
| `GET` | `/reports/{date}/positions` | Closed position JSON files for a date |
| `GET` | `/reports/{date}/trades` | signals.csv + trades.csv rows for a date |
| `GET` | `/reports/{date}/signals` | signals.csv rows for a date |
| `GET` | `/reports/{date}/download` | ZIP of all CSV, JSON, and log files for a date |

### 8.11 Artifacts

| Method | Path | Description |
|---|---|---|
| `GET` | `/artifacts/list` | List generated artifacts (CSV, XLSX) sorted by modification time |
| `POST` | `/artifacts/generate` | Trigger artifact generation for current session |
| `GET` | `/artifacts/download?filename={name}` | Download a named artifact file |

### 8.12 Logs

| Method | Path | Query | Description |
|---|---|---|---|
| `GET` | `/logs/files` | — | List today's log files (name, path, size, mtime) |
| `GET` | `/logs/content` | `filepath`, `level=ALL`, `search`, `tags` | Return filtered log lines from a log file |

### 8.13 Testing / Diagnostics

| Method | Path | Description |
|---|---|---|
| `POST` | `/test/credentials` | Test Upstox API key against profile endpoint. Body: `{api_key}`. Does not save credentials. |
| `GET` | `/test/connectivity` | Test backend state readiness and Upstox API reachability |

---

## 9. Configuration Reference

### 9.1 system_configs.json

Located at `Backend/source/system_configs.json`. Contains 10 top-level sections:

| Section | Key Settings |
|---|---|
| `broker` | API rate limits (orders/second, positions/second), request timeout seconds |
| `auth` | Token reset time (`"03:30"` IST daily), Playwright launch args (headless, no-sandbox) |
| `market` | `open_time` / `close_time` defaults, `ignore_market_hours` flag, Upstox calendar API config, instrument fetch settings (expiry selection, strike range), WebSocket subscription config |
| `data` | `log_level` (`DEBUG`/`INFO`/`WARNING`), log rotation size (10 MB), retention days (7), `clear_on_startup` rules |
| `snapshots` | 4 timed triggers: pre_market (08:55), settlement (09:09), market_open (09:15), eod (15:30); live leaderboard interval (1 s) |
| `services` | `resume_on_restart` (bool), `close_positions_on_startup` (bool), `broker_sync_interval_seconds` |
| `api_server` | `host` (`0.0.0.0`), `port` (8080), `enabled` (bool), `cors_origins`, `instance_id`, state broadcast interval |
| `gui_auth` | `username`, `password` — frontend login credentials (default: `admin` / `trading123`) |
| `daily_scheduler` | `enabled`, `premarket_check_time`, `phase2_offset_minutes`, `auto_continue_daily`, `use_manual_timings`, `manual_phase1_time`, `manual_phase2_time` |
| `quick_links` | `upstox_url`, `user_guide_path`, `cloud_server_url` |

### 9.2 strategy_configs.json

Located at `Backend/source/strategy_configs.json`. Contains 7 top-level sections:

| Section | Key Settings |
|---|---|
| `trading_mode` | `mode`: `"paper"` (default) or `"live"`. Paper mode uses synthetic fills with simulated charges. Change to `"live"` only when ready for real order execution. |
| `leaderboard` | `circuit_limit_pct` (default 20), `filter_suspended_stocks` (bool) |
| `entry_filters` | `bootstrap_seconds` (discard overtakes at open), `change_pct_threshold` (min % change), `auto_premarket` (derive threshold from pre-settlement data), `cooldown_seconds` (per-symbol), `pair_cooldown_seconds` (per overtake pair), `premium_min` / `premium_max` (option LTP range) |
| `direction_prediction` | `mode` (`basic` or `post_settlement_bias`), `conflict_gate` (bool; reject if predicted bias conflicts with overtake direction), `allow_neutral` (bool), `smoothing_window` |
| `instrument_selection` | `strike_offset` (0 = ATM), `strike_reference` (`ATM`/`ITM`/`OTM`), `entry_slippage_pct`, `exit_slippage_pct` |
| `exit_conditions` | `stop_loss.percentage`, `target.percentage`, `trailing_target.enabled` / `arm_at_pct` / `trail_pct`, `trailing_sl.enabled` / `arm_at_pct` / `trail_pct`, `time_exit.enabled` / `max_holding_minutes`, `eod_squareoff.time` |
| `positions` | `max_concurrent_positions`, `position_size_lots`, `monitor_interval_ms` (default 25), `max_positions_per_symbol`, `broker_sync_enabled` |

### 9.3 credentials.json

Located at `Backend/source/credentials.json`. **Never committed to version control** (gitignored).

```json
{
    "upstox": {
        "api_key":     "...",
        "api_secret":  "...",
        "totp_seed":   "..."
    },
    "google_sheets": {
        "service_account": { ... }
    }
}
```

---

## 10. Premarket Checks

Phase 1 runs 6 preflight checks via `premarket_checks.py`. Results are stored in `state["system"]["preflight_result"]` and surfaced via `/scheduler/status` and `/status`.

| # | Check | Critical | Failure Behavior |
|---|---|---|---|
| 1 | **Authentication** | Yes | Playwright TOTP + OAuth token exchange. If fails: `PHASE_1_FAIL`, no trading today. |
| 2 | **Market day info** | No | Fetch holiday/timing from Upstox API with 5 s timeout. If fails: warn, use defaults (`is_trading_day=True`, 09:15–15:30). |
| 3 | **Nifty 50 list** | Yes | Fetch current constituent list from Upstox API. If fails: `PHASE_1_FAIL`. |
| 4 | **Instrument maps** | Yes | Download NSE master.json.gz, build option chain maps. If fails: `PHASE_1_FAIL`. |
| 5 | **Upstox REST API** | No | `GET /v2/user/get-funds-and-margin` with 5 s timeout. If fails: warn only (trading continues). |
| 6 | **Trial WebSocket** | No | Connect `MarketDataStreamerV3`, subscribe to `NSE_INDEX|Nifty 50`, wait up to 10 s for a tick. If fails: warn only. |

The structured result stored in SSOT:

```python
{
    "passed": True | False,
    "results": [
        ("authentication",  True,  "Token obtained"),
        ("market_day",      True,  "Trading day confirmed"),
        ("nifty_50",        True,  "50 symbols loaded"),
        ("instruments",     True,  "Maps built: 50 stocks, 12000 options"),
        ("upstox_api",      True,  "Capital: ₹500000 available"),
        ("trial_websocket", True,  "Tick received in 2.3s"),
    ]
}
```

---

## 11. Logging and Persistence

### 11.1 Logging (loguru)

All modules use loguru with a consistent binding pattern:

```python
from loguru import logger
log = logger.bind(module="MODULE_NAME")
```

Log format includes: timestamp (IST), level, module tag, message.

| Setting | Value | Config Key |
|---|---|---|
| Log level | `INFO` (default) | `system_configs.json → data.log_level` |
| Rotation | 10 MB per file | `system_configs.json → data.log_rotation_size` |
| Retention | 7 days | `system_configs.json → data.retention_days` |
| Log files path | `Backend/data/{date}/logs/` | Set by `setup_schema.py` |
| Console format | `HH:mm:ss | LEVEL | message` | Configured in `logging_setup.py` |

The initial bootstrap logger (before `setup_logging()` runs) writes INFO to stderr only, suppressing all DEBUG noise during import and startup.

### 11.2 Data Directory Structure

```
Backend/data/
└── {YYYY-MM-DD}/
    ├── logs/
    │   ├── trading.log
    │   ├── websocket.log
    │   └── strategy.log
    ├── snapshots/
    │   ├── pre_market_09_08.csv
    │   ├── pre_market_settlement.csv
    │   ├── market_open.csv
    │   ├── eod.csv
    │   └── live_leaderboard.csv
    ├── positions/
    │   └── {position_id}.json       # one file per closed position
    ├── signals.csv                  # all signals generated in session
    ├── trades.csv                   # entry + exit fills
    └── analysis/
        └── artifacts/               # generated XLSX, summary CSVs
```

### 11.3 Session Persistence

**Position JSON files:** On position close, the full position dict (all 6 categories) is written to `data/{date}/positions/{position_id}.json`. This is the complete audit trail for every trade.

**system_status.json:** `BackgroundService` writes a compact status snapshot every N seconds to `Backend/source/system_status.json`. This is used by the crash-recovery wrapper (`trading_automation_service.py`) to detect clean vs crash shutdowns and to seed the restart.

**Crash recovery:** On restart, `session_restore.py` reads position JSON files from the current session date. Any position with `status=ACTIVE` is reloaded into `state["positions"]["positions"]` and a new `PositionEval` worker thread is started for it, resuming the 25 ms monitor loop from where it left off.

### 11.4 Snapshot CSVs

| File | Triggered At | Contents |
|---|---|---|
| `pre_market_09_08.csv` | 08:55 IST (configurable) | All stock LTPs and change_pct before market open |
| `pre_market_settlement.csv` | 09:09 IST | Post-settlement leaderboard + option premiums for ATM strikes |
| `market_open.csv` | 09:15 IST | Leaderboard state at market open |
| `eod.csv` | 15:30 IST | Final day leaderboard |
| `live_leaderboard.csv` | Every 1 s | Overwritten continuously; latest leaderboard state |

---

## 12. Python Path and IDE Setup

### 12.1 Runtime Path Injection

Both `trading_automation_service.py` and `orchestrator.py` insert the same two paths at the top of `sys.path` before any module imports:

```python
_BACKEND = Path(__file__).resolve().parent.parent   # -> Backend/
sys.path.insert(0, str(_BACKEND / "modules"))       # enables: utils.*, data_management.*, strategy.*, snapshots.*
sys.path.insert(0, str(_BACKEND))                   # enables: services.*, brokers.*
```

This means all imports use the short form regardless of where the script is launched from:

```python
# Correct (after path injection)
from utils.initialize_state import initialize_state
from data_management.leaderboard import start_leaderboard
from services.websocket_service import start_websocket_service
from brokers.upstox.capital import get_capital
```

### 12.2 IDE Setup (Pyright / VS Code)

`Backend/pyrightconfig.json` configures Pyright to resolve the same paths without running the code:

```json
{
    "extraPaths": ["modules", "."],
    "pythonVersion": "3.10",
    "typeCheckingMode": "basic"
}
```

Open the **`Backend/` folder** as the project root in VS Code (not the repo root) so that `pyrightconfig.json` is picked up automatically and import resolution works in the editor.

### 12.3 Folder-to-Import Mapping

| Import prefix | Resolves to | Path inserted |
|---|---|---|
| `services.*` | `Backend/services/` | `Backend/` |
| `brokers.*` | `Backend/brokers/` | `Backend/` |
| `utils.*` | `Backend/modules/utils/` | `Backend/modules/` |
| `data_management.*` | `Backend/modules/data_management/` | `Backend/modules/` |
| `strategy.*` | `Backend/modules/strategy/` | `Backend/modules/` |
| `snapshots.*` | `Backend/modules/snapshots/` | `Backend/modules/` |

---

*End of Technical Design Document*
