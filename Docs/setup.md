# User Setup Guide

## Vijay Trading System — Complete Setup from Scratch

**Platform:** Linux / macOS / Windows (WSL2 recommended on Windows)
**Python:** 3.11+
**Broker:** Upstox (India)
**Last Updated:** 2026-02-27

---

## Table of Contents

1. [Prerequisites](#1-prerequisites)
2. [Project Setup (venv + dependencies)](#2-project-setup)
3. [Upstox Developer Account Setup](#3-upstox-developer-account)
4. [Google Cloud Project + Service Account](#4-google-cloud-setup)
5. [Google Sheets Configuration](#5-google-sheets-configuration)
6. [credentials.json Setup](#6-credentialsjson)
7. [system_configs.json — Key Settings](#7-system_configsjson)
8. [strategy_configs.json — Strategy Parameters](#8-strategy_configsjson)
9. [Running in Paper Mode (first run)](#9-first-run-paper-mode)
10. [Running in Live Mode](#10-live-mode)
11. [API Server + GUI (Optional)](#11-api-server--gui)
12. [Cloud Deployment (Optional)](#12-cloud-deployment)
13. [Common Issues](#13-common-issues)

---

## 1. Prerequisites

### System requirements
- Python 3.11 or 3.12
- `git`
- A terminal (bash/zsh)
- A Google account (for Google Sheets)
- An Upstox trading account with API access enabled

### Install Python 3.11+ (Ubuntu/Debian)

```bash
sudo apt update
sudo apt install python3.11 python3.11-venv python3.11-dev -y
```

### Install Python 3.11+ (macOS)

```bash
brew install python@3.11
```

---

## 2. Project Setup

### 2.1 Clone the repository

```bash
git clone <repository_url> vijay_trading_setup
cd vijay_trading_setup
```

### 2.2 Create and activate virtual environment

```bash
python3.11 -m venv venv
source venv/bin/activate        # Linux/macOS
# venv\Scripts\activate         # Windows
```

### 2.3 Install dependencies

```bash
pip install --upgrade pip
pip install -r requirements.txt
```

### 2.4 Install Playwright browsers (for Upstox 2FA automation)

```bash
playwright install chromium
playwright install-deps chromium
```

### 2.5 Verify installation

```bash
python -c "import upstox_client; import loguru; import playwright; print('OK')"
```

---

## 3. Upstox Developer Account

Upstox requires a developer app to access the API. This is separate from your trading account.

### 3.1 Create a developer app

1. Go to [Upstox Developer Console](https://developer.upstox.com)
2. Log in with your Upstox trading account credentials
3. Click **Create App**
4. Fill in:
   - **App Name:** Any name (e.g., "VijayTrader")
   - **Redirect URL:** `http://localhost` (exactly this — no trailing slash)
   - **Description:** Optional
5. Submit and wait for approval (usually instant for paper trading, may take 1-2 days for live)

### 3.2 Get your API Key and Secret

After app creation:
1. Go to **My Apps** → click your app
2. Note the **API Key** and **API Secret**
3. Keep these safe — treat them like passwords

### 3.3 Get your TOTP Key

The system uses TOTP (Time-based One-Time Password) to automate 2FA login:

1. Log in to Upstox web → **Profile** → **Security**
2. Enable **Two-Factor Authentication (TOTP)**
3. When setting up TOTP, Upstox shows a QR code **and** a text key
4. Copy the **text key** (looks like: `JBSWY3DPEHPK3PXP`)
5. This is your `totp_key` — save it

> If you already have TOTP enabled and don't have the key, disable and re-enable TOTP to see the key again.

### 3.4 Get your mobile number and PIN

- `mobile_no`: Your registered Upstox mobile number (with country code: e.g., `+919876543210`)
- `pin`: Your 6-digit Upstox login PIN

---

## 4. Google Cloud Setup

Google Sheets integration requires a Google Cloud service account. This is free.

### 4.1 Create a Google Cloud Project

1. Go to [Google Cloud Console](https://console.cloud.google.com)
2. Click **Select a project** → **New Project**
3. Name it (e.g., "VijayTrading") → **Create**
4. Note your **Project ID** (e.g., `vijaytrading-12345`)

### 4.2 Enable Google Sheets API

1. In your project: **APIs & Services** → **Library**
2. Search for **Google Sheets API** → **Enable**
3. Search for **Google Drive API** → **Enable**

### 4.3 Create a Service Account

1. Go to **APIs & Services** → **Credentials**
2. Click **Create Credentials** → **Service Account**
3. Fill in:
   - **Name:** `vijay-trading-bot` (or any name)
   - **ID:** auto-filled
4. Click **Done** (skip optional role assignment)

### 4.4 Generate a JSON Key

1. In **Credentials**, find your new service account → click it
2. Go to **Keys** tab → **Add Key** → **Create new key**
3. Select **JSON** → **Create**
4. A JSON file downloads automatically — this is your Google service account key
5. Keep this file secure

The downloaded file contains:
```json
{
  "type": "service_account",
  "project_id": "vijaytrading-12345",
  "private_key_id": "abc123...",
  "private_key": "-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----\n",
  "client_email": "vijay-trading-bot@vijaytrading-12345.iam.gserviceaccount.com",
  "client_id": "123456789",
  ...
}
```

---

## 5. Google Sheets Configuration

### 5.1 Create a Google Spreadsheet

1. Go to [Google Sheets](https://sheets.google.com)
2. Create a new blank spreadsheet
3. Name it (e.g., `Paper_Trade_Feb2026`)
4. Copy the **Spreadsheet ID** from the URL:
   - URL: `https://docs.google.com/spreadsheets/d/1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms/edit`
   - ID: `1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms`

### 5.2 Share the spreadsheet with the service account

1. In your spreadsheet: **Share** (top right)
2. Add the service account email as **Editor**:
   - Email: `vijay-trading-bot@vijaytrading-12345.iam.gserviceaccount.com`
3. Click **Send**

The system will auto-create 9 tabs on first run:
`Dashboard`, `Active_Positions`, `Closed_Positions`, `Live_Leaderboard`, `Pre_Settlement`, `Post_Settlement`, `Market_Open`, `EOD`, `Overtake_Logs`

---

## 6. credentials.json

Copy the example file and fill in your credentials:

```bash
cp source/credentials_example.json source/credentials.json
```

Edit `source/credentials.json`:

```json
{
  "upstox": {
    "api_key":      "YOUR_UPSTOX_API_KEY",
    "api_secret":   "YOUR_UPSTOX_API_SECRET",
    "redirect_uri": "http://localhost",
    "totp_key":     "YOUR_TOTP_KEY",
    "mobile_no":    "+919876543210",
    "pin":          "123456"
  },

  "google_sheets": {
    "spreadsheet_name": "Paper_Trade_Feb2026",
    "type": "service_account",
    "project_id": "vijaytrading-12345",
    "private_key_id": "abc123...",
    "private_key": "-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----\n",
    "client_email": "vijay-trading-bot@vijaytrading-12345.iam.gserviceaccount.com",
    "client_id": "123456789",
    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
    "token_uri": "https://oauth2.googleapis.com/token",
    "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
    "client_x509_cert_url": "https://www.googleapis.com/robot/v1/metadata/x509/vijay-trading-bot%40vijaytrading-12345.iam.gserviceaccount.com",
    "universe_domain": "googleapis.com"
  }
}
```

> Copy all fields from the downloaded service account JSON into the `google_sheets` section.

**Security:** `credentials.json` is gitignored. Never commit it. Never share it.

---

## 7. system_configs.json — Key Settings

File: `source/system_configs.json`

### Minimum required settings

```json
{
  "market": {
    "ignore_market_hours": false
  },
  "google_sheets": {
    "enabled": true,
    "spreadsheet_id": "1BxiMVs0XRA5nFMdKvBdBZjgmUUqptlbs74OgVE2upms",
    "spreadsheet_name": "Paper_Trade_Feb2026"
  },
  "api_server": {
    "enabled": false
  }
}
```

### Key settings explained

| Setting | Path | Default | Notes |
|---------|------|---------|-------|
| `ignore_market_hours` | `market.ignore_market_hours` | `false` | Set `true` for testing outside 9:15–15:30 |
| `spreadsheet_id` | `google_sheets.spreadsheet_id` | `""` | Required for Google Sheets |
| `enabled` | `google_sheets.enabled` | `true` | Set `false` to disable Google Sheets entirely |
| `resume_on_restart` | `services.resume.resume_on_restart` | `true` | Load today's positions on restart |
| `close_positions_on_startup` | `services.resume.close_positions_on_startup` | `true` | Close all ACTIVE positions on startup |
| `clear_on_startup.enabled` | `data.clear_on_startup.enabled` | `false` | Wipe today's logs/snapshots on startup |
| `retention_days` | `data.data_cleanup.retention_days` | `30` | Delete data older than N days |
| `api_server.enabled` | `api_server.enabled` | `false` | Enable REST API for GUI |
| `api_server.instance_id` | `api_server.instance_id` | `"local"` | Label for this instance (e.g., `"cloud-vm"`) |

### Paths

All paths are relative to the project root. They are configured under `data.paths`. The default structure:
```
data/cache/                         ← cached CSV/JSON from NSE/Upstox
data/YYYY-MM-DD/strategies/{id}/    ← today's logs, snapshots, orders
source/                             ← configs and credentials
```

Do not change paths unless you have a specific reason.

---

## 8. strategy_configs.json — Strategy Parameters

File: `source/strategy_configs.json`

This file controls all strategy logic. It is hot-reloaded every 30 seconds — changes take effect without restarting the system.

### Key sections

**`trading_mode`**
```json
{
  "trading_mode": {
    "mode": "paper"
  }
}
```
Values: `"paper"` | `"live"`

- `paper`: No broker orders placed. Simulated fills at current LTP.
- `live`: Full broker order placement and confirmation.

**`leaderboard`**
```json
{
  "leaderboard": {
    "top_count": 3,
    "bottom_count": 3,
    "min_stocks_for_ranking": 30
  }
}
```
- `top_count` / `bottom_count`: How many gainers/losers to track for overtake detection
- `min_stocks_for_ranking`: Minimum stocks with live data before leaderboard activates

**`entry_filters`** — critical settings
```json
{
  "entry_filters": {
    "bias": {
      "mode": "simple",
      "threshold": 0.3,
      "lookback_seconds": 30
    },
    "volume": {
      "enabled": true,
      "min_stock_volume": 100000,
      "min_option_volume": 500
    }
  }
}
```

**`exit_conditions`**
```json
{
  "exit_conditions": {
    "stop_loss_pct": 30.0,
    "take_profit_pct": 50.0,
    "trailing_sl": {
      "enabled": true,
      "activation_pct": 20.0,
      "trail_pct": 10.0
    },
    "time_based": {
      "enabled": true,
      "max_hold_seconds": 1800
    }
  }
}
```

**`positions`**
```json
{
  "positions": {
    "max_concurrent": 3,
    "size_lots": 1
  }
}
```

---

## 9. First Run — Paper Mode

Paper mode is recommended for initial setup verification. It runs the full system without placing any real orders.

### Step 1: Set paper mode

In `source/strategy_configs.json`:
```json
{
  "trading_mode": {"mode": "paper"}
}
```

### Step 2: Enable testing outside market hours (optional)

In `source/system_configs.json`, if testing outside 9:15–15:30 IST:
```json
{
  "market": {
    "ignore_market_hours": true
  }
}
```

### Step 3: Run the system

```bash
cd vijay_trading_setup
source venv/bin/activate
python main.py
```

### Step 4: First-run login flow

On the very first run (or if the cached token is expired), the system opens a Chromium browser window for Upstox 2FA login:

1. A browser opens automatically
2. It fills in your mobile number and PIN from `credentials.json`
3. It enters the TOTP code automatically using your `totp_key`
4. On success, the token is cached in `data/cache/auth_token.json`
5. Subsequent runs skip the browser and use the cached token

If the browser fails or 2FA is not completing:
- Check `mobile_no` format: must include country code (`+91...`)
- Check `totp_key` is the raw base32 key, not a QR URL
- Set `auth.headless: false` in `system_configs.json` to see the browser window

### Step 5: Verify startup

Expected console output sequence:
```
============================================================
  VIJAY TRADING SYSTEM
============================================================
[SETUP]   Runtime schema initialized (5 directories)
[AUTH]    Token loaded from cache
[DATA]    Nifty 50: 50 symbols loaded
[DATA]    Master contract: 350 instruments mapped
[SESSION] Previous session restored: 0 positions
[SYS]     System initialized — auth, instruments, session ready
[WS]      WebSocket connected — 350 instruments subscribed
[WS]      Data flowing: 50 stocks live
[STRAT]   Leaderboard running | Signal generator running | 2 workers ready
[SYS]     READY — all services running  |  Ctrl+C to exit
```

### Step 6: Verify Google Sheets

Open your spreadsheet. Within 2-3 seconds of startup, the Dashboard tab should show:
- Session date, mode (PAPER), uptime counter
- Capital: 0 (paper mode, no broker fetch)
- Active positions: 0, Closed: 0

If tabs are not created automatically, check:
- `spreadsheet_id` is set in `system_configs.json`
- Service account email has **Editor** access to the spreadsheet
- Google Sheets API and Drive API are enabled in your GCP project

---

## 10. Live Mode

**Warning:** Live mode places real orders with real money. Thoroughly test in paper mode first.

### 10.1 Switch to live mode

In `source/strategy_configs.json`:
```json
{
  "trading_mode": {"mode": "live"}
}
```

### 10.2 Verify Upstox app status

Your Upstox developer app must be approved for live trading. Check the developer console:
- App status: **Active** (not Pending)
- Redirect URL matches exactly: `http://localhost`

### 10.3 Verify funds

The system reads available margin from `GET /v2/user/fund-margin` in live mode. Check the Dashboard tab in Google Sheets — `Available Margin` should show your actual available capital.

### 10.4 Order verification

On first live trade:
1. Check the `orders/` directory in today's data folder for the API request/response JSON
2. Check the `Closed_Positions` tab in Google Sheets — `entry_details.order_id` should be a real Upstox order ID
3. Verify in Upstox app → Order Book

### 10.5 Risk settings (recommended minimum)

```json
{
  "exit_conditions": {
    "stop_loss_pct": 25.0,
    "take_profit_pct": 40.0,
    "time_based": {
      "enabled": true,
      "max_hold_seconds": 900
    }
  },
  "positions": {
    "max_concurrent": 2,
    "size_lots": 1
  }
}
```

Start with `max_concurrent: 1` and `size_lots: 1` for the first live session.

---

## 11. API Server + GUI (Optional)

The API server exposes a REST interface for external GUI tools or monitoring dashboards.

### 11.1 Enable the API server

In `source/system_configs.json`:
```json
{
  "api_server": {
    "enabled": true,
    "host": "0.0.0.0",
    "port": 8080,
    "instance_id": "local",
    "cors_origins": ["http://localhost:3000"]
  }
}
```

### 11.2 Verify the server is running

After starting the system:
```bash
curl http://localhost:8080/health
# Response: {"status": "ok", "is_running": true, "instance_id": "local", "timestamp": "..."}
```

### 11.3 Available endpoints

| Endpoint | Description |
|----------|-------------|
| `POST /auth/login` | GUI login: `{username, password}` → `{ok: true}` or HTTP 401 |
| `GET /health` | Server health check |
| `GET /status` | System status (running, mode, heartbeats, PnL, capital) |
| `GET /positions` | Positions list (`?status_filter=ACTIVE\|CLOSED\|all`) |
| `GET /config/file/{name}` | Read config file (`strategy`, `system`, `credentials`) |
| `POST /config/file/{name}` | Write full config file + update SSOT |
| `PATCH /config/live/{name}` | Update single key in SSOT + file (`{key_path, value}`) |
| `GET /test/connectivity` | Test Upstox + Google Sheets + backend state |
| `POST /test/credentials` | Test Upstox API credentials (no save) — returns `{ok, profile_name}` |
| `POST /control/start` | Resume trading |
| `POST /control/stop` | Pause trading |
| `POST /control/shutdown` | Graceful shutdown |
| `POST /control/exit_positions` | Exit all active positions |
| `POST /control/exit_position/{id}` | Set `trigger=MANUAL` on one active position |
| `GET /logs/files` | List log files |
| `GET /logs/content` | Read log lines with filter |

### 11.4 CustomTkinter GUI setup

The GUI (`GUI/`) is a standalone Python desktop application built with CustomTkinter.

**Run the GUI:**
```bash
python run_gui.py
# or:
python -m GUI
```

**Login:** Enter the backend URL (e.g., `http://localhost:8080`), username (`admin`), and password (`trading123`).

**GUI pages:**
- **Dashboard** — system controls (Resume/Pause/Exit All), 6 stat cards, quick links
- **Trades** — active position cards with manual exit; closed positions table
- **Status** — service health (heartbeat-based), runtime info
- **Strategy** — all strategy parameters with auto-save on change
- **System** — infrastructure config (9 tabs: Broker, Auth, Market, Data, Snapshots, Terminal, Google Sheets, Services, API Server)
- **Credentials** — UPSTOX API keys + Google Sheets service account (two tabs)
- **Logs** — log viewer with level/tag/search filters
- **Connections** — per-service connectivity test, backend URL, system controls
- **Settings** — theme selector (5 themes), display name, greeting message

**GUI preferences** are saved to `GUI/gui_preferences.json` (theme, display name, greeting message, last_host). This file is local only — never committed.

### 11.5 instance_id for multi-instance setups

If running multiple instances (e.g., local + cloud), set a unique `instance_id`:
```json
{
  "api_server": {
    "instance_id": "cloud-mumbai-1"
  }
}
```
This ID appears in `/api/status` responses and system_status.json — useful for identifying which instance a GUI is connected to.

---

## 11.6 New Features Reference

### Trailing Target (exit_conditions.trailing_target)

Instead of exiting at a fixed profit target, the trailing target extends take-profit upward as the position moves in your favour:

```json
"trailing_target": {
  "enabled": false,
  "activation_pct": 15.0,
  "extend_distance_pct": 5.0,
  "max_extension_pct": 50.0
}
```

- Arms when `pnl_pct >= activation_pct`
- Trails `extend_distance_pct` below peak LTP (level only moves up, never down)
- Hard exits at `max_extension_pct` ceiling regardless of trailing level
- Requires `target.enabled = true` (trailing target replaces the fixed target exit)

### SSOT → JSON Dump (replaces hot reload)

Every 60 seconds (configurable via `services.ssot_dump.interval_seconds`), the background service writes the current SSOT state back to the JSON config files. This replaces the old JSON→SSOT hot reload. Changes made via the API or GUI are therefore persisted automatically.

### Smart Snapshot Ring Buffer

The old per-tick ring buffer (up to 10,000 raw ticks per instrument) has been replaced with smart snapshots:
- Stores only `current` tick, `lookback` tick (from N seconds ago), and pre-computed `metrics` (velocity_pct, iv_delta, depth_pressure, composite_score)
- Configurable via `market.websocket.smart_buffer` in `system_configs.json`
- Dramatically reduces memory footprint during market hours

### Per-position Manual Exit

`POST /control/exit_position/{position_id}` — sets the exit trigger to `MANUAL` on one active position. The position monitor loop detects this and executes the exit gracefully on the next tick.

---

## 12. Cloud Deployment (Optional)

### 12.1 Server requirements

- Ubuntu 22.04 LTS, Mumbai region (AWS ap-south-1 / GCP asia-south1)
- 2 vCPU, 4GB RAM minimum
- 20GB storage

### 12.2 Setup on cloud VM

```bash
# Install Python
sudo apt update
sudo apt install python3.11 python3.11-venv python3-pip -y

# Clone repo
git clone <repo_url> ~/vijay_trading_setup
cd ~/vijay_trading_setup

# Setup venv
python3.11 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
playwright install chromium
playwright install-deps chromium

# Copy credentials
# (transfer credentials.json securely, e.g., via scp or secrets manager)
```

### 12.3 Running as a background service (systemd)

Create `/etc/systemd/system/vijay-trading.service`:

```ini
[Unit]
Description=Vijay Trading System
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/vijay_trading_setup
Environment=PATH=/home/ubuntu/vijay_trading_setup/venv/bin
ExecStart=/home/ubuntu/vijay_trading_setup/venv/bin/python main.py
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable vijay-trading
sudo systemctl start vijay-trading
sudo systemctl status vijay-trading

# View logs:
journalctl -u vijay-trading -f
```

### 12.4 Expose API server (optional)

If running the GUI remotely, open port 8080 in your cloud firewall/security group.

For production, proxy via nginx with HTTPS:
```nginx
server {
    listen 443 ssl;
    location /api/ {
        proxy_pass http://127.0.0.1:8080;
    }
}
```

Update `cors_origins` to include your GUI domain:
```json
{
  "api_server": {
    "cors_origins": ["https://your-gui-domain.com"]
  }
}
```

### 12.5 Connect local GUI to cloud backend

1. Start the backend on the cloud VM (API server enabled, port 8080 open)
2. Run the desktop GUI locally: `python run_gui.py`
3. On the login screen, enter `http://<cloud-ip>:8080` as the backend URL
4. Login with your `gui_auth` credentials

The GUI stores the last-used host in `GUI/gui_preferences.json` — it will auto-fill on next launch.

**CORS:** If connecting from a web-based GUI, add the frontend origin to `api_server.cors_origins` in `system_configs.json`.

---

## 13. Common Issues

### "Token expired" or "Authentication failed"

The OAuth token expires daily. The system refreshes it automatically at `auth.token_reset_time` (default 03:30 IST). If it fails:

```bash
# Delete cached token to force re-login
rm data/cache/auth_token.json
python main.py
```

If TOTP keeps failing: verify your `totp_key` is the base32 secret (not a URL, not a QR code image).

---

### "No stocks live" after startup

WebSocket connected but all stocks show LTP=0:
- Market may be closed and `ignore_market_hours=false`
- Instrument subscription failed — check `data/cache/master.json.gz` exists
- Try setting `broker.force_fetch.instruments: true` and restarting

---

### Google Sheets not updating

1. Verify `google_sheets.enabled: true` and `spreadsheet_id` is set
2. Verify the service account email has **Editor** access to the spreadsheet
3. Check for errors in the log file: `data/{date}/strategies/{id}/logs/`
4. Test the service account manually:
   ```python
   from google.oauth2.service_account import Credentials
   import json
   with open("source/credentials.json") as f:
       creds_data = json.load(f)["google_sheets"]
   creds = Credentials.from_service_account_info(creds_data)
   print("Google auth OK:", creds.service_account_email)
   ```

---

### Playwright / browser automation fails

```bash
# Reinstall browsers
playwright install chromium --force
playwright install-deps chromium

# Test playwright:
python -c "from playwright.sync_api import sync_playwright; p = sync_playwright().start(); b = p.chromium.launch(); print('OK'); b.close(); p.stop()"
```

If running on a headless server with no display:
```bash
# Install virtual display
sudo apt install xvfb -y
export DISPLAY=:99
Xvfb :99 -screen 0 1280x720x24 &
```

---

### High CPU usage

- WebSocket processor thread runs continuously — normal at 2-5% CPU
- If CPU > 30%: check ring buffer `maxlen` — reduce `market.websocket.ring_buffer_size` from 300 to 100
- If Leaderboard loop is too frequent: increase `strategy_configs.leaderboard.update_interval_ms` from 50ms to 100ms

---

### "system_status.json permission denied"

The system writes `system_status.json` to `source/`. If running as a different user or in a read-only directory:
- Ensure the process user has write access to the `source/` directory
- Or change the path via `data.paths.source` in `system_configs.json`

---

## Quick Reference — File Locations

| File | Purpose |
|------|---------|
| `source/credentials.json` | Upstox API keys + Google service account key |
| `source/system_configs.json` | Infrastructure configuration (9 sections) |
| `source/strategy_configs.json` | Strategy logic (dumped from SSOT every 60s via ssot_dump) |
| `source/system_status.json` | Runtime status (written by system) |
| `data/cache/auth_token.json` | Cached Upstox OAuth token |
| `data/cache/master.json.gz` | Cached Upstox instruments master contract |
| `data/YYYY-MM-DD/strategies/{id}/logs/` | Log files (rotating, 10MB each) |
| `data/YYYY-MM-DD/strategies/{id}/snapshots/` | Position JSON + leaderboard CSV files |
| `data/YYYY-MM-DD/strategies/{id}/session_state.json` | Session restore data |

## Quick Reference — Key Commands

```bash
# Activate venv
source venv/bin/activate

# Run system
python main.py

# Force fresh token login
rm data/cache/auth_token.json && python main.py

# Force fresh Nifty 50 + instruments fetch
# Set in system_configs.json: broker.force_fetch.nifty50=true, instruments=true

# Check API server health
curl http://localhost:8080/health

# View live logs
tail -f data/$(date +%Y-%m-%d)/strategies/*/logs/*.log

# Stop system
Ctrl+C     # triggers graceful shutdown
# or: curl -X POST http://localhost:8080/control/shutdown
```
