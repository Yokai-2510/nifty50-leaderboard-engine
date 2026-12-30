# Rank Momentum v3 — Operator User Guide

**Audience**: Traders and operators using the desktop application. This guide assumes no programming knowledge.

---

## Table of Contents

1. [System Overview](#1-system-overview)
2. [First-Time Setup](#2-first-time-setup)
3. [Login](#3-login)
4. [App Layout and Themes](#4-app-layout-and-themes)
5. [Page Reference](#5-page-reference)
   - [Dashboard](#51-dashboard)
   - [Trades](#52-trades)
   - [Analytics](#53-analytics)
   - [Reports](#54-reports)
   - [Status](#55-status)
   - [Strategy](#56-strategy)
   - [System](#57-system)
   - [Credentials](#58-credentials)
   - [Logs](#59-logs)
   - [Connections](#510-connections)
6. [Daily Workflow](#6-daily-workflow)
7. [Strategy Configuration Reference](#7-strategy-configuration-reference)
8. [Emergency Procedures](#8-emergency-procedures)
9. [Security Checklist](#9-security-checklist)
10. [Troubleshooting](#10-troubleshooting)

---

## 1. System Overview

Rank Momentum v3 is an automated options trading system for Nifty 50. It monitors rank overtakes among the top Nifty 50 stocks and enters CE/PE option positions when momentum signals are detected.

```
┌──────────────────────┐          HTTP :8080          ┌─────────────────────────┐
│  Tauri Desktop App   │  ◄─────────────────────────► │  Python Backend (EC2)   │
│  (React + TypeScript)│                               │  + Upstox WebSocket     │
└──────────────────────┘                               └─────────────────────────┘
```

**Key facts:**
- The desktop app is a **control interface only**. All trading logic runs on the EC2 server.
- The app can be closed and reopened without affecting active trades.
- Default trading mode is **PAPER** (simulated). You must explicitly switch to LIVE.
- No VPN is needed — the backend is accessible over the public internet via an Elastic IP on port 8080.

---

## 2. First-Time Setup

### 2.1 Prerequisites

Before launching the app:

- Confirm the backend service is running on EC2. SSH in and run:
  ```bash
  sudo systemctl status rankmomentum
  ```
- Note your EC2 instance's Elastic IP address.
- Confirm port 8080 is accessible from your network (check AWS Security Group inbound rules).

### 2.2 Running the App

**Production (pre-built binary):**

Navigate to the release bundle folder and run the application:
```
Frontend/Tauri/src-tauri/target/release/bundle/
```
Run the `.exe` (Windows), `.dmg` (macOS), or `.AppImage` (Linux).

**Development (from source):**
```bash
cd Frontend/Tauri
npm install
npm run tauri dev
```

### 2.3 Change Default Credentials Before First Use

The default user is `admin`. Set `GUI_PASSWORD` in the service environment. Keep the API on a private network.

1. SSH into the EC2 server
2. Set the username in `Backend/source/system_configs.json` under `gui_auth`
3. Set the password in a private service environment file outside Git
4. Restart the backend:
   ```bash
   sudo systemctl restart rankmomentum
   ```

---

## 3. Login

When the app opens, you are presented with the login screen.

| Field | Description | Example |
|-------|-------------|---------|
| Host | Backend URL including port | `http://203.0.113.42:8080` |
| Username | Set in `system_configs.json → gui_auth` | `admin` |
| Password | Set `GUI_PASSWORD` on the server | None |

- **For EC2 deployment**: Host is `http://<your-EC2-elastic-IP>:8080`
- **For local testing**: Host is `http://localhost:8080`

The app remembers the Host URL between sessions; you only need to enter it once.

**If login fails:**
- Verify the backend is running: `sudo systemctl status rankmomentum`
- Confirm the EC2 IP is correct and port 8080 is open in the AWS Security Group
- Check that username/password matches what is set in `system_configs.json`

---

## 4. App Layout and Themes

After logging in, the main navigation sidebar is shown on the left with 10 pages:

| Page | Purpose |
|------|---------|
| Dashboard | Live stats, session controls, Kill Switch |
| Trades | Active and closed positions |
| Analytics | Live overtake signal feed |
| Reports | Historical session data and downloads |
| Status | Service health and runtime info |
| Strategy | Tune strategy parameters |
| System | Infrastructure config and frontend settings |
| Credentials | Upstox API keys |
| Logs | Backend log viewer |
| Connections | Connectivity tests and scheduler controls |

### Themes

Four themes are available. Change theme via: **System page → Theme selector**

| Theme | Style | Best For |
|-------|-------|----------|
| **Obsidian** | Dark gray (default) | Low-light trading environments |
| **Arctic** | Light / white | Bright office environments |
| **Midnight** | Navy with cyan accents | Extended monitoring sessions |
| **Ember** | Warm amber / orange | Personal preference |

Theme selection is applied immediately and persists across sessions.

---

## 5. Page Reference

### 5.1 Dashboard

The main control center. Check this page first each morning.

#### Status Summary

| Indicator | What It Means |
|-----------|---------------|
| Scheduler Phase | Current lifecycle phase (see table below) |
| Services Status | Whether background services are healthy |
| Connection | Whether the app is connected to the backend |

**Scheduler phases:**

| Phase | Meaning |
|-------|---------|
| `IDLE` | System has not started today's session |
| `PHASE_1` | Pre-market checks running (auth, data fetch, connectivity) |
| `PHASE_1_DONE` | Pre-market complete — ready for trading |
| `PHASE_1_FAIL` | Pre-market failed — no trading today without manual intervention |
| `PHASE_2` | Trading session active |
| `STOPPED` | Session has been stopped |

#### PnL Summary

Displays today's realized PnL (in rupees), number of completed trades, and win rate. These reset at the start of each trading day.

#### Position Counters

- **Active positions**: currently open trades
- **Closed positions**: trades exited today

#### Control Buttons

| Button | Effect |
|--------|--------|
| **Start** | Begin the trading session (Phase 2) |
| **Stop** | Stop the session; existing positions remain open |
| **Pause** | Halt new entries; existing positions are still monitored for exits |
| **Resume** | Resume new entries after a Pause |
| **Kill Switch** | EMERGENCY — closes ALL open positions immediately, then stops the session |

> **Warning**: The Kill Switch cannot be undone. It submits market exit orders for every open position immediately. Use only when you need to exit everything right now.

---

### 5.2 Trades

Displays all position activity in two tabs.

#### Active Trades Tab

Shows all currently open positions.

| Column | Description |
|--------|-------------|
| Symbol | Underlying stock (e.g., RELIANCE) |
| Type | CE (Call) or PE (Put) |
| Strike | Option strike price |
| Entry Price | Price at which the position was entered |
| LTP | Last traded price (live, auto-updating) |
| Lots | Number of lots held |
| PnL% | Current unrealized profit/loss percentage |
| Action | **Exit** button (manual close one position), **▶** button (raw detail) |

- **Exit button**: Immediately sends a market close order for that specific position. Use to manually exit one trade without affecting others.
- **▶ button**: Opens a modal showing the full raw position JSON (useful for verification or debugging).

#### Closed Trades Tab

Shows all positions exited today and in past sessions.

| Column | Description |
|--------|-------------|
| Mode | PAPER or LIVE |
| Symbol | Underlying stock |
| Type | CE or PE |
| Strike | Strike price |
| Entry | Entry price |
| Exit | Exit price |
| PnL% | Final realized profit/loss percentage |
| Trigger | What caused the exit (SL, TARGET, TSL, TIME, EOD, MANUAL) |
| Entry Time | IST timestamp of entry |

- **▶/▼ button**: Expands a detail panel with five tabs:
  - **Position Details**: full position snapshot
  - **Entry Details**: entry order info and signal data
  - **Exit Details**: exit order info and trigger reason
  - **Stats**: holding duration, peak PnL, max drawdown
  - **Advanced**: raw JSON data

---

### 5.3 Analytics

Shows every overtake event evaluated by the strategy engine in real time. These are signal attempts — both accepted (resulting in a trade) and rejected (filtered out by entry rules).

This page is most useful for understanding why the system is or is not entering trades.

| Column | Description |
|--------|-------------|
| Timestamp | When the event was evaluated (IST) |
| Symbol | The stock involved in the overtake |
| Category | GAINER (moved up in rank) or LOSER (dropped in rank) |
| Status | PENDING, ACCEPTED, or REJECTED |
| Reject Reason | Why the signal was not acted on (if rejected) |

**Common reject reasons:**

| Reason | Cause |
|--------|-------|
| `pair_cooldown` | Same stock pair traded too recently (`pair_cooldown_seconds`) |
| `pair_flip` | A→B signal immediately after B→A (`reject_pair_flip`) |
| `premium_out_of_range` | Option LTP is outside the configured min/max bounds |
| `direction_conflict` | Overtake direction conflicts with premarket bias |
| `max_positions_reached` | Already at the maximum simultaneous positions limit |

---

### 5.4 Reports

View and download historical session data by date.

#### How to Use

1. Select a past session date from the date list on the left
2. Choose a sub-view:
   - **Positions**: all positions opened and closed on that date
   - **Trades**: detailed signal and trade records (`signals.csv` and `trades.csv`)
   - **Signals**: signal summary for the session (`signals_summary.csv`)
3. Click **Download** to save a ZIP file of all data for that date

Reports are stored on the EC2 server. Data is available for all sessions since deployment.

---

### 5.5 Status

Shows the health and runtime state of all backend services.

#### WebSocket Status

Indicates whether the live market data feed from Upstox is connected. If this shows disconnected during market hours, live prices and signals will not update until the connection is restored.

#### Service Status

| Service | Role |
|---------|------|
| Strategy | Signal detection and entry/exit logic |
| Snapshot | Pre-market data capture (09:09 IST snapshot) |
| Background | Housekeeping and order tracking |
| Schedule | Market hours gating (`trading_active` flag) |

A red or unhealthy service status requires investigation. Check the **Logs** page for errors immediately.

#### Market Hours

- `trading_active`: `true` only during market hours (09:15–15:30 IST)
- Shows the configured market open and close times

#### System

| Item | Meaning |
|------|---------|
| Uptime | How long the backend has been running |
| Last Heartbeat | Last time the backend confirmed it was alive |
| Scheduler Phase | Current daily scheduler phase (same as Dashboard) |
| Preflight Result | Outcome of Phase 1 checks (PASS or specific failure details) |
| Last Update Timestamps | When positions and status data were last refreshed |

---

### 5.6 Strategy

Edit all trading parameters from the UI — no backend restart required.

- All 7 configuration sections are exposed as form fields
- Click **Save** to write changes to the backend immediately
- Most changes take effect on the **next signal cycle** (within seconds)
- No restart needed for strategy parameter changes

> **Critical Warning**: Changing `trading_mode.mode` from `paper` to `live` will cause the system to place **real orders with real money**. Double-check all parameters — especially position sizing and stop loss levels — before making this change.

See [Section 7](#7-strategy-configuration-reference) for a full description of every parameter.

---

### 5.7 System

Edit system-level configuration (`system_configs.json`). All 10 sections are visible and editable.

| Section | Controls |
|---------|----------|
| broker | Broker API settings and timeouts |
| auth | Authentication parameters and token management |
| market | Market open/close times |
| data | Instrument data settings |
| snapshots | Snapshot timing and storage |
| display | UI display options |
| google_sheets | Google Sheets integration settings |
| services | Internal service polling intervals |
| api_server | Backend API settings (port, etc.) |
| daily_scheduler | Phase 1/2 timing and auto-continue flag |

**Frontend polling intervals** (how often the app refreshes each data type) are also configurable here. Increasing intervals reduces server load; decreasing them gives more frequent UI updates.

**Theme selection** is located on this page.

Click **Save** to apply changes. Some system changes (e.g., scheduler timing, port changes) require a backend restart to take effect.

---

### 5.8 Credentials

Edit API credentials stored in `credentials.json` on the EC2 server.

| Field | Description |
|-------|-------------|
| Upstox API Key | From the Upstox developer portal |
| Upstox API Secret | From the Upstox developer portal |
| TOTP Seed | For automated TOTP-based authentication at login |
| Redirect URI | Must exactly match the URI registered in your Upstox app |

**After changing any credential:**
1. Click **Save**
2. Restart the backend: `sudo systemctl restart rankmomentum` (or use the Restart button on the Connections page)
3. Trigger Phase 1 from **Connections → Start Day** to re-authenticate with new credentials

> **Security note**: `credentials.json` is stored only on the EC2 server. It is never transmitted to or stored by the desktop app.

---

### 5.9 Logs

View the backend's structured log output in real time without SSH access to the server.

#### Controls

| Control | Function |
|---------|----------|
| Level filter | Show only INFO, WARNING, or ERROR messages |
| Module filter | Filter by system module (e.g., STRATEGY, LEADERBOARD, AUTH, WEBSOCKET) |
| Auto-refresh toggle | Automatically tail new log lines as they arrive |

#### Reading Logs

- **INFO**: normal operational messages
- **WARNING**: non-fatal issues (e.g., a signal was rejected, a retry occurred)
- **ERROR**: failures that require attention

**Useful module filters during a trading day:**

| Module | What to look for |
|--------|-----------------|
| `AUTH` | Login success/failure, token refresh events |
| `STRATEGY` | Signal detection, entry and exit decisions |
| `LEADERBOARD` | Rank updates, overtake events |
| `WEBSOCKET` | Connection state, reconnect attempts |
| `ORDERS` | Order placement confirmations and rejections |

---

### 5.10 Connections

Manual connectivity tests, scheduler controls, and system-level operations.

#### Connectivity Tests

| Button | Tests |
|--------|-------|
| Test WebSocket | Verifies the live market data feed is reachable |
| Test Upstox API | Verifies REST API connectivity to Upstox |
| Test Auth | Verifies the current authentication token is valid |

Run these tests if the Status page shows unexpected service states or if trades are not being placed.

#### Manual Scheduler Controls

| Control | Function |
|---------|----------|
| **Start Day** | Manually trigger Phase 1 (pre-market auth and data fetch) |
| **Auto Continue** toggle | When enabled, the system automatically runs Phase 1 and Phase 2 every trading day without any manual intervention. Disable to run days manually. |

Use **Start Day** if the backend was restarted after 08:00 IST and Phase 1 did not run automatically.

#### Connection Status Summary

Shows the current backend connection state, service reachability, and last successful poll timestamp.

---

## 6. Daily Workflow

### 6.1 Normal Trading Day (Fully Automatic)

When `daily_scheduler.enabled = true` and `auto_continue_daily = true`, the system manages itself. Your operator checklist:

| Time (IST) | Action |
|------------|--------|
| 07:50 | Confirm backend is running: `sudo systemctl status rankmomentum` |
| 08:00 | Phase 1 triggers automatically (auth, instrument fetch, connectivity) |
| 08:05 | Open the Tauri app and log in |
| 08:10 | Go to **Dashboard** — confirm `PHASE_1_DONE` or wait for it to appear |
| 08:45 | Phase 2 starts automatically; trading session begins |
| 09:15 | Trading begins automatically at market open |
| Throughout | Monitor **Dashboard** and **Trades** page |
| 15:28 | System squares off all positions automatically |
| 15:30 | Session ends |

You do not need to press any buttons on a normal day. The system is fully automated from Phase 1 through EOD square-off.

### 6.2 Manual Start (Backend Restarted Mid-Day)

If the backend was restarted after 08:00 IST and Phase 1 did not run automatically:

1. Open the app and log in
2. Navigate to the **Connections** page
3. Click **Start Day** to trigger Phase 1
4. Wait 2–3 minutes for Phase 1 to complete
5. Go to **Dashboard** — confirm scheduler phase shows `PHASE_1_DONE`
6. If it is past 08:45 and you are ready to trade, click **Start** on the Dashboard

### 6.3 Monitoring During the Day

**Recommended monitoring routine (every 30 minutes):**

1. **Dashboard**: check PnL summary, active position count, scheduler phase
2. **Trades (Active)**: verify open positions are behaving as expected
3. **Status**: confirm all services are green and WebSocket is connected
4. **Logs**: scan for WARNING or ERROR level messages

### 6.4 Changing Strategy Settings Mid-Day

You can adjust parameters while the system is running:

1. Go to **Strategy** page
2. Modify the desired parameter(s)
3. Click **Save**
4. Changes take effect on the next signal cycle (no restart needed)

**Commonly adjusted mid-day:**

| Parameter | Reason to Adjust |
|-----------|-----------------|
| `exit_conditions.stop_loss.percentage` | Tighten if market is unusually volatile |
| `positions.max_positions` | Reduce if you want to limit exposure |
| `entry_filters.premium.min_ltp` / `max_ltp` | Adjust if option prices have moved outside the usual range |

### 6.5 End of Day

- At 15:28, the system automatically closes all open positions (`eod_exit.square_off_time`)
- Review final PnL on the **Dashboard**
- Download session data from the **Reports** page for your records
- No manual shutdown is required — the backend continues running for the next day

---

## 7. Strategy Configuration Reference

All settings below are accessible via the **Strategy** page. Click **Save** after making changes.

### 7.1 trading_mode

| Parameter | Values | Description |
|-----------|--------|-------------|
| `mode` | `paper` / `live` | `paper` = simulated trades, no real orders sent. `live` = real money, real orders. |

> Always confirm the mode shown on the Strategy page before market open.

### 7.2 entry_filters

| Parameter | Description |
|-----------|-------------|
| `bootstrap_orders.enabled` | If `true`, the system enters a trade at 09:15 open without waiting for an overtake signal |
| `change_pct_threshold.mode` | `auto_premarket`: reads the 09:09 snapshot dynamically. `custom`: uses a fixed threshold you set |
| `discard_overtakes.reject_pair_flip` | If `true`, blocks an A→B signal immediately after B→A was traded |
| `discard_overtakes.pair_cooldown_seconds` | Minimum seconds between signals involving the same stock pair |
| `premium.min_ltp` | Reject options with LTP below this value (avoid cheap options with poor fill quality) |
| `premium.max_ltp` | Reject options with LTP above this value (avoid expensive options that consume too much capital) |

### 7.3 direction_prediction

| Parameter | Description |
|-----------|-------------|
| `mode` | `basic`: gainer → CE, loser → PE always. `post_settlement_bias`: reads premarket snapshot to determine directional bias |
| `reject_on_conflict` | If `true` and the bias conflicts with the overtake direction, the signal is rejected |
| `allow_neutral` | If the premarket bias is neutral (no clear direction), fall back to `basic` mode |

### 7.4 exit_conditions

| Parameter | Description | Example |
|-----------|-------------|---------|
| `stop_loss.percentage` | Exit if PnL falls below this percentage | `-8.0` (exit at −8%) |
| `target.percentage` | Exit when PnL reaches this percentage | `15.0` (exit at +15%) |
| `trailing_stop.activation_pct` | Arm trailing stop loss after the position gains this much | `8.0` |
| `trailing_stop.trail_distance_pct` | Trail below the peak gain by this percentage | `4.0` |
| `time_exit.holding_seconds` | Force exit after this many seconds regardless of PnL | `120` (2 minutes) |
| `eod_exit.square_off_time` | Force close all positions at this time | `15:28:00` |

**Trailing stop logic**: Once a position gains `activation_pct`, a trailing stop is armed. If the price then pulls back by `trail_distance_pct` from the peak, the position is closed to protect gains.

### 7.5 positions

| Parameter | Description |
|-----------|-------------|
| `max_positions` | Maximum number of simultaneously open positions. New signals are rejected when this limit is reached. |
| `position_size_lots` | Number of lots per trade entry. |

---

## 8. Emergency Procedures

### 8.1 Stop All Trading and Exit Everything Immediately

**When to use**: Unexpected news event, runaway loss, broker connectivity issue, or any situation where you need to be flat immediately.

1. Go to **Dashboard**
2. Click **Kill Switch**
3. Confirm the action when prompted
4. Verify the active positions counter drops to 0

The Kill Switch submits market exit orders for every open position and then stops the session. No new entries will be made afterward.

### 8.2 Stop New Entries Only (Keep Monitoring Existing Positions)

**When to use**: You want to let existing positions run to their natural exits (stop loss / target / time) but do not want any new signals acted on.

1. Go to **Dashboard**
2. Click **Pause**
3. Existing positions continue to be monitored and exited by the strategy rules
4. Click **Resume** when you want entries to restart

### 8.3 Exit One Specific Position

1. Go to **Trades** page → **Active Trades** tab
2. Find the position in the table
3. Click **Exit** in the Action column for that row
4. Confirm when prompted

The position is closed at market price. Other positions are unaffected.

### 8.4 Backend Not Responding

**Symptoms**: Dashboard shows connection error, services show as unhealthy, data is not updating.

1. Check if the EC2 instance is reachable (ping `<EC2-IP>` or open AWS Console)
2. SSH into EC2 and check the service:
   ```bash
   sudo systemctl status rankmomentum
   ```
3. View recent backend logs:
   ```bash
   sudo journalctl -u rankmomentum -n 100 --no-pager
   ```
4. Restart the service if needed:
   ```bash
   sudo systemctl restart rankmomentum
   ```
5. After restart, trigger Phase 1 manually via **Connections → Start Day**

> **Important**: Restarting the backend does NOT close any positions already placed at the broker. Open positions at Upstox remain open. After restart, the system will re-sync positions from the broker.

### 8.5 WebSocket Disconnected During Market Hours

**Symptoms**: Status page shows WebSocket disconnected; LTPs stop updating on the Trades page.

1. Go to **Connections** page → click **Test WebSocket**
2. If the test fails, the Upstox WebSocket endpoint may be temporarily unavailable
3. The backend attempts automatic reconnection — check the **Logs** page (filter by WEBSOCKET) for reconnect activity
4. If disconnection persists for more than 5 minutes, consider clicking **Pause** on the Dashboard to stop new entries until connectivity is confirmed restored

### 8.6 Phase 1 Failed (PHASE_1_FAIL)

**Symptoms**: Dashboard shows `PHASE_1_FAIL`. No trading will occur until this is resolved.

1. Go to **Status** page — check the Preflight Result field for the specific failure reason
2. Go to **Logs** page, filter by `AUTH` module, look for authentication errors
3. **Common causes and fixes:**

| Cause | Fix |
|-------|-----|
| Upstox token expired or invalid | Check Credentials page; verify TOTP seed is correct; save and retry |
| Redirect URI mismatch | Ensure Credentials page URI exactly matches Upstox developer portal |
| Network issue at 08:00 | Simply retry Phase 1 from Connections → Start Day |
| Instrument data fetch failed | Retry Phase 1; may be a transient Upstox API issue |

4. After resolving the cause, trigger Phase 1 again from **Connections → Start Day**
5. Once `PHASE_1_DONE` appears on the Dashboard, the system is ready to trade

---

## 9. Security Checklist

Before going live with real money, confirm every item in this checklist:

| Item | How to Verify |
|------|---------------|
| GUI password configured | Verify that an incorrect password fails |
| Port 8080 restricted to your IP | AWS Console → Security Group → Inbound Rules — no `0.0.0.0/0` on port 8080 |
| Trading mode is `paper` initially | Strategy page → `trading_mode.mode` shows `paper` |
| `credentials.json` not in Git history | Run: `git log --all --full-history -- Backend/source/credentials.json` (should be empty) |
| SSH not open to the world | AWS Console → Security Group → SSH (port 22) should not have source `0.0.0.0/0` |

**Steps before switching from paper to live:**

1. Run at least one full paper trading day to verify signal quality and exit behavior
2. Set conservative initial limits: `max_positions = 1`, `position_size_lots = 1`
3. Change `mode` to `live` on the Strategy page
4. Click **Save**
5. Monitor the **Trades** page closely for the first few live trades
6. Gradually increase position sizing once you are confident the system is behaving correctly

---

## 10. Troubleshooting

### App Cannot Connect to Backend

| Symptom | Likely Cause | Fix |
|---------|-------------|-----|
| "Connection refused" on login | Backend service not running | `sudo systemctl restart rankmomentum` |
| Timeout on login | EC2 Security Group blocking your IP on port 8080 | Add your IP to the Security Group inbound rule for port 8080 |
| Login succeeds but pages show no data | Services crashing after startup | Check Logs page for ERROR messages |

### Trades Not Being Entered

| Symptom | Likely Cause | Fix |
|---------|-------------|-----|
| Analytics shows all REJECTED | Entry filters too strict | Check reject reason; adjust premium range or cooldown settings |
| Analytics shows no events at all | WebSocket disconnected, no live data | Check Status page WebSocket status; see Section 8.5 |
| Dashboard phase shows IDLE | Phase 1 has not run | Trigger Start Day from Connections page |
| Dashboard phase shows PHASE_1_FAIL | Pre-market checks failed | See Section 8.6 |
| Dashboard shows PAUSED | Entries paused intentionally or accidentally | Click Resume on Dashboard |

### Positions Not Exiting as Expected

| Symptom | Check |
|---------|-------|
| Position held longer than `time_exit.holding_seconds` | Verify the `holding_seconds` setting on Strategy page |
| Position not closing at EOD | Check `eod_exit.square_off_time` is set before 15:30 |
| Stop loss not triggering | Confirm WebSocket is connected (LTP must be updating for SL checks to work) |

### Authentication Errors in Logs

1. Go to **Credentials** page — verify API key, secret, and TOTP seed are all correct
2. Confirm the redirect URI is an exact match to what is registered in the Upstox developer portal
3. Click **Save**
4. Restart the backend: `sudo systemctl restart rankmomentum` (or Restart button on Connections page)
5. Trigger Phase 1 from **Connections → Start Day**

### Data Updating Too Slowly

1. Go to **System** page — review frontend polling interval settings
2. Decrease polling intervals for faster updates (increases server load slightly)
3. Check EC2 instance CPU utilization in AWS Console — sustained high CPU may require upgrading the instance type
	
---

*Guide version: Rank Momentum v3 | Last updated: March 2026*
