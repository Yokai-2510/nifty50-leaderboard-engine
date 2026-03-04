# Rank Momentum v2 — HFT Options Trading System

Fully automated momentum trading system for Nifty 50 options via Upstox broker. Detects rank-1 overtakes in real-time and places CE/PE trades with configurable multi-condition exits.

---

## Quick Overview

| Item | Detail |
|---|---|
| Strategy | Rank-1 overtake momentum in Nifty 50 options |
| Instruments | NSE F&O — CE and PE options |
| Broker | Upstox v2 REST + WebSocket |
| Modes | Paper (simulated) and Live (real orders) |
| Backend | Python 3.11 + FastAPI, cloud-hosted |
| Frontend | CustomTkinter desktop GUI + PyInstaller exe |
| Monitoring | Google Sheets (9 tabs, live) |
| Config | Two JSON files: system_configs.json + strategy_configs.json |

---

## How to Run

Two terminals required — start backend first.

**Terminal 1 — Backend (production):**
```bash
python Backend/trading_automation_service.py
```
Or for dev/testing (single-shot, no crash recovery):
```bash
python Backend/services/orchestrator.py
```

**Terminal 2 — Frontend:**
```bash
python Frontend/GUI/app.py
```
On login, enter backend URL: `http://localhost:8080` (same machine) or `http://SERVER_IP:8080` (remote).

---

## How It Works (30-Second Summary)

1. WebSocket receives real-time ticks for all 50 Nifty stocks + their options
2. Leaderboard ranks stocks every 50ms — detects when a new stock becomes #1 gainer or loser
3. Signal generator evaluates the overtake through entry filters → selects CE or PE
4. Position worker buys the option, monitors every 25ms, exits on configured conditions
5. Results stream to Google Sheets and the desktop GUI

---

## Documentation

| Document | Contents |
|---|---|
| [Overview.md](../Docs/Overview.md) | What the system is, market coverage, operational hours, repo structure |
| [System_Architecture.md](../Docs/System_Architecture.md) | Thread model, data flow diagrams, SSOT, REST API, startup/shutdown sequence |
| [Technical_Design.md](../Docs/Technical_Design.md) | Technical design: all modules, contracts, position schema, design decisions, perf targets |
| [Strategy.md](../Docs/Strategy.md) | Strategy pipeline, entry filters, direction prediction, exit conditions, trade walk-through |
| [Setup_Guide.md](../Docs/Setup_Guide.md) | Dev environment, Upstox API, Google Sheets, cloud hosting, cron, exe compilation, run instructions |
| [User_Guide.md](../Docs/User_Guide.md) | All GUI pages explained, strategy examples, technical strategy implementation |

---

## Repository Structure

```
vijay_trading_setup-main/
├── Backend/
│   ├── trading_automation_service.py  # Production entry point (crash-recovery loop)
│   ├── services/                      # Thread-owning service orchestrators
│   │   ├── orchestrator.py            # 13-step startup entry point (dev / single-shot)
│   │   ├── api_server.py              # FastAPI REST server (:8080)
│   │   ├── websocket_service.py       # WS_IO + WS_DataProcessor threads
│   │   ├── strategy_service.py        # Leaderboard + SignalGen + PositionEval threads
│   │   ├── snapshot_service.py        # Time-based + event-based CSV writes
│   │   ├── background_service.py      # Capital sync + SSOTDump + LivePositions
│   │   └── google_sheets_service.py   # SSOT → 9 GSheets tabs
│   ├── modules/
│   │   ├── strategy/                  # Trading strategy pipeline
│   │   │   ├── signal_generator.py    # Overtake → entry filters → signal emission
│   │   │   ├── entry_filters.py       # Sequential entry gate (6 filters)
│   │   │   ├── direction_prediction.py
│   │   │   ├── instrument_selection.py
│   │   │   ├── position_evaluation.py # Full position lifecycle (25ms monitor)
│   │   │   ├── exit_condition.py      # 6 exit triggers (pure, no I/O)
│   │   │   └── order_management.py    # Paper simulate / Live broker API
│   │   ├── data_management/           # Market data pipeline
│   │   │   ├── leaderboard.py         # 50ms rank cycle + overtake detection
│   │   │   ├── websocket_data.py      # Tick parser + smart snapshot ring buffers
│   │   │   └── instruments_manager.py # NSE master contract + instrument maps
│   │   ├── google_sheets/             # GSheets write helpers
│   │   ├── snapshots/                 # CSV persistence (positions, leaderboards)
│   │   └── utils/                     # Setup + runtime utilities
│   ├── brokers/upstox/                # Upstox API wrappers
│   └── source/                        # Config + credentials
│       ├── system_configs.json        # 9-section: broker, auth, market, data, snapshots, display, GSheets, services, API
│       ├── strategy_configs.json      # 7-section: mode, leaderboard, filters, direction, instruments, exits, positions
│       └── credentials.json           # Upstox OAuth + GSheets service account (NEVER commit)
├── Frontend/
│   └── GUI/                           # Desktop frontend (CustomTkinter)
│       ├── app.py                     # Main window + nav
│       ├── api_client.py              # HTTP client (stdlib only)
│       └── pages/                     # 10 pages
└── Docs/                              # All documentation
```

---

## Key Config Files

### `Backend/source/system_configs.json` — 9 Sections
```
broker      API timeouts, force_fetch
auth        OAuth token time, headless browser, Playwright args
market      Market hours, WebSocket smart buffer (lookback=30s), instruments
data        File paths, logging, clear_on_startup (time-window guarded)
snapshots   4 timed triggers (08:55, 09:09, 09:15, 15:30) + live leaderboard
display     Terminal dashboard sections and refresh interval
google_sheets  Enabled, spreadsheet_id, tab names, startup clear
services    Capital sync, optional ssot_dump, system_status, resume flags
api_server  Host (0.0.0.0), port (8080), CORS, instance_id
```

### `Backend/source/strategy_configs.json` — 7 Sections
```
trading_mode        paper | live
leaderboard         50ms rank cycle, top/bottom 5, circuit filters
entry_filters       bootstrap (09:15), change% threshold, pair flip cooldown, spread, volume, premium
direction_prediction basic | post_settlement_bias | ring_buffer_bias; smoothing; conflict gate
instrument_selection custom (ATM±N) | dynamic (scored); entry/exit slippage %
exit_conditions     SL (-8%), Target (+15%), TrailingTarget, TrailingSL, TimeExit (120s), EOD (15:28)
positions           max=4, lots=1, monitor=25ms, max_per_symbol=1, broker_sync (live)
```

---

## Thread Overview

| Thread | Cycle | Purpose |
|---|---|---|
| WS_IO | event | Receive Upstox WebSocket ticks |
| WS_DataProcessor | event | Parse ticks → SSOT market_data + ring buffers |
| Leaderboard | 50ms | Rank 50 stocks, detect overtakes |
| SignalGenerator | 50ms | Evaluate overtakes, emit signals |
| PositionEval-0..N | 25ms | Per-position exit monitoring |
| Snapshot | 0.5–5s | Time-based + event-based CSV writes |
| Background | 10s | Capital sync + system_status.json |
| SSOTDump | 60s | Optional config snapshot writeback (can be disabled) |
| LivePositions | 1s | Broker PnL sync (live mode only) |
| GoogleSheets | 2s | SSOT → 9 GSheets tabs |
| TerminalDisplay | 3s | Terminal dashboard |
| APIServer | event | FastAPI HTTP |

---

## REST API (Port 8080)

| Endpoint | Purpose |
|---|---|
| POST /auth/login | GUI authentication |
| GET /health | Liveness check |
| GET /status | Full system status + heartbeats + PnL |
| GET /positions?status_filter=all\|ACTIVE\|CLOSED | Position list |
| GET /config/file/{name} | Read config file |
| POST /config/file/{name} | Write config file |
| PATCH /config/live/{name} | Update single dot-path key live |
| POST /test/credentials | Test Upstox API key |
| GET /test/connectivity | Test all external services |
| POST /control/start\|stop | Pause/resume trading |
| POST /control/exit_positions | Exit all ACTIVE positions |
| POST /control/exit_position/{id} | Exit one position manually |
| POST /control/shutdown\|restart | System control |
| GET /artifacts/list | List generated EOD/session artifacts |
| POST /artifacts/generate | Generate artifacts on demand |
| GET /artifacts/download?filename=... | Download artifact file (JSON/CSV/XLSX) |
| GET /logs/files | List log files |
| GET /logs/content | Read log with filters |

---

## Strategy Exit Priority

| Priority | Trigger | Condition |
|---|---|---|
| 1 | STOP_LOSS | pnl_pct <= -8.0% |
| 2 | TARGET | pnl_pct >= +15.0% |
| 3 | TRAILING_TARGET | Arms at +15%, trails 5% below peak |
| 4 | TRAILING_STOP | Arms at +4%, trails 1.5% below peak |
| 5 | TIME_EXIT | Held > 120 seconds |
| 6 | EOD_SQUAREOFF | Time >= 15:28:00 |

(All defaults; fully configurable in strategy_configs.json or via GUI)

---

## Setup Checklist

- [ ] Python 3.11 + venv + `pip install -r requirements.txt`
- [ ] `playwright install chromium`
- [ ] Upstox developer app created → API Key + Secret in `Backend/source/credentials.json`
- [ ] TOTP key saved in `Backend/source/credentials.json`
- [ ] Google Cloud project → Sheets API + Drive API enabled
- [ ] Service account created → key JSON in `Backend/source/credentials.json → google_sheets`
- [ ] Google Sheet created + shared with service account email
- [ ] `spreadsheet_id` set in `Backend/source/system_configs.json`
- [ ] Cloud VPS provisioned (2+ vCPU, 2+ GB RAM, Ubuntu 22.04, Mumbai region)
- [ ] Code deployed to cloud + cron set for 08:30 Mon–Fri (`python Backend/trading_automation_service.py`)
- [ ] Port 8080 open in firewall
- [ ] GUI compiled with PyInstaller + `preferences.json` path fixed for exe

→ Full step-by-step: [Setup_Guide.md](Docs/Setup_Guide.md)

---

## Default Credentials (Change Before Production)

```
GUI Login:   admin / trading123
             (set in system_configs.json → gui_auth)

Backend:     http://YOUR_SERVER_IP:8080
```

---

## Important Notes

- **Paper mode by default** — no real orders placed until `trading_mode.mode = "live"`
- **Credentials file** (`Backend/source/credentials.json`) must NEVER be committed to git
- **ignore_market_hours** in system_configs — set `true` only for testing outside NSE hours
- **GUI config edits are saved immediately** via API patch; periodic SSOTDump is optional
- **Max positions** = number of concurrent PositionEval threads = `positions.max_positions`
