# Complete Setup Guide

## Rank Momentum v2 — From Zero to Production

This guide covers **everything** — account creation, local dev setup, cloud deployment, frontend build, and all configurations required to go from a blank machine to a fully operational trading system.

**Last Updated:** 2026-03-06

---

## Table of Contents

1. [Architecture Overview](#1-architecture-overview)
2. [Account Setup: Upstox](#2-account-setup-upstox)
3. [Account Setup: Google Sheets](#3-account-setup-google-sheets)
4. [Account Setup: GitHub (Private Repo)](#4-account-setup-github-private-repo)
5. [Account Setup: AWS](#5-account-setup-aws)
6. [Local Dev Setup (Windows)](#6-local-dev-setup-windows)
7. [Tauri Frontend Setup (Windows)](#7-tauri-frontend-setup-windows)
8. [Build Tauri Desktop App (EXE/MSI)](#8-build-tauri-desktop-app-exemsi)
9. [AWS EC2 Setup (Cloud Backend)](#9-aws-ec2-setup-cloud-backend)
10. [EC2 Server Provisioning](#10-ec2-server-provisioning)
11. [Deploy Backend to EC2](#11-deploy-backend-to-ec2)
12. [Credentials Setup on EC2](#12-credentials-setup-on-ec2)
13. [Backend Configuration](#13-backend-configuration)
14. [Start Backend](#14-start-backend)
15. [Frontend Connection](#15-frontend-connection)
16. [Production: Always-On Backend (systemd)](#16-production-always-on-backend-systemd)
17. [Security: Restricting API Access](#17-security-restricting-api-access)
18. [Verification Checklist](#18-verification-checklist)
19. [Troubleshooting](#19-troubleshooting)
20. [Backend Update Workflow](#20-backend-update-workflow)

---

## 1. Architecture Overview

```
+---------------------+          HTTP :8080          +---------------------+
|   Windows PC        | <------------------------->  |   AWS EC2 (Ubuntu)  |
|                     |                              |                     |
|  Tauri Desktop App  |                              |  Python Backend     |
|  (React + Rust)     |                              |  (trading_automation|
|                     |                              |   _service.py)      |
+---------------------+                              +---------------------+
                                                              |
                                                     Upstox WebSocket + REST
                                                     Google Sheets API
```

- **Backend** runs on EC2 (Ubuntu). Always-on process with auto-restart.
- **Frontend** runs on your Windows PC as a native desktop app.
- **Connection**: Frontend connects to `http://<elastic-ip>:8080`.

---

## 2. Account Setup: Upstox

### 2.1 Create Upstox Account

1. Go to [upstox.com](https://upstox.com) and complete KYC
2. Fund your account (minimum depends on margin requirements)
3. Enable F&O segment (required for options trading)

### 2.2 Create Upstox API App

1. Go to [Upstox Developer Portal](https://account.upstox.com/developer/apps)
2. Click **New App**
3. Fill in:
   - **App Name**: `Rank Momentum`
   - **Redirect URL**: `https://127.0.0.1:5000/callback` (or any URL — we use Playwright, not manual redirect)
   - **Description**: Trading automation
4. After creation, note down:
   - **API Key** (also called Client ID)
   - **API Secret**
5. These go into `credentials.json`

### 2.3 Get TOTP Seed

The system uses TOTP (Time-based One-Time Password) for automated 2FA login.

1. In Upstox app or web: Go to **Settings** -> **Security** -> **2-Factor Authentication**
2. When setting up TOTP, the app shows a QR code. Instead of scanning it, look for the **"Can't scan?"** or **"Setup key"** link
3. Copy the **TOTP secret key** (a base32 string like `JBSWY3DPEHPK3PXP`)
4. This goes into `credentials.json` as `totp_key`

**If TOTP is already set up** and you don't have the seed:
- Disable 2FA in Upstox settings
- Re-enable it and capture the seed this time

### 2.4 credentials.json — Upstox Section

```json
{
  "upstox": {
    "api_key": "your-api-key-here",
    "api_secret": "your-api-secret-here",
    "redirect_uri": "https://127.0.0.1:5000/callback",
    "totp_key": "your-totp-seed-here"
  }
}
```

---

## 3. Account Setup: Google Sheets

### 3.1 Create Google Cloud Project

1. Go to [Google Cloud Console](https://console.cloud.google.com/)
2. Click **Select a Project** -> **New Project**
3. Name: `Rank Momentum`
4. Click **Create**

### 3.2 Enable APIs

1. In your project, go to **APIs & Services** -> **Library**
2. Search and enable:
   - **Google Sheets API**
   - **Google Drive API**

### 3.3 Create Service Account

1. Go to **APIs & Services** -> **Credentials**
2. Click **Create Credentials** -> **Service Account**
3. Name: `rank-momentum-sheets`
4. Click **Create and Continue**
5. Role: skip (no role needed)
6. Click **Done**

### 3.4 Create Service Account Key

1. Click on the newly created service account
2. Go to **Keys** tab
3. Click **Add Key** -> **Create New Key** -> **JSON**
4. Download the JSON file

### 3.5 Share Spreadsheet with Service Account

1. Open the downloaded JSON key — find `client_email` (looks like `rank-momentum-sheets@project.iam.gserviceaccount.com`)
2. Create a new Google Spreadsheet (or use existing)
3. Click **Share** -> paste the `client_email` -> give **Editor** access
4. Note the **Spreadsheet ID** from the URL: `https://docs.google.com/spreadsheets/d/<SPREADSHEET_ID>/edit`

### 3.6 credentials.json — Google Sheets Section

The entire downloaded JSON key goes into `credentials.json`:

```json
{
  "upstox": { ... },
  "gsheets": {
    "type": "service_account",
    "project_id": "your-project-id",
    "private_key_id": "abc123...",
    "private_key": "-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----\n",
    "client_email": "rank-momentum-sheets@your-project.iam.gserviceaccount.com",
    "client_id": "123456789",
    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
    "token_uri": "https://oauth2.googleapis.com/token",
    "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
    "client_x509_cert_url": "https://www.googleapis.com/robot/v1/metadata/x509/..."
  }
}
```

### 3.7 Update system_configs.json

Set the spreadsheet ID in `system_configs.json`:

```json
{
  "google_sheets": {
    "enabled": true,
    "spreadsheet_id": "<your-spreadsheet-id>",
    "spreadsheet_name": "Rank Momentum Paper Trade"
  }
}
```

---

## 4. Account Setup: GitHub (Private Repo)

### 4.1 Make Repo Private

1. Go to your repo on GitHub
2. Settings -> General -> Danger Zone -> **Change repository visibility** -> Private

### 4.2 SSH Deploy Key for EC2 (read-only access)

This allows your EC2 server to pull code without a personal access token.

**On EC2** (do this after setting up the server — see Section 10):

```bash
ssh-keygen -t ed25519 -C "ec2-rank-momentum" -f ~/.ssh/id_ed25519 -N ""
cat ~/.ssh/id_ed25519.pub
```

**On GitHub:**
1. Repo -> Settings -> Deploy keys -> Add deploy key
2. Title: `ec2-backend-readonly`
3. Key: paste the public key from above
4. Leave "Allow write access" **unchecked**
5. Click Add key

**On EC2:**
```bash
ssh-keyscan github.com >> ~/.ssh/known_hosts
```

### 4.3 Alternative: HTTPS + PAT

If you prefer HTTPS over SSH:

1. GitHub -> Settings -> Developer settings -> Personal access tokens -> Fine-grained tokens
2. Create token with:
   - Repository access: select your repo
   - Permissions: Contents (read-only)
3. Use the token as password when git prompts

```bash
git config --global credential.helper store
# Credentials saved after first use
```

---

## 5. Account Setup: AWS

### 5.1 Create AWS Account

1. Go to [aws.amazon.com](https://aws.amazon.com/) -> Create an AWS Account
2. Complete identity verification and payment method
3. Select **Basic Support** (free)

### 5.2 Recommended Region

Use **Asia Pacific (Mumbai) — ap-south-1** for lowest latency to NSE/Upstox servers.

---

## 6. Local Dev Setup (Windows)

### 6.1 Install Python 3.11+

1. Download from [python.org](https://www.python.org/downloads/)
2. During install: check **"Add Python to PATH"**
3. Verify: `python --version`

### 6.2 Install Git

1. Download from [git-scm.com](https://git-scm.com/download/win)
2. Default settings are fine
3. Verify: `git --version`

### 6.3 Clone the Repo

```bash
git clone https://github.com/Yokai-2510/rank_mementum_setup_vijay.git
cd rank_mementum_setup_vijay
```

### 6.4 Install Python Dependencies

```bash
pip install -r Docs/requirements.txt
```

### 6.5 Install Playwright (for local testing)

```bash
pip install playwright
python -m playwright install chromium
```

### 6.6 Create credentials.json

Create `Backend/source/credentials.json` with your Upstox and GSheets credentials (see sections 2 and 3).

### 6.7 Run Backend Locally (for testing)

```bash
python Backend/trading_automation_service.py
```

Or dev mode (single-shot, no crash recovery):
```bash
python Backend/services/orchestrator.py
```

---

## 7. Tauri Frontend Setup (Windows)

The Tauri frontend requires Node.js, Rust, and C++ build tools.

### 7.1 Install Node.js 20 LTS

```powershell
# Using winget
winget install OpenJS.NodeJS.LTS

# Or download from https://nodejs.org/
```

Verify:
```powershell
node --version    # v20.x.x
npm --version     # 10.x.x
```

### 7.2 Install Rust Toolchain

1. Download `rustup-init.exe` from [rustup.rs](https://rustup.rs/)
   - A copy is available at `Backend/source/rustup-init.exe`
2. Run it and select **default** installation (stable toolchain)
3. Restart your terminal after installation

Verify:
```powershell
rustc --version    # rustc 1.7x.x
cargo --version    # cargo 1.7x.x
```

### 7.3 Install Microsoft C++ Build Tools

Tauri requires C++ compilation tools for the Rust native shell.

1. Download [Visual Studio Build Tools](https://visualstudio.microsoft.com/visual-cpp-build-tools/)
2. Run the installer
3. In the workload selector, check: **"Desktop development with C++"**
4. Click Install (downloads ~2-3 GB)

### 7.4 Verify WebView2 Runtime

WebView2 is usually pre-installed on Windows 10/11. If not:
- Download from [Microsoft WebView2](https://developer.microsoft.com/en-us/microsoft-edge/webview2/)
- Install the "Evergreen Bootstrapper"

### 7.5 Install Tauri Project Dependencies

```bash
cd Frontend/Tauri
npm install
```

### 7.6 Run in Development Mode

```bash
cd Frontend/Tauri
npm run tauri dev
```

This launches:
- **Vite dev server** at `http://localhost:1420` (hot reload)
- **Native Tauri window** that loads the dev server

Changes to React code auto-refresh. Changes to Rust code require a rebuild.

### 7.7 Web-Only Development (No Rust Required)

If you only want to work on the React UI without the native shell:

```bash
cd Frontend/Tauri
npm run dev
# Opens http://localhost:1420 in your browser
```

This is faster for UI development — no Rust compilation needed.

---

## 8. Build Tauri Desktop App (EXE/MSI)

### 8.1 Build Command

```bash
cd Frontend/Tauri
npm run tauri build
```

Build time: ~2-5 minutes on first build (Rust compilation).

### 8.2 Build Output

Output directory: `Frontend/Tauri/src-tauri/target/release/bundle/`

```
bundle/
  msi/
    Rank Momentum Desktop_0.1.0_x64_en-US.msi    # MSI installer
  nsis/
    Rank Momentum Desktop_0.1.0_x64-setup.exe     # NSIS EXE installer
```

### 8.3 Which to Distribute?

**Recommended: NSIS installer (.exe)**
- Familiar double-click install for Windows users
- Includes uninstaller
- Smaller download than MSI
- Auto-installs WebView2 if missing

**Alternative: MSI installer (.msi)**
- For enterprise/IT-managed deployments
- Can be deployed via Group Policy

### 8.4 Running the Installed App

After installation, the app appears as **"Rank Momentum Desktop"** in the Start Menu.

On first launch:
1. Enter **Backend URL**: `http://<elastic-ip>:8080`
2. Enter **Username**: `admin`
3. Enter **Password**: `trading123`
4. Click Login

---

## 9. AWS EC2 Setup (Cloud Backend)

### 9.1 Launch EC2 Instance

1. Log into [AWS Console](https://console.aws.amazon.com/) -> EC2
2. Click **Launch Instance**
3. Configure:

| Setting       | Value                                                    |
| ------------- | -------------------------------------------------------- |
| Name          | `rank-momentum-backend`                                  |
| AMI           | Ubuntu 24.04 LTS (or latest Ubuntu LTS)                  |
| Instance type | `t3.small` (2 vCPU, 2 GB RAM — minimum recommended)      |
| Key pair      | Create new -> name: `ubuntu-key` -> Download `.pem` file |
| Storage       | 20 GB gp3 (minimum)                                      |
| Region        | ap-south-1 (Mumbai)                                      |

4. Click **Launch Instance**

### 9.2 Allocate Elastic IP

An Elastic IP gives your server a stable public IP that doesn't change on restart.

1. EC2 -> **Elastic IPs** (left sidebar) -> **Allocate Elastic IP address**
2. Click **Allocate**
3. Select the new IP -> **Actions** -> **Associate Elastic IP address**
4. Resource type: Instance -> Select your EC2 instance -> **Associate**

**Your backend URL is now stable: `http://<elastic-ip>:8080`**

### 9.3 Configure Security Group

The security group controls which traffic can reach your server.

1. EC2 -> Instances -> Click your instance -> **Security** tab -> Click the security group link
2. **Edit inbound rules** -> Add:

| Type | Protocol | Port | Source | Purpose |
|------|----------|------|--------|---------|
| SSH | TCP | 22 | My IP | SSH access |
| Custom TCP | TCP | 8080 | My IP | Backend API (from your PC) |

**Important:**
- **Never** set source to `0.0.0.0/0` for port 8080 (exposes your trading system to the entire internet)
- If your home IP changes, update the security group rule

### 9.4 Save the PEM Key

Store `ubuntu-key.pem` securely:
- Recommended location: `Backend/source/ubuntu-key.pem` (git-ignored)
- On Windows, fix permissions (see Section 6 of Developer Reference)

---

## 10. EC2 Server Provisioning

### 10.1 Connect via SSH

```powershell
$KEY = "E:\Projects\Vijay_trading_setup\Backend\source\ubuntu-key.pem"
& "$env:WINDIR\System32\OpenSSH\ssh.exe" -i $KEY ubuntu@<elastic-ip>
```

### 10.2 Update System

```bash
sudo apt update && sudo apt -y upgrade
```

### 10.3 Install Required Packages

```bash
sudo apt -y install git python3 python3-pip curl
```

### 10.4 Install Playwright (for automated 2FA login)

```bash
python3 -m pip install --user --break-system-packages playwright
python3 -m playwright install chromium
# Install system dependencies for headless Chromium
python3 -m playwright install-deps chromium
```

### 10.5 Set Timezone to IST

```bash
sudo timedatectl set-timezone Asia/Kolkata
timedatectl
# Should show: Time zone: Asia/Kolkata (IST, +0530)
```

---

## 11. Deploy Backend to EC2

### 11.1 Setup Git and Clone (Private Repo with SSH Key)

```bash
# Generate SSH key for GitHub
ssh-keygen -t ed25519 -C "ec2-rank-momentum" -f ~/.ssh/id_ed25519 -N ""
cat ~/.ssh/id_ed25519.pub
# Copy the output -> add as Deploy Key in GitHub repo settings (read-only)

# Pin GitHub host key
ssh-keyscan github.com >> ~/.ssh/known_hosts

# Clone with sparse checkout (backend + docs only)
mkdir -p ~/trade_backend
cd ~/trade_backend
git init
git remote add origin git@github.com:Yokai-2510/rank_mementum_setup_vijay.git
git sparse-checkout init --cone
git sparse-checkout set Backend Docs
git pull origin main
```

### 11.2 Install Python Dependencies

```bash
cd ~/trade_backend
python3 -m pip install --user --break-system-packages -r Docs/requirements.txt
```

### 11.3 Verify

```bash
python3 -m py_compile Backend/trading_automation_service.py
echo "Compilation OK"
```

---

## 12. Credentials Setup on EC2

### 12.1 Create credentials.json

```bash
nano ~/trade_backend/Backend/source/credentials.json
```

Paste the full JSON (see sections 2.4 and 3.6 for structure):

```json
{
  "upstox": {
    "api_key": "your-api-key",
    "api_secret": "your-api-secret",
    "redirect_uri": "https://127.0.0.1:5000/callback",
    "totp_key": "your-totp-seed"
  },
  "gsheets": {
    "type": "service_account",
    "project_id": "...",
    "private_key_id": "...",
    "private_key": "-----BEGIN PRIVATE KEY-----\n...\n-----END PRIVATE KEY-----\n",
    "client_email": "...@...iam.gserviceaccount.com",
    "client_id": "...",
    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
    "token_uri": "https://oauth2.googleapis.com/token",
    "auth_provider_x509_cert_url": "https://www.googleapis.com/oauth2/v1/certs",
    "client_x509_cert_url": "..."
  }
}
```

Save: `Ctrl+O`, Enter, `Ctrl+X`

### 12.2 Secure the File

```bash
chmod 600 ~/trade_backend/Backend/source/credentials.json
```

### 12.3 Verify credentials.json is git-ignored

```bash
cd ~/trade_backend
cat .gitignore | grep credentials
# Should show a line matching credentials.json
```

---

## 13. Backend Configuration

### 13.1 Required Settings for EC2

Edit `Backend/source/system_configs.json`:

```bash
nano ~/trade_backend/Backend/source/system_configs.json
```

Ensure these values:

```json
{
  "auth": {
    "headless": true
  },
  "market": {
    "ignore_market_hours": false,
    "market_calendar": {
      "enabled": true,
      "use_api_timings": true
    }
  },
  "api_server": {
    "enabled": true,
    "host": "0.0.0.0",
    "port": 8080
  },
  "daily_scheduler": {
    "enabled": true,
    "premarket_check_time": "08:00:00",
    "trading_start_offset_minutes": 30,
    "auto_continue_daily": true,
    "use_manual_timings": false
  }
}
```

Key settings explained:

| Setting | Value | Why |
|---------|-------|-----|
| `auth.headless` | `true` | EC2 has no display — Playwright must run headless |
| `market.ignore_market_hours` | `false` | Production: respect actual market hours |
| `market_calendar.enabled` | `true` | Check holidays/timings via Upstox API |
| `market_calendar.use_api_timings` | `true` | Use live market times instead of hardcoded |
| `api_server.enabled` | `true` | Required for frontend connection |
| `api_server.host` | `"0.0.0.0"` | Listen on all interfaces (needed for external access) |
| `api_server.port` | `8080` | Must match security group rule |
| `daily_scheduler.enabled` | `true` | Enable the 2-phase daily lifecycle (Phase 1 at 08:00, Phase 2 before market open) |
| `daily_scheduler.auto_continue_daily` | `true` | Repeat the daily cycle automatically each trading day |
| `daily_scheduler.premarket_check_time` | `"08:00:00"` | When to run Phase 1 (auth, fetch instruments, connectivity checks) |
| `daily_scheduler.trading_start_offset_minutes` | `30` | Start Phase 2 this many minutes before market open |

### 13.2 Change GUI Password

In `system_configs.json`, update:

```json
{
  "gui_auth": {
    "username": "admin",
    "password": "your-strong-password-here"
  }
}
```

### 13.3 Google Sheets Spreadsheet ID

```json
{
  "google_sheets": {
    "enabled": true,
    "spreadsheet_id": "your-spreadsheet-id-from-url"
  }
}
```

---

## 14. Start Backend

### 14.1 First Run (Foreground)

```bash
cd ~/trade_backend
python3 Backend/trading_automation_service.py
```

Expected output:
```
============================================================
  RANK MOMENTUM -- HFT v2
============================================================
[API] Started on 0.0.0.0:8080
[AUTH] Performing fresh authentication
[AUTH] Authentication successful
[CAL] Market Calendar: TRADING_DAY | NFO session 09:15:00 - 15:30:00
...
[SYS] Preflight 8/8 -- OK Market data | OK Nifty index | ...
[SYS] Strategy started -- Leaderboard + SignalGen + 10x PosEval | Mode: PAPER
[SYS] READY -- all services running | Ctrl+C to exit
```

Stop with `Ctrl+C`.

### 14.2 Background Run

```bash
cd ~/trade_backend
nohup python3 Backend/trading_automation_service.py > backend.out 2>&1 &
tail -f backend.out
```

---

## 15. Frontend Connection

### 15.1 From Tauri Desktop App

1. Launch **Rank Momentum Desktop**
2. Backend URL: `http://<elastic-ip>:8080`
3. Username: `admin`
4. Password: (from `gui_auth` in system_configs.json)
5. Click Login

### 15.2 Health Check from Browser

Open in browser: `http://<elastic-ip>:8080/health`

Expected:
```json
{
  "status": "ok",
  "is_running": true,
  "instance_id": "local",
  "timestamp": "2026-03-06T10:30:00"
}
```

### 15.3 Health Check from PowerShell

```powershell
curl http://<elastic-ip>:8080/health
curl http://<elastic-ip>:8080/status
```

---

## 16. Production: Always-On Backend (systemd)

With the daily scheduler enabled, the backend runs **24/7**. It handles all timing internally:
- Phase 1 at 08:00 IST (auth, data fetches, connectivity checks)
- Phase 2 at ~08:45 IST (full trading session)
- Sleeps overnight and repeats the next trading day

No systemd timer is needed — just an always-on service.

### 16.1 Create Service File

```bash
sudo nano /etc/systemd/system/rank-momentum.service
```

Paste:

```ini
[Unit]
Description=Rank Momentum Trading Backend (always-on with daily scheduler)
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/trade_backend
ExecStart=/usr/bin/python3 /home/ubuntu/trade_backend/Backend/trading_automation_service.py
Restart=always
RestartSec=10
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

Key difference from a timer-based setup: `Restart=always` keeps the process alive 24/7. The daily scheduler inside the Python process manages the trading lifecycle.

### 16.2 Enable and Start

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now rank-momentum.service

# Verify
sudo systemctl status rank-momentum.service --no-pager
```

### 16.3 Manual Start/Stop

```bash
sudo systemctl start rank-momentum.service
sudo systemctl stop rank-momentum.service
sudo systemctl restart rank-momentum.service
sudo systemctl status rank-momentum.service --no-pager
```

### 16.4 View Logs

```bash
sudo journalctl -u rank-momentum.service -f          # Follow live
sudo journalctl -u rank-momentum.service -n 200       # Last 200 lines
```

---

## 17. Security: Restricting API Access

Your backend exposes port 8080 with the trading API. Secure it properly.

### 17.1 AWS Security Group (Primary Method)

In the EC2 security group, restrict port 8080 to **your IP only**:

| Type | Port | Source | Purpose |
|------|------|--------|---------|
| Custom TCP | 8080 | `<your-home-ip>/32` | Backend API |
| SSH | 22 | `<your-home-ip>/32` | Server access |

If your home IP changes (dynamic ISP), update the security group rule. You can find your current IP at [checkip.amazonaws.com](https://checkip.amazonaws.com/).

### 17.2 GUI Authentication

The backend requires login credentials (set in `system_configs.json` -> `gui_auth`). Change the default password before deploying:

```json
{
  "gui_auth": {
    "username": "admin",
    "password": "your-strong-password-here"
  }
}
```

### 17.3 Frontend Connection

The Tauri desktop app connects directly to `http://<elastic-ip>:8080`. No VPN or tunneling is needed — the security group + GUI auth provide the access control.

---

## 18. Verification Checklist

After completing setup, verify each component:

- [ ] **Upstox API**: `curl http://<ip>:8080/test/connectivity` shows `upstox: true`
- [ ] **Google Sheets**: same endpoint shows `google_sheets: true`
- [ ] **Backend Running**: `curl http://<ip>:8080/health` returns `is_running: true`
- [ ] **Frontend Connects**: Tauri app shows Dashboard after login
- [ ] **WebSocket Active**: Status page shows `websocket_io` heartbeat < 60s old
- [ ] **Paper Mode**: Strategy page shows mode: `paper`
- [ ] **Positions**: Trades page loads (empty is fine before market open)
- [ ] **Logs**: Logs page shows log files and content
- [ ] **systemd Timer**: `sudo systemctl list-timers | grep rank-momentum` shows next trigger
- [ ] **credentials.json secure**: `ls -la Backend/source/credentials.json` shows `-rw-------`
- [ ] **credentials.json git-ignored**: `git check-ignore Backend/source/credentials.json` outputs the path

---

## 19. Troubleshooting

### 19.1 `BrowserType.launch: Missing X server or $DISPLAY`

**Cause:** Playwright running in headed mode on headless server.
**Fix:** Set `auth.headless = true` in `system_configs.json`.

### 19.2 Backend starts but frontend can't connect

**Check 1:** Security group has port 8080 open for your IP.
```bash
ss -ltnp | grep 8080   # Must show LISTEN
```

**Check 2:** `api_server.enabled = true` and `host = "0.0.0.0"` in config.

**Check 3:** Elastic IP is associated with the instance.

### 19.3 `ModuleNotFoundError`

**Fix:** Install dependencies.
```bash
python3 -m pip install --user --break-system-packages -r Docs/requirements.txt
```

### 19.4 Authentication fails on EC2

**Check 1:** `credentials.json` exists and has correct Upstox API key/secret.
```bash
python3 -c "import json; print(json.load(open('Backend/source/credentials.json'))['upstox']['api_key'][:10])"
```

**Check 2:** TOTP seed is correct.

**Check 3:** Playwright + Chromium installed.
```bash
python3 -m playwright install chromium
python3 -m playwright install-deps chromium
```

### 19.5 Google Sheets not updating

**Check 1:** `google_sheets.enabled = true` in system_configs.json.
**Check 2:** Service account email has Editor access to the spreadsheet.
**Check 3:** Spreadsheet ID matches.

### 19.6 `npm run tauri dev` fails on Windows

**Check 1:** Rust installed. `rustc --version` should work.
**Check 2:** Visual Studio Build Tools with C++ workload installed.
**Check 3:** Node modules installed. Run `npm install` in `Frontend/Tauri/`.

### 19.7 Nifty 50 fetch timeout

This sometimes happens when the NIFTY indices website is slow.
- The system caches the CSV after first successful fetch
- Set `broker.force_fetch.nifty50 = false` to use cache

### 19.8 WebSocket keeps disconnecting

- Check if auth token is valid: `curl http://127.0.0.1:8080/test/connectivity`
- Check network: `ping api.upstox.com`
- View WS logs: `grep "WS" backend.out | tail -50`

### 19.9 Server disk full

```bash
df -h
du -sh ~/trade_backend/Backend/data/*
# Delete old data
rm -rf ~/trade_backend/Backend/data/2026-02-*
```

Set `data.data_cleanup.retention_days = 3` in system_configs.json for automatic cleanup.

### 19.10 `Permission denied` on credentials.json

```bash
chmod 600 ~/trade_backend/Backend/source/credentials.json
chown ubuntu:ubuntu ~/trade_backend/Backend/source/credentials.json
```

### 19.11 PEM key permission error (Windows SSH)

```powershell
$k = "path\to\ubuntu-key.pem"
$u = "$env:USERDOMAIN\$env:USERNAME"
icacls $k /inheritance:r
icacls $k /remove "Users" "Authenticated Users" "Everyone"
icacls $k /grant:r "${u}:(R)"
```

### 19.12 `tauri build` fails with signing error

For development builds, signing is optional. If it fails:
1. Check that you have the latest Rust: `rustup update`
2. Try: `npm run tauri build -- --no-bundle` for just the EXE without installer

---

## 20. Backend Update Workflow

### Push from local -> GitHub -> Pull on EC2

```bash
# On local Windows
git add <files>
git commit -m "fix: description"
git push origin main

# On EC2
cd ~/trade_backend
git pull --ff-only origin main
sudo systemctl restart rank-momentum.service
```

### If EC2 has local config changes

```bash
cd ~/trade_backend
git stash push -m "ec2-config" -- Backend/source/system_configs.json Backend/source/strategy_configs.json
git pull --ff-only origin main
git stash pop
```

### Verify after update

```bash
python3 -m py_compile Backend/trading_automation_service.py
curl http://127.0.0.1:8080/health
```
