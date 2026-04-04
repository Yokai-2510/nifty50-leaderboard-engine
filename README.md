# Rank Momentum v3

Automated high-frequency options trading for Nifty 50 via Upstox.

---

## What It Is

<<<<<<< HEAD
Rank Momentum v3 is a fully automated intraday options trading system for the Indian equity derivatives market. It monitors all 50 Nifty 50 stocks in real time via the Upstox WebSocket feed, detects when a stock displaces another from the #1 gainer or #1 loser position on the live leaderboard, and uses that overtake event as a momentum signal to enter ATM call or put options. Positions are managed autonomously with configurabl  e stop-loss, target, trailing stop, time exit, and EOD square-off conditions.
=======
Rank Momentum v3 is a fully automated intraday options trading system for the Indian equity derivatives market. It monitors all 50 Nifty 50 stocks in real time via the Upstox WebSocket feed, detects when a stock displaces another from the #1 gainer or #1 loser position on the live leaderboard, and uses that overtake event as a momentum signal to enter ATM call or put options. Positions are managed autonomously with configurable stop-loss, target, trailing stop, time exit, and EOD square-off conditions.
>>>>>>> bf6a8ba680f610776b6af40a20ccd903d1d59779

The system runs on a Python backend deployed on AWS EC2. A Tauri desktop application (React + TypeScript) serves as the control and monitoring interface, communicating with the backend over a FastAPI REST server on port 8080.

---

## Architecture Overview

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
│  /scheduler/status · /analytics · /artifacts                │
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

**Deployment:** EC2 Ubuntu, `systemd` service (`Restart=always`). The daily scheduler runs inside the process — no external cron is needed. The backend is reachable via Elastic IP on port 8080. The AWS Security Group should restrict that port to the operator's IP.

---

## Quick Start

### Prerequisites

- Python 3.10+
- Node.js 18+ and npm (for frontend)
- Rust toolchain (for Tauri build)
- An Upstox developer account with API key, secret, and TOTP seed

### 1. Clone

```bash
git clone <repo-url>
cd vijay_trading_setup
```

### 2. Backend dependencies

```bash
cd Backend
pip install -r requirements.txt
playwright install chromium
```

### 3. Configure credentials

```bash
cp Backend/source/credentials_example.json Backend/source/credentials.json
# Edit credentials.json — fill in Upstox API key, secret, TOTP seed
# credentials.json is gitignored and must never be committed
```

Review `Backend/source/system_configs.json` and `Backend/source/strategy_configs.json` and adjust settings as needed (server IP, market timing overrides, strategy parameters).

### 4. Run the backend

**Production (crash-recovery + daily scheduler):**
```bash
python Backend/trading_automation_service.py
```

**Development / single-shot (no crash recovery):**
```bash
python Backend/services/orchestrator.py
```

The service authenticates with Upstox via headless Playwright 2FA, fetches the Nifty 50 list, builds instrument maps, connects the WebSocket, and begins the trading session automatically.

### 5. Run the frontend

```bash
cd Frontend/Tauri
npm install
npm run tauri dev
```

The desktop app opens. Log in with the credentials set in `system_configs.json → gui_auth` (default: `admin` / `trading123`). Set the host field to `http://<EC2-IP>:8080` for a remote server, or `http://localhost:8080` for local use.

---

## Folder Structure

```
vijay_trading_setup/
├── Backend/
│   ├── trading_automation_service.py   # Entry point — crash recovery + daily scheduler
│   ├── pyrightconfig.json              # IDE import resolution (extraPaths: modules, .)
│   ├── services/
│   │   ├── orchestrator.py             # 13-step startup sequence
│   │   ├── api_server.py               # FastAPI on :8080
│   │   ├── daily_scheduler.py          # 2-phase daily lifecycle
│   │   ├── schedule_service.py         # Market hours gating (trading_active flag)
│   │   ├── websocket_service.py        # Upstox WebSocket IO + data processor threads
│   │   ├── strategy_service.py         # Leaderboard + signal generator + position workers
│   │   ├── snapshot_service.py         # Timed market snapshots (09:09, 09:15, EOD)
│   │   └── background_service.py       # Capital sync, broker position polling
│   ├── modules/
│   │   ├── strategy/
│   │   │   ├── signal_generator.py     # Overtake → entry filters → signal emission
│   │   │   ├── entry_filters.py        # Sequential entry gate
│   │   │   ├── direction_prediction.py # basic / post_settlement_bias
│   │   │   ├── instrument_selection.py # ATM strike selection
│   │   │   ├── position_evaluation.py  # Full position lifecycle (25ms monitor loop)
│   │   │   ├── exit_condition.py       # Exit trigger evaluation (pure, no I/O)
│   │   │   └── order_management.py     # Paper simulation / live broker API
│   │   ├── data_management/
│   │   │   ├── leaderboard.py          # 50ms rank cycle + overtake detection
│   │   │   ├── instruments_manager.py  # NSE master contract + instrument maps
│   │   │   ├── nifty_50_fetcher.py     # Fetches current Nifty 50 constituent list
│   │   │   └── websocket_data.py       # Tick parser → SSOT market_data
│   │   ├── snapshots/
│   │   │   ├── pre_market_settlement.py
│   │   │   ├── market_open_leaderboard.py
│   │   │   └── eod_leaderboard.py
│   │   └── utils/
│   │       ├── premarket_checks.py     # Phase 1 preflight checks
│   │       ├── config_loader.py
│   │       ├── initialize_state.py
│   │       ├── upstox_auth.py          # Playwright headless TOTP auth
│   │       ├── session_restore.py      # Resume positions after crash/restart
│   │       └── system_checkup.py       # Data + WS + config health checks
│   ├── brokers/upstox/                 # Upstox v2 REST client + WebSocket client
│   └── source/
│       ├── system_configs.json         # 10-section system configuration
│       ├── strategy_configs.json       # 7-section strategy configuration
│       └── credentials.json            # NEVER committed — gitignored
├── Frontend/
│   ├── Tauri/                          # React + TypeScript + Tauri v1 desktop app
│   │   ├── src/
│   │   │   ├── pages/                  # Dashboard, Trades, Analytics, Reports,
│   │   │   │                           # Strategy, System, Credentials, Logs,
│   │   │   │                           # Connections, Status
│   │   │   ├── components/             # Sidebar, StatCard, FormField, LoadingScreen
│   │   │   └── state/                  # AppConfigContext, RuntimeContext
│   │   └── src-tauri/                  # Rust shell, Tauri config, build config
│   └── CTK/                            # Legacy CustomTkinter desktop app (archived)
└── Docs/
    ├── Strategy.md                     # Strategy design, pipeline, parameter reference
    ├── TDD.md                          # Technical design document
    ├── Developer_Guide.md              # Developer setup and contribution guide
    └── User_Guide.md                   # Operator guide for the desktop GUI
```

---

## Key Files

| File | Purpose |
|---|---|
| `Backend/trading_automation_service.py` | Production entry point. Wraps the orchestrator in a crash-recovery loop and runs the daily scheduler. |
| `Backend/services/orchestrator.py` | 13-step startup: state init → config load → auth → Nifty 50 fetch → instrument maps → session restore → schedule service → WebSocket → system checkup → strategy / snapshot / background services → keep-alive loop. |
| `Backend/services/api_server.py` | FastAPI server on `:8080`. All REST endpoints consumed by the frontend. Handles auth, status, positions, config read/write, control actions, logs, and artifacts. |
| `Backend/source/system_configs.json` | System-level settings: broker API limits, auth timing, market calendar, data logging, snapshot schedule, API server, daily scheduler. |
| `Backend/source/strategy_configs.json` | Strategy settings: trading mode, leaderboard, entry filters, direction prediction, instrument selection, exit conditions, position sizing. |
| `Backend/source/credentials.json` | Upstox API key, secret, TOTP seed. **Never committed.** |

---

## Daily Scheduler (2-Phase System)

The backend manages its own daily lifecycle. No external cron or systemd timer is required.

| Phase | Default Time | Actions |
|---|---|---|
| Phase 1 | 08:00 IST | Upstox auth, fetch Nifty 50 list, build instrument maps, preflight connectivity checks |
| Phase 2 | 08:45 IST (market open − 30 min) | Start full trading session (skips all Phase 1 fetches) |

If Phase 1 fails, trading is blocked for the day and the reason is stored in `state["system"]["preflight_result"]`. With `auto_continue_daily=true`, the scheduler resets automatically for the next trading day. Set `use_manual_timings=true` to override both times for testing.

Scheduler phase is tracked in `state["system"]["scheduler_phase"]`:

```
IDLE → PHASE_1 → PHASE_1_DONE → PHASE_2 → STOPPED
                      └→ PHASE_1_FAIL (no trading today)
```

Relevant API endpoints:

| Endpoint                      | Description                                         |
| ----------------------------- | --------------------------------------------------- |
| `GET /scheduler/status`       | Current phase, preflight result, auto_continue flag |
| `POST /control/start_day`     | Manually trigger Phase 1                            |
| `POST /control/auto_continue` | Toggle auto_continue_daily                          |

---

## Thread Model

| Thread | Cycle | Purpose |
|---|---|---|
| WS_IO | event-driven | Receive Upstox WebSocket ticks |
| WS_DataProcessor | event-driven | Parse ticks → SSOT `market_data` |
| Leaderboard | 50 ms | Rank 50 stocks, detect overtakes |
| SignalGenerator | 50 ms | Evaluate overtakes, emit signals |
| PositionEval-0..N | 25 ms | Per-position exit monitoring (one thread per open position) |
| SnapshotService | scheduled | Timed CSV snapshots (09:09, 09:15, EOD, live leaderboard 1 s) |
| BackgroundService | 1–10 s | Capital sync, broker position poll (live mode), system_status.json write |
| APIServer | event-driven | FastAPI HTTP on :8080 |

---

## REST API (Selected Endpoints)

| Method | Path | Description |
|---|---|---|
| `POST` | `/auth/login` | GUI authentication |
| `GET` | `/health` | Liveness check |
| `GET` | `/status` | Full system status (phase, services, PnL summary) |
| `GET` | `/positions/active` | Live open positions |
| `GET` | `/positions/closed` | Closed positions for the session |
| `GET` | `/config/strategy` | Read strategy_configs.json |
| `POST` | `/config/strategy` | Write strategy_configs.json |
| `GET` | `/config/system` | Read system_configs.json |
| `POST` | `/config/system` | Write system_configs.json |
| `POST` | `/control/start` | Start trading session |
| `POST` | `/control/stop` | Stop trading session |
| `POST` | `/control/kill_switch` | Emergency close all positions + stop |
| `POST` | `/control/exit_position/{id}` | Manually close one position |
| `GET` | `/scheduler/status` | Scheduler phase, preflight result, auto_continue flag |
| `POST` | `/control/start_day` | Manually trigger Phase 1 |
| `GET` | `/logs` | Structured log tail |
| `GET` | `/artifacts/list` | List generated session artifacts (CSV, XLSX) |

---

## Configuration Quick Reference

### system_configs.json (10 sections)

| Section | Key settings |
|---|---|
| `broker` | API rate limits, request timeouts |
| `auth` | Token reset time (03:30), headless Playwright args |
| `market` | Market open/close, Upstox calendar API integration, instrument fetch config, WebSocket settings |
| `data` | Log level, rotation (10 MB), retention (7 days), clear-on-startup rules |
| `snapshots` | 4 timed triggers (08:55, 09:09, 09:15, 15:30) + live leaderboard (1 s) |
| `services` | Resume-on-restart, close-positions-on-startup, broker sync interval |
| `api_server` | Host `0.0.0.0`, port `8080`, CORS, state broadcast interval |
| `gui_auth` | Frontend login `username` / `password` |
| `daily_scheduler` | Phase 1 time, Phase 2 offset, auto_continue, manual timing overrides |
| `quick_links` | Upstox URL, user guide path, cloud server URL |

### strategy_configs.json (7 sections)

| Section | Key settings |
|---|---|
| `trading_mode` | `paper` or `live`; controls whether real orders are placed |
| `leaderboard` | Circuit limit filter (±20%), suspended stock filter |
| `entry_filters` | Bootstrap orders, change % threshold, discard overtakes (pair flip / cooldown), premium range |
| `direction_prediction` | Mode (`basic` or `post_settlement_bias`), conflict gate, `allow_neutral`, smoothing |
| `instrument_selection` | Strike offset, strike reference (ATM/ITM/OTM), entry/exit slippage buffer % |
| `exit_conditions` | Stop loss, target, trailing target, trailing stop, time exit, EOD square-off |
| `positions` | Max concurrent positions, lot size, monitor interval (25 ms), max per symbol, broker sync |

---

## Security Notes

- `Backend/source/credentials.json` is listed in `.gitignore` and must never be committed to version control.
- The AWS Security Group should restrict port 8080 to the operator's IP address only.
- GUI auth credentials are stored in `system_configs.json → gui_auth`. Change the defaults (`admin` / `trading123`) before deploying to production.
- `trading_mode.mode` is `"paper"` by default — no real orders are placed until this is explicitly changed to `"live"`.

---

## Documentation

| Document | Path |
|---|---|
| Strategy design, pipeline, and parameter reference | `Docs/Strategy.md` |
| Technical design document | `Docs/TDD.md` |
| Developer guide | `Docs/Developer_Guide.md` |
| Operator / user guide | `Docs/User_Guide.md` |
