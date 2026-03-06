# Developer Reference

## Quick Command Reference for Daily Operations

**Last Updated:** 2026-03-06

---

## Table of Contents

1. [SSH into Cloud Server](#1-ssh-into-cloud-server)
2. [Git: Pull Updates to Cloud (Private Repo)](#2-git-pull-updates-to-cloud-private-repo)
3. [Git: Push Local Changes to GitHub](#3-git-push-local-changes-to-github)
4. [Start / Stop / Restart Backend](#4-start--stop--restart-backend)
5. [Health Checks and Debugging](#5-health-checks-and-debugging)
6. [Log Viewing](#6-log-viewing)
7. [systemd Service Management](#7-systemd-service-management)
8. [Credentials Management](#8-credentials-management)
9. [Python / Dependencies](#9-python--dependencies)
10. [Tauri Frontend Development](#10-tauri-frontend-development)
11. [Git Workflows](#11-git-workflows)
12. [Emergency Procedures](#12-emergency-procedures)

---

## 1. SSH into Cloud Server

### From Windows (PowerShell)

```powershell
# Set your PEM key path and server IP
$KEY = "E:\Projects\Vijay_trading_setup\Backend\source\ubuntu-key.pem"
$IP  = "<your-elastic-ip>"

# Connect
& "$env:WINDIR\System32\OpenSSH\ssh.exe" -i $KEY ubuntu@$IP
```

### First-time PEM fix (Windows)

```powershell
$k = "E:\Projects\Vijay_trading_setup\Backend\source\ubuntu-key.pem"
$u = "$env:USERDOMAIN\$env:USERNAME"
icacls $k /inheritance:r
icacls $k /remove "Users" "Authenticated Users" "Everyone"
icacls $k /grant:r "${u}:(R)"
```

### From Linux/Mac

```bash
chmod 400 ~/ubuntu-key.pem
ssh -i ~/ubuntu-key.pem ubuntu@<elastic-ip>
```

---

## 2. Git: Pull Updates to Cloud (Private Repo)

The repo will be private. Two authentication methods:

### Option A: SSH Deploy Key (Recommended)

**One-time setup on EC2:**

```bash
# Generate SSH key
ssh-keygen -t ed25519 -C "ec2-rank-momentum" -f ~/.ssh/id_ed25519 -N ""

# Print public key
cat ~/.ssh/id_ed25519.pub
```

Copy the output, then in GitHub:
- Repo -> Settings -> Deploy keys -> Add deploy key
- Title: `ec2-backend-readonly`
- Key: paste the public key
- Keep **read-only** (no write access needed)

```bash
# Pin GitHub host key
ssh-keyscan github.com >> ~/.ssh/known_hosts

# Set remote to SSH URL
cd ~/trade_backend
git remote set-url origin git@github.com:Yokai-2510/rank_mementum_setup_vijay.git

# Test connection
ssh -T git@github.com
# Expected: "Hi Yokai-2510/rank_mementum_setup_vijay! You've successfully authenticated..."
```

**Daily pull:**

```bash
cd ~/trade_backend
git pull --ff-only origin main
```

### Option B: HTTPS + Personal Access Token (PAT)

Create PAT in GitHub: Settings -> Developer settings -> Personal access tokens -> Fine-grained tokens
- Repo access: select your repo
- Permissions: Contents (read-only)

```bash
cd ~/trade_backend
git remote set-url origin https://github.com/Yokai-2510/rank_mementum_setup_vijay.git
git pull origin main
# Username: your GitHub username
# Password: your PAT (not your GitHub password)
```

**Cache credentials (avoid re-entering PAT):**

```bash
git config --global credential.helper store
# Next pull will save credentials to ~/.git-credentials
```

### Pull While Preserving Local Config (credentials.json stays safe)

```bash
cd ~/trade_backend

# Option 1: If credentials.json is git-ignored (recommended)
git pull --ff-only origin main
# credentials.json is untouched because it's in .gitignore

# Option 2: If you've modified system_configs.json on EC2
git stash push -m "ec2-local-config" -- Backend/source/system_configs.json Backend/source/strategy_configs.json
git pull --ff-only origin main
git stash pop
# Resolve conflicts if any
```

---

## 3. Git: Push Local Changes to GitHub

### From Windows (local dev machine)

```bash
cd e:/Projects/Vijay_trading_setup

# Check what changed
git status
git diff

# Stage specific files (never stage credentials.json)
git add Backend/services/orchestrator.py
git add Backend/modules/strategy/signal_generator.py

# Commit
git commit -m "fix: improve signal filter pipeline"

# Push
git push origin main
```

### Verify credentials.json is ignored

```bash
git check-ignore Backend/source/credentials.json
# Should print the path if it's properly git-ignored
```

---

## 4. Start / Stop / Restart Backend

### On EC2 (Foreground — for debugging)

```bash
cd ~/trade_backend
python3 Backend/trading_automation_service.py
# Ctrl+C to stop
```

### On EC2 (Background)

```bash
cd ~/trade_backend
nohup python3 Backend/trading_automation_service.py > backend.out 2>&1 &
echo $!    # Print PID

# Follow logs
tail -f backend.out
```

### Stop background process

```bash
pkill -f trading_automation_service.py

# Or find PID first
ps -ef | grep trading_automation_service.py
kill <PID>
```

### Via systemd (production)

```bash
sudo systemctl start rank-momentum.service
sudo systemctl stop rank-momentum.service
sudo systemctl restart rank-momentum.service
```

### Via REST API (from GUI or curl)

```bash
# Stop trading (pause, positions stay open)
curl -X POST http://127.0.0.1:8080/control/stop

# Resume trading
curl -X POST http://127.0.0.1:8080/control/start

# Shutdown backend completely
curl -X POST http://127.0.0.1:8080/control/shutdown

# Restart backend (clean restart)
curl -X POST http://127.0.0.1:8080/control/restart

# Exit all positions immediately
curl -X POST http://127.0.0.1:8080/control/exit_positions
```

---

## 5. Health Checks and Debugging

### Backend health

```bash
# From EC2
curl http://127.0.0.1:8080/health | python3 -m json.tool

# From Windows
curl http://<elastic-ip>:8080/health
```

### Full status

```bash
curl http://127.0.0.1:8080/status | python3 -m json.tool
```

### Connectivity tests

```bash
curl http://127.0.0.1:8080/test/connectivity | python3 -m json.tool
# Returns: {"backend": true, "upstox": true, "google_sheets": true}
```

### Check if port 8080 is listening

```bash
ss -ltnp | grep 8080
# Expected: LISTEN ... python3
```

### Check process

```bash
ps -ef | grep trading_automation_service
```

### Check positions

```bash
curl http://127.0.0.1:8080/positions?status_filter=ACTIVE | python3 -m json.tool
curl http://127.0.0.1:8080/positions?status_filter=CLOSED | python3 -m json.tool
```

---

## 6. Log Viewing

### Live backend output

```bash
tail -f ~/trade_backend/backend.out
```

### Today's logs

```bash
TODAY=$(date +%F)
ls -la ~/trade_backend/Backend/data/$TODAY/strategies/default/logs/

# System log
tail -n 200 ~/trade_backend/Backend/data/$TODAY/strategies/default/logs/system.log

# Strategy log
tail -n 200 ~/trade_backend/Backend/data/$TODAY/strategies/default/logs/strategy.log

# Follow in real-time
tail -f ~/trade_backend/Backend/data/$TODAY/strategies/default/logs/system.log
```

### Filter logs by level

```bash
grep "ERROR" ~/trade_backend/Backend/data/$TODAY/strategies/default/logs/system.log
grep "WARNING" ~/trade_backend/Backend/data/$TODAY/strategies/default/logs/strategy.log
```

### Via API

```bash
# List log files
curl http://127.0.0.1:8080/logs/files | python3 -m json.tool

# Read log content with filters
curl "http://127.0.0.1:8080/logs/content?filepath=data/2026-03-06/strategies/default/logs/system.log&level=ERROR"
```

---

## 7. systemd Service Management

### View service status

```bash
sudo systemctl status rank-momentum.service --no-pager
```

### View recent logs

```bash
sudo journalctl -u rank-momentum.service -n 200 --no-pager

# Follow live
sudo journalctl -u rank-momentum.service -f
```

### Check timer status

```bash
sudo systemctl list-timers | grep rank-momentum
```

### Reload after config change

```bash
sudo systemctl daemon-reload
sudo systemctl restart rank-momentum.service
```

### Enable/disable auto-start

```bash
# Enable (start on boot / timer)
sudo systemctl enable rank-momentum.service
sudo systemctl enable rank-momentum.timer

# Disable
sudo systemctl disable rank-momentum.timer
```

---

## 8. Credentials Management

### Edit credentials on EC2

```bash
nano ~/trade_backend/Backend/source/credentials.json
# Ctrl+O to save, Ctrl+X to exit
```

### Verify permissions

```bash
ls -la ~/trade_backend/Backend/source/credentials.json
# Should show: -rw------- 1 ubuntu ubuntu ...

# Fix if needed
chmod 600 ~/trade_backend/Backend/source/credentials.json
```

### Edit system config on EC2

```bash
nano ~/trade_backend/Backend/source/system_configs.json
```

### Upload file from Windows to EC2

```powershell
$KEY = "E:\Projects\Vijay_trading_setup\Backend\source\ubuntu-key.pem"
$IP  = "<elastic-ip>"

# Upload credentials.json
& "$env:WINDIR\System32\OpenSSH\scp.exe" -i $KEY `
  "E:\Projects\Vijay_trading_setup\Backend\source\credentials.json" `
  "ubuntu@${IP}:/home/ubuntu/trade_backend/Backend/source/credentials.json"
```

---

## 9. Python / Dependencies

### Check Python version

```bash
python3 --version
# Requires 3.11+
```

### Install dependencies

```bash
cd ~/trade_backend
python3 -m pip install --user --break-system-packages -r Docs/requirements.txt
```

### Install Playwright (for auth)

```bash
python3 -m pip install --user --break-system-packages playwright
python3 -m playwright install chromium
```

### Verify a module compiles

```bash
python3 -m py_compile Backend/trading_automation_service.py
python3 -m py_compile Backend/services/orchestrator.py
```

### Check installed packages

```bash
python3 -m pip list | grep -i upstox
python3 -m pip list | grep -i fastapi
```

---

## 10. Tauri Frontend Development

### Prerequisites (Windows)

```powershell
# 1. Install Node.js 20 LTS
winget install OpenJS.NodeJS.LTS

# 2. Install Rust
# Download and run rustup-init.exe from https://rustup.rs
# Choose default stable toolchain

# 3. Install Visual Studio Build Tools
# Download from https://visualstudio.microsoft.com/visual-cpp-build-tools/
# Select "Desktop development with C++"

# 4. WebView2 Runtime (usually pre-installed on Windows 10/11)
```

### Setup

```bash
cd Frontend/Tauri
npm install
```

### Development mode

```bash
cd Frontend/Tauri
npm run tauri dev
# Opens Vite dev server (http://localhost:1420) + native Tauri window
```

### Build production EXE

```bash
cd Frontend/Tauri
npm run tauri build
```

Output at: `Frontend/Tauri/src-tauri/target/release/bundle/`
- `msi/` — MSI installer
- `nsis/` — NSIS EXE installer (recommended for distribution)

### Web-only dev (no Tauri shell)

```bash
cd Frontend/Tauri
npm run dev
# Opens http://localhost:1420 in browser
```

---

## 11. Git Workflows

### Daily dev workflow

```bash
# 1. Pull latest
git pull --ff-only origin main

# 2. Make changes
# ... edit files ...

# 3. Check what changed
git status
git diff

# 4. Stage and commit
git add Backend/modules/strategy/signal_generator.py
git commit -m "fix: improve overtake detection cooldown"

# 5. Push
git push origin main
```

### Update cloud backend after push

```bash
# SSH into EC2
ssh -i $KEY ubuntu@$IP

# Pull + restart
cd ~/trade_backend
git pull --ff-only origin main
sudo systemctl restart rank-momentum.service
```

### Create a feature branch

```bash
git checkout -b feature/pre-market-scheduler
# ... make changes ...
git add .
git commit -m "feat: add daily scheduler service"
git push -u origin feature/pre-market-scheduler
# Create PR on GitHub
```

### Undo last commit (not yet pushed)

```bash
git reset --soft HEAD~1
# Files are still staged, commit is undone
```

### View recent commits

```bash
git log --oneline -20
```

---

## 12. Emergency Procedures

### Kill everything immediately

```bash
pkill -9 -f trading_automation_service.py
sudo systemctl stop rank-momentum.service
```

### Exit all positions via API

```bash
curl -X POST http://127.0.0.1:8080/control/exit_positions
```

### Force shutdown via API

```bash
curl -X POST http://127.0.0.1:8080/control/shutdown
```

### Check if positions are still open

```bash
curl http://127.0.0.1:8080/positions?status_filter=ACTIVE | python3 -m json.tool
```

### Restart with clean slate (close all positions on startup)

Edit `system_configs.json`:
```json
{
  "services": {
    "resume": {
      "close_positions_on_startup": true
    }
  }
}
```

Then restart:
```bash
sudo systemctl restart rank-momentum.service
```

### Server disk full

```bash
df -h
# Check Backend/data/ size
du -sh ~/trade_backend/Backend/data/*

# Manually delete old data
rm -rf ~/trade_backend/Backend/data/2026-02-*
```

### Backend won't start (import error)

```bash
cd ~/trade_backend
python3 -m py_compile Backend/trading_automation_service.py
# Fix any syntax/import errors shown

# Check dependencies
python3 -m pip install --user --break-system-packages -r Docs/requirements.txt
```
