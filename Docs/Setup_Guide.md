# Setup Guide
## Rank Momentum v2 — Complete Setup from Scratch

---

## Prerequisites

| Requirement | Details |
|---|---|
| OS | Linux (Ubuntu 22.04+ recommended for cloud), Windows 10/11 (WSL2) |
| Python | 3.11 or 3.12 |
| Git | Any recent version |
| Upstox account | Active trading account with F&O segment enabled |
| Google account | For Google Sheets integration |
| Cloud server | VPS with Python 3.11 (DigitalOcean, AWS EC2, Hetzner, etc.) |

---

## Section 1 — Get the Code

### 1.1 Download from GitHub
```bash
# Option A: Git clone
git clone https://github.com/YourRepo/vijay_trading_setup.git
cd vijay_trading_setup-main

# Option B: Download ZIP from GitHub → Extract → cd into folder
```

### 1.2 Repository Structure Check
```bash
ls
# Should see: Backend/  Frontend/  Docs/

ls Backend/
# Should see: services/  modules/  brokers/  source/  data/  trading_automation_service.py

ls Backend/services/
# Should see: orchestrator.py  api_server.py  websocket_service.py  strategy_service.py  ...

ls Frontend/
# Should see: GUI/  gui.py
```

---

## Section 2 — Coding Environment

### 2.1 Create Python Virtual Environment

**Linux/macOS:**
```bash
python3.11 -m venv venv
source venv/bin/activate
```

**Windows:**
```powershell
python -m venv venv
venv\Scripts\activate
```

### 2.2 Install Dependencies
```bash
pip install -r requirements.txt
```

**Key packages installed:**
| Package | Purpose |
|---|---|
| `fastapi` | REST API server |
| `uvicorn` | ASGI server for FastAPI |
| `loguru` | Logging |
| `gspread` | Google Sheets client |
| `google-auth` | GSheets OAuth2 |
| `playwright` | Headless browser for Upstox login |
| `customtkinter` | GUI framework |
| `requests` | HTTP client (broker API) |
| `websockets` | Upstox WebSocket client |
| `protobuf` | Upstox tick data deserialization |
| `pyinstaller` | GUI compilation (dev machine only) |

### 2.3 Install Playwright Browsers
```bash
playwright install chromium
```
Required for the automated Upstox OAuth login.

### 2.4 `.gitignore` — Critical Files to Exclude

The following must NEVER be committed to git:
```
Backend/source/credentials.json    # API keys + secrets
Backend/source/access_token.json   # OAuth token
data/                      # all session data
*.log
__pycache__/
venv/
.env
```

Recommended `.gitignore`:
```gitignore
Backend/source/credentials.json
Backend/source/access_token.json
data/
*.log
*.csv
__pycache__/
*.pyc
venv/
.venv/
.env
*.egg-info/
dist/
build/
*.spec
```

### 2.5 VS Code Setup

**Extensions to install:**
- Python (Microsoft)
- Pylance
- GitLens

**Select the venv interpreter:**
`Ctrl+Shift+P` → "Python: Select Interpreter" → choose `./venv/bin/python3.11`

**Recommended `.vscode/settings.json`:**
```json
{
  "python.defaultInterpreterPath": "./venv/bin/python3.11",
  "editor.formatOnSave": true,
  "python.formatting.provider": "black",
  "[python]": {
    "editor.defaultFormatter": "ms-python.black-formatter"
  }
}
```

### 2.6 Connect to GitHub Repo
```bash
git init
git remote add origin https://github.com/YourRepo/vijay_trading_setup.git
git branch -M main
git add .
git commit -m "Initial setup"
git push -u origin main
```

---

## Section 3 — Upstox API Setup

### 3.1 Create Upstox Developer App

1. Go to [developer.upstox.com](https://developer.upstox.com)
2. Login with your Upstox trading account
3. Click **"Create App"**
4. Fill in:
   - App Name: `RankMomentum` (or any name)
   - Redirect URL: `http://127.0.0.1` (important — must match exactly)
   - Description: anything
5. Submit and note your **API Key** and **API Secret**

### 3.2 Enable TOTP (Time-Based OTP)

The system uses Playwright to automate login. TOTP is needed for 2FA:
1. In Upstox app → Settings → Security → Enable TOTP
2. Save the **TOTP secret key** (the alphanumeric seed, not the 6-digit code)

### 3.3 Enable F&O Segment

1. Upstox app → Profile → Segment Activation
2. Enable **Derivatives (F&O)** if not already active
3. This is required to trade NSE options

### 3.4 Fill in `Backend/source/credentials.json`

```json
{
  "api_key":      "your_api_key_here",
  "api_secret":   "your_api_secret_here",
  "redirect_uri": "http://127.0.0.1",
  "totp_key":     "your_totp_seed_here",
  "google_sheets": {}
}
```

---

## Section 4 — Google Sheets Setup

### 4.1 Create a Google Cloud Project

1. Go to [console.cloud.google.com](https://console.cloud.google.com)
2. Create a new project (e.g. `rank-momentum`)
3. Enable the following APIs:
   - **Google Sheets API**: APIs & Services → Library → search "Google Sheets API" → Enable
   - **Google Drive API**: same path → search "Google Drive API" → Enable

### 4.2 Create a Service Account

1. APIs & Services → Credentials → **Create Credentials** → **Service Account**
2. Name: `rank-momentum-sheets`
3. Role: **Editor** (or Project → Editor)
4. Click "Done"
5. Click on the created service account → **Keys** tab → **Add Key** → **Create new key** → **JSON**
6. Download the JSON file (this is your service account key)

### 4.3 Populate Credentials

Open the downloaded JSON file. It looks like:
```json
{
  "type": "service_account",
  "project_id": "your-project-id",
  "private_key_id": "...",
  "private_key": "-----BEGIN RSA PRIVATE KEY-----\n...\n-----END RSA PRIVATE KEY-----\n",
  "client_email": "rank-momentum-sheets@your-project-id.iam.gserviceaccount.com",
  ...
}
```

Copy the entire content into `Backend/source/credentials.json` under the `google_sheets` key:
```json
{
  "api_key": "...",
  "api_secret": "...",
  "redirect_uri": "http://127.0.0.1",
  "totp_key": "...",
  "google_sheets": {
    "type": "service_account",
    "project_id": "your-project-id",
    "private_key_id": "...",
    "private_key": "-----BEGIN RSA PRIVATE KEY-----\n...\n-----END RSA PRIVATE KEY-----\n",
    "client_email": "rank-momentum-sheets@your-project.iam.gserviceaccount.com",
    "client_id": "...",
    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
    "token_uri": "https://oauth2.googleapis.com/token"
  }
}
```

### 4.4 Create and Share the Google Sheet

1. Go to [sheets.google.com](https://sheets.google.com) → create a new spreadsheet
2. Name it (e.g. `Trading_Live_Feb2024`)
3. Note the **Spreadsheet ID** from the URL:
   `https://docs.google.com/spreadsheets/d/THIS_IS_THE_ID/edit`
4. **Share** the sheet with the service account email:
   - Click Share button
   - Add: `rank-momentum-sheets@your-project-id.iam.gserviceaccount.com`
   - Permission: **Editor**
   - Uncheck "Notify people"
   - Click Share

### 4.5 Configure in `Backend/source/system_configs.json`

```json
"google_sheets": {
  "enabled": true,
  "spreadsheet_id": "YOUR_SPREADSHEET_ID_HERE",
  "spreadsheet_name": "Trading_Live_Feb2024"
}
```

---

## Section 5 — Hosting Backend on Cloud

### 5.1 Choosing a Mumbai Server

The backend must be co-located as close to NSE/Upstox as possible. All Upstox WebSocket data originates in Mumbai. Below are the best options ranked by value:

| Provider | Region | Specs | Cost | Notes |
|---|---|---|---|---|
| **Oracle Cloud Free Tier** | Mumbai (ap-mumbai-1) | 2 AMD vCPU, 1 GB RAM | **Free forever** | Best option. Sign up at cloud.oracle.com. No credit card required after trial. |
| **Oracle Cloud Ampere** | Mumbai | 4 ARM vCPU, 24 GB RAM | **Free forever** | Even better specs, same free tier. ARM = slightly different setup (see 5.2). |
| **Linode / Akamai** | Mumbai | 1 vCPU, 2 GB RAM | $5/month | Simple dashboard, good reliability. |
| **Vultr** | Mumbai | 1 vCPU, 1 GB RAM | $6/month | Fast provisioning, good uptime. |
| **DigitalOcean** | Bangalore (BLR) | 1 vCPU, 2 GB RAM | $6/month | Closest DO region to NSE. No Mumbai DC. |
| **AWS EC2** | Mumbai (ap-south-1) | t3.micro | Free 12 months, then $9/mo | Free tier only lasts 1 year. Good for starting out. |

**Recommended for production:** Oracle Cloud Always Free Mumbai — zero cost, good specs, in the same city as NSE.

**Minimum specs required:**
| Resource | Minimum |
|---|---|
| CPU | 1 vCPU |
| RAM | 1 GB |
| Storage | 20 GB |
| OS | Ubuntu 22.04 LTS |

---

### 5.2 Server Initial Setup

```bash
# Update system
apt update && apt upgrade -y

# Install Python 3.11
apt install python3.11 python3.11-venv python3.11-dev -y

# Install git and build tools
apt install git build-essential -y

# Install Chromium dependencies (for Playwright headless login)
apt install chromium-browser -y
# On Oracle ARM (Ampere): use chromium instead
# apt install chromium -y

# Create app user (never run as root)
adduser trader
su - trader
```

---

### 5.3 Deploy the Code

```bash
# As the trader user
git clone https://github.com/YourRepo/vijay_trading_setup.git
cd vijay_trading_setup-main

# Create and activate venv
python3.11 -m venv venv
source venv/bin/activate
pip install -r requirements.txt

# Install Playwright browser
playwright install chromium
# If deps are missing, run:
playwright install-deps chromium

# Transfer credentials from your local machine (never commit to git)
# Run this on your LOCAL machine, not the server:
scp Backend/source/credentials.json trader@YOUR_SERVER_IP:~/vijay_trading_setup-main/Backend/source/
```

---

### 5.4 Cloud Configuration Settings

In `Backend/source/system_configs.json` on the server, set:

```json
{
  "auth": {
    "headless": true,
    "playwright_args": [
      "--disable-web-security",
      "--no-sandbox",
      "--disable-blink-features=AutomationControlled"
    ]
  },
  "market": {
    "ignore_market_hours": false
  },
  "api_server": {
    "enabled": true,
    "host": "0.0.0.0",
    "port": 8080,
    "instance_id": "cloud",
    "cors_origins": ["*"]
  }
}
```

`instance_id: "cloud"` appears in the GUI sidebar so you know which backend you are connected to.

---

### 5.5 Firewall Configuration

The backend API port (8080) does **not** need to be publicly accessible. With Tailscale (Section 7), it stays completely private. Only allow SSH:

```bash
# Allow only SSH
ufw allow 22
ufw enable
```

If you are NOT using Tailscale and want direct public access (less secure):
```bash
ufw allow 22
ufw allow 8080
ufw enable
```

---

### 5.6 Cron Job — Auto-Start at 08:30

```bash
crontab -e

# Add this line (runs Monday–Friday at 08:30 IST):
30 3 * * 1-5 /home/trader/vijay_trading_setup-main/venv/bin/python /home/trader/vijay_trading_setup-main/Backend/trading_automation_service.py >> /home/trader/logs/trading.log 2>&1
```

> **Note:** Cloud servers run in UTC by default. IST = UTC+5:30, so 08:30 IST = 03:00 UTC. Adjust if your server is set to IST.

Create the log directory first:
```bash
mkdir -p /home/trader/logs
```

---

### 5.7 systemd Service (Recommended over Cron)

systemd is better than cron — it auto-restarts on crash and integrates with `journalctl`:

```ini
# /etc/systemd/system/rank-momentum.service
[Unit]
Description=Rank Momentum Trading System
After=network.target tailscaled.service

[Service]
Type=simple
User=trader
WorkingDirectory=/home/trader/vijay_trading_setup-main
ExecStart=/home/trader/vijay_trading_setup-main/venv/bin/python Backend/trading_automation_service.py
Restart=no
StandardOutput=journal
StandardError=journal
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

```bash
systemctl daemon-reload
systemctl enable rank-momentum

# Start manually, or let cron/systemd timer trigger it at 08:30
systemctl start rank-momentum
systemctl status rank-momentum

# View logs
journalctl -u rank-momentum -f
```

---

## Section 6 — Frontend Compilation into Executable

### 6.1 Requirements (on your local dev machine)

```bash
pip install pyinstaller customtkinter
```

### 6.2 Build Command

```bash
# From project root
pyinstaller \
  --onefile \
  --windowed \
  --name "Trading Setup" \
  --add-data "venv/lib/python3.11/site-packages/customtkinter:customtkinter" \
  Frontend/GUI/app.py
```

**Windows equivalent:**
```powershell
pyinstaller `
  --onefile `
  --windowed `
  --name "Trading Setup" `
  --add-data "venv\Lib\site-packages\customtkinter;customtkinter" `
  Frontend\GUI\app.py
```

### 6.3 Output

```
dist/
  Trading Setup.exe      ← distribute this
```

### 6.4 Fix Preferences Path for Executable

Before building, update `GUI/app_config.py` to use the exe directory:
```python
import sys
_CONFIG_FILE = Path(sys.executable).parent / "preferences.json"
```
This ensures `gui_preferences.txt` is written next to the `.exe`, not inside the frozen package.

### 6.5 Distribution Package

Create a folder to distribute to users:
```
Trading Setup/
  Trading Setup.exe
  gui_preferences.txt    ← pre-populate with: last_host=http://100.x.x.x:8080
  readme.txt             ← see Section 7
```

---

## Section 7 — Connecting Frontend to Backend via Tailscale

### 7.1 Why Tailscale (Not Cloudflare Tunnel or Public IP)

| Approach | Stability | Security | Setup | Cost |
|---|---|---|---|---|
| **Tailscale** (recommended) | Excellent — VPN mesh, no tunnels | High — private, not internet-exposed | Simple | Free |
| Public IP + port 8080 open | Good | Low — port exposed to internet | Simple | — |
| Cloudflare Tunnel (trycloudflare.com) | Poor — URL changes, QUIC drops | Medium | Complex | Free |
| ngrok free | Poor — URL changes on restart | Medium | Simple | Free |

Tailscale creates a **private encrypted network** between your backend server and any GUI machine. The GUI connects via a stable private IP (`100.x.x.x`) or hostname — no port forwarding, no public exposure, no tunnel to drop.

---

### 7.2 Tailscale Setup — Backend Server (Linux)

```bash
# Install Tailscale
curl -fsSL https://tailscale.com/install.sh | sh

# Authenticate (opens a URL — paste it in your browser)
tailscale up

# After auth, get your Tailscale IP
tailscale ip -4
# Output: 100.x.x.x  ← this is your stable backend address
```

> **MagicDNS hostname** (optional but convenient): In the Tailscale admin console at tailscale.com/admin, enable MagicDNS. Your server then gets a stable hostname like `trading-server.tail1234ab.ts.net`. Use this instead of the IP.

---

### 7.3 Tailscale Setup — GUI Machine (Windows / Linux / Mac)

**Windows:**
1. Download from [tailscale.com/download](https://tailscale.com/download)
2. Install and sign in with the **same Tailscale account** as the backend
3. Tailscale runs in the system tray — you are now on the same private network

**Linux:**
```bash
curl -fsSL https://tailscale.com/install.sh | sh
tailscale up
```

**Mac:**
Install from the App Store or `brew install tailscale`.

---

### 7.4 First Run — GUI Login

1. Launch `Trading Setup.exe` (or `python Frontend/GUI/app.py` from project root in dev)
2. On the login screen, enter:
   - **Backend URL**: `http://100.x.x.x:8080`  (use `tailscale ip -4` on the server to get this)
   - Or if using MagicDNS: `http://trading-server.tail1234ab.ts.net:8080`
   - **Username**: `admin` (from `system_configs.json → gui_auth.username`)
   - **Password**: `trading123` (from `system_configs.json → gui_auth.password`)
3. Click **Connect & Login**
4. The URL is saved for future sessions — you only enter it once

> The GUI works identically whether you are on the same LAN as the backend, at home, on mobile data, or in a different city. Tailscale handles all NAT traversal transparently.

---

### 7.5 Change GUI Login Credentials

In `Backend/source/system_configs.json` on the backend:
```json
"gui_auth": {
  "username": "your_username",
  "password": "your_secure_password"
}
```
Restart the backend to apply.

---

### 7.6 Verifying the Connection

From the GUI machine (with Tailscale active), test the backend directly:
```bash
curl http://100.x.x.x:8080/health
# Expected: {"status": "ok", "instance_id": "cloud", "is_running": true}
```

From the server itself:
```bash
curl http://localhost:8080/health
```

---

### 7.7 `readme.txt` Template for Distribution

```
RANK MOMENTUM v2 — Trading Setup
=================================

PREREQUISITE: Install Tailscale on this machine and sign in with the team account.
Download: https://tailscale.com/download

BACKEND URL:   http://100.x.x.x:8080    (replace with actual Tailscale IP)
USERNAME:      admin
PASSWORD:      trading123

HOW TO CONNECT:
  1. Make sure Tailscale is running (check system tray)
  2. Launch Trading Setup.exe
  3. Enter the Backend URL above, then username and password
  4. Click Connect & Login

NOTES:
  - Backend runs automatically Mon–Fri from 08:30
  - Changes to Strategy/System configs take effect immediately
  - Paper mode: no real money. Switch to Live in Strategy → Trading Mode.

SUPPORT:
  Contact: your_email@domain.com
```

---

## Section 8 — Running the System (Two Terminals)

The backend and frontend run as **two separate processes** in two separate terminals. Always start the backend first.

### 8.1 Allow Testing Outside Market Hours (first time only)
In `Backend/Backend/source/system_configs.json` set:
```json
"market": { "ignore_market_hours": true }
```

### 8.2 Terminal 1 — Backend

**Development (single-shot, dev/testing):**
```bash
cd vijay_trading_setup-main
source venv/bin/activate          # Linux/Mac
# venv\Scripts\activate           # Windows

python Backend/services/orchestrator.py
```

**Production (recommended — auto-restarts on crash):**
```bash
python Backend/trading_automation_service.py
```

The backend starts FastAPI on port 8080. You will see:
```
[API] Started on 0.0.0.0:8080 | instance=local
READY — all services running  |  Ctrl+C to exit
```

### 8.3 Terminal 2 — Frontend

```bash
cd vijay_trading_setup-main
source venv/bin/activate          # Linux/Mac
# venv\Scripts\activate           # Windows

python Frontend/Frontend/GUI/app.py
```

On the login screen, enter:
- **Backend URL**: `http://100.x.x.x:8080` (your Tailscale IP) — or `http://127.0.0.1:8080` for quick local testing only
- **Username / Password**: from `Backend/Backend/source/system_configs.json → gui_auth`

> Use the Tailscale IP even locally — it ensures the same connection path as remote access and saves re-entering on the server.

---

## Section 9 — Verifying the Setup

### 9.1 Backend Health Check
```bash
# Replace 100.x.x.x with your Tailscale IP
curl http://100.x.x.x:8080/health
# Expected: {"status": "ok", "instance_id": "cloud", "is_running": false}
# is_running becomes true after orchestrator.py fully initialises
```

### 9.2 System Status Check
```bash
curl http://100.x.x.x:8080/status
# Shows: is_running, heartbeats, positions, PnL, capital
```

### 9.3 Common Issues

| Issue | Cause | Fix |
|---|---|---|
| `playwright install failed` | Missing system deps | `apt install libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libxkbcommon0 libxcomposite1 libxdamage1 libxrandr2 libgbm1 libasound2` |
| `Connection refused` on port 8080 | Backend not running | Start `python Backend/trading_automation_service.py` |
| GUI shows "Cannot connect to backend" | Tailscale not running | Check Tailscale is active on both machines (`tailscale status`) |
| Auth fails in browser login | Wrong credentials | Check `Backend/source/credentials.json` |
| GSheets not updating | Wrong spreadsheet_id or not shared | Re-share sheet with service account email |
| `ignore_market_hours: false` during testing | Market closed | Set to `true` in system_configs.json for testing |
| Token expired | Previous token > 24h old | Delete `Backend/source/access_token.json`, restart |
| Cron not firing | UTC vs IST mismatch | Run `date` on server to check timezone; adjust cron hour accordingly |
