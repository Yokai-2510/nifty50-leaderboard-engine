# Rank Momentum v3 — Developer Guide

A complete reference for setting up, deploying, and maintaining the Rank Momentum automated options trading system on AWS EC2.

---

## Table of Contents

1. [System Overview](#1-system-overview)
2. [AWS EC2 Setup](#2-aws-ec2-setup)
3. [SSH Setup](#3-ssh-setup)
4. [EC2 Server Setup](#4-ec2-server-setup--automated-deploy)
5. [Log Size Limits (Do This First)](#5-log-size-limits-do-this-first)
6. [Python Environment and Dependencies](#6-python-environment-and-dependencies)
7. [Credentials Setup](#7-credentials-setup)
8. [Systemd Service](#8-systemd-service)
9. [Frontend Setup](#9-frontend-setup)
10. [IDE Setup](#10-ide-setup)
11. [Common Dev Commands](#11-common-dev-commands)
12. [Disk Management](#12-disk-management)
13. [Disable Unattended-Upgrades (Critical)](#13-disable-unattended-upgrades-critical)
14. [Periodic Maintenance](#14-periodic-maintenance)
15. [Troubleshooting](#15-troubleshooting)

---

## 1. System Overview

| Component | Technology | Location |
|-----------|------------|----------|
| Backend | Python 3.10+, FastAPI | AWS EC2 Ubuntu 22.04 |
| Frontend | Tauri (React + TypeScript) | Developer's local machine |
| Broker API | Upstox v2 REST + WebSocket | Cloud |
| Backend port | 8080 | EC2 Elastic IP |
| Systemd service | `rankmomentum` | EC2 |

### Folder Structure

```
nifty50-leaderboard-engine/
├── Backend/
│   ├── trading_automation_service.py   # Production entry point
│   ├── pyrightconfig.json              # IDE import resolution
│   ├── requirements.txt
│   ├── services/
│   ├── modules/
│   ├── brokers/
│   └── source/
│       ├── system_configs.json
│       ├── strategy_configs.json
│       └── credentials.json            # NEVER committed to git
├── Frontend/
│   └── Tauri/
│       ├── src/
│       ├── src-tauri/
│       └── package.json
└── Docs/
```

### Daily Lifecycle (2-Phase Scheduler)

- **Phase 1 (`premarket_check_time`, default 08:00 IST)** — Fresh auth, fresh Nifty 50, fresh instruments, API check
- **Phase 2 (market open - 30 min)** — Start trading session (data already fetched in Phase 1)
- If Phase 1 fails, no trading occurs that day
- Phases: `IDLE` -> `PHASE_1` -> `PHASE_1_DONE` -> `PHASE_2` -> `STOPPED`
- The service **waits in IDLE** until `premarket_check_time` — it never runs Phase 1 early (prevents stale token issues)
- If the service starts after `premarket_check_time`, Phase 1 runs immediately with fresh auth

---

## 2. AWS EC2 Setup

### 2.1 Launch Instance

1. Go to **EC2 -> Launch Instance** in the AWS Console
2. **Name**: `rankmomentum` (or any name)
3. **AMI**: Ubuntu Server 22.04 LTS (free tier eligible)
4. **Instance type**: `t2.medium` (recommended) or `t3.medium`
5. **Key pair**: Click *Create new key pair*
   - Name: `rankmomentum`
   - Type: RSA
   - Format: `.pem`
   - Download and save securely — you cannot re-download this
6. **Storage**: **20 GB gp3** — the default 8 GB fills up quickly from logs and market data
7. **Security Group**: Create new with these rules:

   | Type | Port | Source |
   |------|------|--------|
   | SSH | 22 | My IP |
   | Custom TCP | 8080 | My IP |

   > Do NOT use `0.0.0.0/0` for port 8080. Only allow your own IP.

8. Click **Launch Instance**

### 2.2 Elastic IP

1. Go to **EC2 -> Elastic IPs -> Allocate Elastic IP address**
2. Click **Allocate**
3. Select the newly created IP -> **Actions -> Associate Elastic IP address**
4. Select your instance and associate
5. Note the public IP address — this is what goes in the frontend config

> An Elastic IP stays fixed even if you stop and restart the instance. Without it, the public IP changes on every restart.

---

## 3. SSH Setup

Run these commands on your **local machine**:

```bash
# Move the downloaded key to the .ssh directory
mv ~/Downloads/rankmomentum.pem ~/.ssh/
chmod 400 ~/.ssh/rankmomentum.pem

# Add an SSH alias for convenience
cat >> ~/.ssh/config << EOF

Host rankmomentum
    HostName <elastic-ip>
    User ubuntu
    IdentityFile ~/.ssh/rankmomentum.pem
EOF

# Connect
ssh rankmomentum
```

Replace `<elastic-ip>` with the Elastic IP you noted above.

> On Windows (PowerShell or Git Bash), place the `.pem` file at `C:\Users\<you>\.ssh\` and use the same `ssh rankmomentum` alias from Git Bash. The `chmod` equivalent on Windows is to restrict the file in Properties -> Security.

---

## 4. EC2 Server Setup — Automated Deploy

After SSHing into the instance for the first time, run the **one-command deploy script** that handles everything:

```bash
# Clone and deploy in one shot
git clone https://github.com/Yokai-2510/nifty50-leaderboard-engine.git ~/trade_backend \
  && bash ~/trade_backend/scripts/deploy.sh
```

This single script handles: system packages, Python venv, pip install, Playwright, credentials placeholder, systemd service, log limits, disable unattended-upgrades, maintenance cron, and starts the bot.

To **redeploy** or **update** an existing server:

```bash
cd ~/trade_backend && git pull && bash scripts/deploy.sh
```

> The deploy script preserves `credentials.json` across updates and is idempotent (safe to run multiple times).

### What `deploy.sh` Does (Manual Steps Below for Reference)

If you prefer to set up manually, the individual steps are documented in Sections 5-8 below. Otherwise, `deploy.sh` covers all of them and you can skip to [Section 9: Frontend Setup](#9-frontend-setup).

---

## 5. Log Size Limits (Do This First)

**Do this immediately after system setup, before anything else.** Logs can grow to multiple gigabytes within days if left unconfigured. A full disk causes corrupted JSON files and crashes that are painful to diagnose.

### 5.1 Limit Journald (Systemd Log Storage)

```bash
sudo mkdir -p /etc/systemd/journald.conf.d
sudo tee /etc/systemd/journald.conf.d/limits.conf << EOF
[Journal]
SystemMaxUse=200M
SystemKeepFree=500M
MaxRetentionSec=7day
EOF
sudo systemctl restart systemd-journald
```

### 5.2 Limit Syslog Rotation

```bash
sudo tee /etc/logrotate.d/rsyslog-custom << EOF
/var/log/syslog {
    rotate 3
    daily
    maxsize 50M
    compress
    missingok
    notifempty
}
EOF
```

### 5.3 Verify

```bash
df -h /
du -sh /var/log/
```

---

## 6. Python Environment and Dependencies

```bash
cd ~/trade_backend/Backend
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Install Playwright's Chromium binary (used for Upstox TOTP login)
playwright install chromium
```

To activate the virtual environment in future sessions:

```bash
source ~/trade_backend/Backend/.venv/bin/activate
```

---

## 7. Credentials Setup

The `credentials.json` file is never committed to git. You must create it manually on the EC2 instance.

```bash
cp ~/trade_backend/Backend/source/credentials_example.json \
   ~/trade_backend/Backend/source/credentials.json

nano ~/trade_backend/Backend/source/credentials.json
```

Fill in the following fields:

| Field | Description |
|-------|-------------|
| `upstox.api_key` | From your Upstox developer app |
| `upstox.api_secret` | From your Upstox developer app |
| `upstox.totp_seed` | The base32 TOTP **secret**, not a one-time code |
| `upstox.redirect_uri` | Must match your Upstox app settings exactly |

> The `totp_seed` is the long base32 string shown when you set up 2FA (e.g., `JBSWY3DPEHPK3PXP`). It is NOT the 6-digit code you type when logging in.

Also verify `Backend/source/system_configs.json` for:
- `gui_auth.username` (default `admin`) and the private `GUI_PASSWORD` environment variable
- `daily_scheduler.enabled`: `true` for production
- `quick_links.cloud_server_url`: set to `http://<EC2-IP>:8080`

---

## 8. Systemd Service

### 8.1 Create the Service File

```bash
sudo tee /etc/systemd/system/rankmomentum.service << EOF
[Unit]
Description=Rank Momentum Trading Service
After=network.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/trade_backend
ExecStart=/home/ubuntu/trade_backend/Backend/.venv/bin/python /home/ubuntu/trade_backend/Backend/trading_automation_service.py
Restart=always
RestartSec=5
TimeoutStopSec=30
StandardOutput=journal
StandardError=journal
SyslogIdentifier=rankmomentum

[Install]
WantedBy=multi-user.target
EOF
```

### 8.2 Enable and Start

```bash
sudo systemctl daemon-reload
sudo systemctl enable rankmomentum   # auto-start on boot
sudo systemctl start rankmomentum
sudo systemctl status rankmomentum
```

The service will now:
- Start automatically when the EC2 instance boots
- Restart within 5 seconds if it crashes
- Log all output to journald under the identifier `rankmomentum`

---

## 9. Frontend Setup

The Tauri frontend runs on your **local machine** and connects to the EC2 backend over HTTP.

### 9.1 Prerequisites

```bash
# Node.js 18+ (use nvm or install directly)
node --version   # must be >= 18

# Rust toolchain (required by Tauri)
curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh
source ~/.cargo/env
rustc --version

# Tauri CLI is installed via npm (no global install needed)
```

### 9.2 Run in Development Mode

```bash
cd Frontend/Tauri
npm install
npm run tauri dev
```

### 9.3 Build Production Binary

```bash
cd Frontend/Tauri
npm run tauri build
# Output binary: Frontend/Tauri/src-tauri/target/release/bundle/
```

### 9.4 Configure Backend URL

In the running Tauri app, go to **Settings (gear icon)** and set the Host to:

```
http://<EC2-Elastic-IP>:8080
```

Alternatively, set the default in `Backend/source/system_configs.json`:

```json
{
  "quick_links": {
    "cloud_server_url": "http://<EC2-Elastic-IP>:8080"
  }
}
```

---

## 10. IDE Setup

### 10.1 Python Path Resolution

The file `Backend/pyrightconfig.json` is already configured:

```json
{
  "extraPaths": ["modules", "."]
}
```

This tells Pylance/Pyright:
- Imports like `from utils.config_loader import ...` resolve from `Backend/modules/`
- Imports like `from services.orchestrator import ...` resolve from `Backend/`

No additional IDE configuration is needed if you open the `Backend/` folder as the workspace root.

### 10.2 Run Backend Locally for Testing

Full production mode (with crash recovery and daily scheduler):

```bash
cd Backend
python trading_automation_service.py
```

Single session only (no crash recovery, no scheduler — good for dev):

```bash
cd Backend
python services/orchestrator.py
```

Phase 1 checks only (auth + instrument fetch, no trading):

```bash
cd Backend
python -c "
import sys
sys.path.insert(0, '.')
sys.path.insert(0, 'modules')
from utils.premarket_checks import run_premarket_checks
from utils.initialize_state import initialize_state
from utils.config_loader import load_config
state = initialize_state()
load_config(state)
result = run_premarket_checks(state)
print(result)
"
```

---

## 11. Common Dev Commands

### Service Management

```bash
# Start / stop / restart / status
sudo systemctl start rankmomentum
sudo systemctl stop rankmomentum
sudo systemctl restart rankmomentum
sudo systemctl status rankmomentum

# View live logs (follow mode)
sudo journalctl -fu rankmomentum

# Live logs from the last hour
sudo journalctl -fu rankmomentum --since "1 hour ago"

# Last 200 lines (no follow)
sudo journalctl -n 200 -u rankmomentum

# Search logs for errors
sudo journalctl -u rankmomentum | grep -i "error\|fail\|exception"

# Search logs for specific topics
sudo journalctl -u rankmomentum | grep -i "instrument\|websocket\|auth"
```

### Deploy an Update (One-Liner)

On your **local machine** — push changes:

```bash
git add -A && git commit -m "your message" && git push
```

On **EC2** — pull and restart (one-liner):

```bash
cd ~/trade_backend && git pull && sudo systemctl restart rankmomentum
```

Or combine into a single SSH command from your local machine:

```bash
ssh rankmomentum 'cd ~/trade_backend && git pull && sudo systemctl restart rankmomentum'
```

### API Health Check

```bash
curl http://localhost:8080/health
curl http://localhost:8080/status
curl http://localhost:8080/scheduler/status
```

### Scheduler Control

```bash
# Manually trigger Phase 1 (premarket checks)
curl -X POST http://localhost:8080/control/start_day

# Toggle auto_continue_daily
curl -X POST http://localhost:8080/control/auto_continue
```

---

## 12. Disk Management

### Check Usage

```bash
# Overall disk
df -h /

# Backend data folders by date
du -sh ~/trade_backend/Backend/data/*/

# Log directory
du -sh /var/log/

# Syslog specifically (often the largest offender)
du -sh /var/log/syslog
```

### Routine Cleanup (Run Periodically)

```bash
# Remove old date-based data folders (keep last 3 days)
ls ~/trade_backend/Backend/data/
rm -rf ~/trade_backend/Backend/data/2026-03-10   # example: remove old date

# Clear instrument cache (forces fresh download on next restart)
rm -f ~/trade_backend/Backend/data/cache/master.json
rm -f ~/trade_backend/Backend/data/cache/master.json.gz
```

### Emergency: Disk Full

```bash
# Immediate relief
sudo truncate -s 0 /var/log/syslog
sudo journalctl --vacuum-size=50M

# Remove old data
rm -rf ~/trade_backend/Backend/data/<old-date>

# Re-verify
df -h /
```

### Fix Corrupted State Files (Common After Disk Full)

When the disk fills up mid-write, JSON files get truncated. Symptoms: `JSONDecodeError`, `Unterminated string`, service crash on startup.

```bash
# system_status.json corrupted or empty
echo '{}' > ~/trade_backend/Backend/system_status.json

# master.json truncated (instrument map)
rm -f ~/trade_backend/Backend/data/cache/master.json
rm -f ~/trade_backend/Backend/data/cache/master.json.gz

# Restart after fixing
sudo systemctl restart rankmomentum
```

---

## 13. Disable Unattended-Upgrades (Critical)

Ubuntu's `unattended-upgrades` can restart services mid-trading session when it upgrades packages like `python3.12`. **This has caused missed trading days.**

### Disable Entirely (Recommended for Trading Servers)

```bash
sudo dpkg-reconfigure -plow unattended-upgrades
# Select "No" when prompted
```

### Verify It's Disabled

```bash
sudo systemctl status unattended-upgrades
# Should show "inactive" or "disabled"

# Also check:
cat /etc/apt/apt.conf.d/20auto-upgrades
# Both values should be "0":
#   APT::Periodic::Update-Package-Lists "0";
#   APT::Periodic::Unattended-Upgrade "0";
```

### Manual Updates Instead

Run updates manually on **weekends or after market close**:

```bash
sudo apt update && sudo apt upgrade -y
# Restart the service after if needed:
sudo systemctl restart rankmomentum
```

> **Why this matters:** On March 17, 2026, `unattended-upgrades` upgraded `python3.12` at 11:35 AM IST during an active trading session, killing the bot and causing a missed trading day.

---

## 14. Periodic Maintenance

A maintenance script is provided at `scripts/maintenance.sh` that cleans up old data, logs, and journal entries.

### Manual Run

```bash
# Preview what would be deleted (safe — no changes)
bash scripts/maintenance.sh --dry-run

# Run cleanup (default: keep 7 days)
bash scripts/maintenance.sh

# Keep only 3 days of data
bash scripts/maintenance.sh --keep 3
```

### Automated via Cron

Set up a daily cron job on EC2 to run at 01:00 IST:

```bash
crontab -e
# Add this line:
0 1 * * * /home/ubuntu/trade_backend/scripts/maintenance.sh --keep 7 >> /tmp/maintenance.log 2>&1
```

### What It Cleans

| Item | Location | Action |
|------|----------|--------|
| Date-based data dirs | `Backend/data/YYYY-MM-DD/` | Delete dirs older than N days |
| Application logs | `Backend/logs/*.log` | Delete files older than N days |
| System journal | journald | Vacuum entries older than N days |
| Session state backups | `Backend/session_state.json.bak*` | Delete all backups |

---

## 15. Troubleshooting

### Service Won't Start

```bash
sudo journalctl -n 50 -u rankmomentum
```

Look for:
- `ImportError` — Python path issue or missing dependency
- `FileNotFoundError` — credentials.json or config file missing
- `JSONDecodeError` — corrupted JSON file (see [Fix Corrupted State Files](#fix-corrupted-state-files-common-after-disk-full))

### Authentication Fails

- Verify `credentials.json` has the correct `api_key`, `api_secret`, and `totp_seed`
- The `totp_seed` is the long base32 secret, **not** the 6-digit one-time code
- Test auth in isolation:

```bash
cd ~/trade_backend/Backend
source .venv/bin/activate
python brokers/upstox/auth.py
```

### Instrument Map Fails

```bash
sudo journalctl -u rankmomentum | grep -i "instrument\|master\|json"
```

Most common cause: `master.json` was corrupted when the disk filled up during download.

```bash
rm -f ~/trade_backend/Backend/data/cache/master.json
rm -f ~/trade_backend/Backend/data/cache/master.json.gz
sudo systemctl restart rankmomentum
```

### Disk Full

```bash
df -h /                                       # confirm disk is full
du -sh ~/trade_backend/Backend/data/*/        # find large data folders
du -sh /var/log/syslog                        # often 1-2 GB
sudo truncate -s 0 /var/log/syslog
sudo journalctl --vacuum-size=50M
rm -rf ~/trade_backend/Backend/data/<old-date>
df -h /                                       # verify freed space
```

After freeing space, fix any corrupted JSON files (see above) and restart.

### WebSocket 401 or Timeout

- Confirm auth is valid first: `curl http://localhost:8080/status` should show a non-null auth token
- Ensure you are using `MarketDataStreamerV3` (not `MarketDataStreamer` or raw websocket)
- If getting 401, the access token may have expired — restart the service to re-authenticate

### Frontend Can't Connect to Backend

```bash
# Check the service is running
sudo systemctl status rankmomentum

# Test the endpoint directly from EC2
curl http://localhost:8080/health

# Test from your local machine
curl http://<EC2-IP>:8080/health
```

If local curl works but remote doesn't:
- Go to **AWS Console -> EC2 -> Security Groups**
- Verify port 8080 allows inbound traffic from your current IP
- Your home/office IP may have changed — update the security group rule

### Positions Not Showing After Restart

- Check `system_configs.json` -> `services.resume_positions_on_restart` is `true`
- Verify position CSV files exist: `ls ~/trade_backend/Backend/data/<today-date>/positions/`

### Market Shows Closed During Trading Hours

- The market schedule API call may have failed, causing fallback values to be used
- Check logs: `sudo journalctl -u rankmomentum | grep -i "market\|schedule\|closed"`
- For testing, override timings in `system_configs.json`:

```json
{
  "daily_scheduler": {
    "use_manual_timings": true,
    "manual_phase1_time": "08:00",
    "manual_phase2_time": "09:00"
  }
}
```

### Python Import Errors When Running Locally

The backend uses two injected paths. Always run from `Backend/` and ensure both paths are in `sys.path`:

```bash
cd ~/trade_backend/Backend
python -c "import sys; sys.path.insert(0,'.'); sys.path.insert(0,'modules'); import services.orchestrator"
```

If using the production entry point, it handles path injection automatically.

---

## Quick Reference

| Task                        | Command                                                                                    |
| --------------------------- | ------------------------------------------------------------------------------------------ |
| SSH to EC2                  | `ssh rankmomentum`                                                                         |
| View live logs              | `sudo journalctl -fu rankmomentum`                                                         |
| Restart service             | `sudo systemctl restart rankmomentum`                                                      |
| Remote deploy (one-liner)   | `ssh rankmomentum 'cd ~/trade_backend && git pull && sudo systemctl restart rankmomentum'` |
| Check disk                  | `df -h /`                                                                                  |
| Run maintenance             | `bash scripts/maintenance.sh`                                                              |
| Maintenance dry run         | `bash scripts/maintenance.sh --dry-run`                                                    |
| Emergency: clear syslog     | `sudo truncate -s 0 /var/log/syslog`                                                       |
| Emergency: compact journal  | `sudo journalctl --vacuum-size=50M`                                                        |
| Fix corrupted master.json   | `rm -f data/cache/master.json* && restart`                                                 |
| Fix corrupted system_status | `echo '{}' > system_status.json && restart`                                                |
| Test backend health         | `curl http://localhost:8080/health`                                                        |
| Run frontend locally        | `cd Frontend/Tauri && npm run tauri dev`                                                   |
