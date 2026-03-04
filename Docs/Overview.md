# Rank Momentum v2 — Overview

## What Is This?

**Rank Momentum v2** is a High-Frequency Trading (HFT) automation system that trades Nifty 50 stock options on the National Stock Exchange (NSE) of India via the Upstox broker.

It is a **fully automated strategy**:
- Monitors all 50 Nifty stocks in real-time
- Detects when a stock breaks into rank #1 (top gainer or top loser)
- Automatically selects and buys the corresponding option (CE or PE)
- Monitors the position continuously with multiple exit conditions
- Reports everything to Google Sheets and a local GUI

---

## The Core Idea — Rank Overtake Momentum

### Premise
When a Nifty 50 stock suddenly jumps to the **#1 position** in the daily gainers or losers list, it has strong directional momentum. That momentum typically carries over to its call (CE) or put (PE) options, which can deliver 5–30%+ moves in minutes.

### Signal
- **Stock becomes #1 Gainer** → Buy its ATM Call Option (CE)
- **Stock becomes #1 Loser** → Buy its ATM Put Option (PE)
- A "rank overtake" is when Stock A displaces Stock B from rank #1

### Entry
- Entry is at the first available ask price + slippage buffer
- Paper mode: simulates the fill at that price
- Live mode: places a real limit order via Upstox API, polls for confirmation

### Exit (in priority order)
1. **Stop Loss** — hard floor (default: −8% from entry)
2. **Take Profit / Target** — lock profit at fixed % (default: +15%)
3. **Trailing Target** — extend target upward once activated, exit on pullback
4. **Trailing Stop Loss** — trail below peak LTP once armed
5. **Time Exit** — force-close after max holding time (default: 120s)
6. **EOD Square-Off** — exit all before market close (runtime: market close - 2 minutes)

---

## What It Is NOT

- Not a market-maker or arbitrage system
- Not multi-leg or complex options strategy
- Not designed for intraday swing holding overnight
- Not a black-box: all logic is configurable via JSON configs and the GUI

---

## System Components

| Component | Role |
|---|---|
| **Python Backend** | Core engine: data, strategy, orders, monitoring |
| **FastAPI REST Server** | HTTP API that the GUI connects to |
| **Upstox Broker** | Market data (WebSocket) + order execution |
| **Google Sheets** | Live monitoring dashboard (9 tabs) |
| **CustomTkinter GUI** | Local desktop frontend for config + monitoring |

---

## Trading Modes

| Mode | Orders Placed? | Fill Source | Use Case |
|---|---|---|---|
| `paper` | No | Simulated at ask price | Testing and tuning |
| `live` | Yes (real money) | Broker confirmation | Production |

---

## Market Coverage

- **Universe**: Nifty 50 stocks (50 stocks)
- **Instruments**: NSE F&O options (CE and PE) for each stock
- **Strike Selection**: ATM ± N strikes, configurable
- **Expiry**: Weekly by default (nearest expiry within 7 days)
- **Lots**: Configurable per-trade (default: 1 lot)
- **Max Simultaneous Positions**: Configurable (default: 4)

---

## Operational Hours (NSE)

| Time | Event |
|---|---|
| 08:30 | System starts (cloud cron) |
| 08:55 | Pre-market snapshot (leaderboard CSV) |
| 09:09 | Post-settlement snapshot (option premiums) |
| 09:15 | Market opens — strategy activates, bootstrap orders fire |
| 09:15-market close | Active trading (signals, entries, exits) |
| market close - 2 min | EOD square-off begins (runtime-aligned) |
| 15:30 | EOD snapshot saved |
| market close + 15 min | System auto-shutdown |

---

## Key Technical Facts

- **Language**: Python 3.11+
- **Broker API**: Upstox v2 REST + WebSocket
- **Market data latency**: ~50ms (WebSocket ticks)
- **Strategy cycle**: 50ms leaderboard rank cycle
- **Position monitor**: 25ms exit check cycle
- **Config format**: JSON (two files: system_configs.json, strategy_configs.json)
- **State store**: In-memory SSOT dict with per-section RLocks (thread-safe)
- **No database**: All state is in-memory; snapshots persist to CSV files
- **Persistence**: Closed positions and signals saved as CSV per session

---

## Repository Structure

```
vijay_trading_setup-main/
├── main.py                    # Entry point, 13-step startup orchestrator
├── source/                    # Configuration files
│   ├── system_configs.json    # 9-section system config
│   ├── strategy_configs.json  # 7-section strategy logic config
│   └── credentials.json       # Upstox + Google Sheets credentials
├── services/                  # Thread-owning service modules
│   ├── websocket_service.py
│   ├── strategy_service.py
│   ├── snapshot_service.py
│   ├── background_service.py
│   ├── google_sheets_service.py
│   └── api_server.py
├── strategy/                  # Strategy pipeline modules
│   ├── signal_generator.py
│   ├── position_evaluation.py
│   ├── entry_filters.py
│   ├── direction_prediction.py
│   ├── instrument_selection.py
│   ├── exit_condition.py
│   ├── order_management.py
│   └── strategy_utils.py
├── data_management/           # Market data ingestion and processing
│   ├── leaderboard.py
│   ├── websocket_setup.py
│   ├── websocket_data.py
│   ├── nifty_50_fetcher.py
│   └── instruments_manager.py
├── brokers/upstox/            # Broker API layer
│   ├── auth.py
│   ├── orders.py
│   ├── positions.py
│   ├── capital.py
│   ├── websocket.py
│   ├── instruments.py
│   └── rate_limiter.py
├── snapshots/                 # Snapshot persistence modules
│   ├── pre_market_leaderboard.py
│   ├── pre_market_settlement.py
│   ├── market_open_leaderboard.py
│   ├── eod_leaderboard.py
│   └── position_closed.py
├── utils/                     # Utilities and setup helpers
│   ├── initialize_state.py
│   ├── config_loader.py
│   ├── upstox_auth.py
│   ├── session_restore.py
│   ├── system_checkup.py
│   ├── shutdown.py
│   ├── eod_exit.py
│   ├── setup_schema.py
│   ├── logging_setup.py
│   ├── terminal_display.py
│   ├── utilities.py
│   └── data_cleanup.py
├── GUI/                       # Desktop frontend (CustomTkinter)
│   ├── app.py
│   ├── base.py
│   ├── config_page.py
│   ├── theme.py
│   ├── app_config.py
│   ├── api_client.py
│   └── pages/
│       ├── login.py
│       ├── dashboard.py
│       ├── trades.py
│       ├── strategy.py
│       ├── system.py
│       ├── credentials.py
│       ├── connections.py
│       ├── status.py
│       ├── logs.py
│       └── settings.py
└── docs/                      # Documentation
```
