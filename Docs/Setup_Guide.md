# Setup Guide
## Rank Momentum v2 - AWS EC2 Deployment (Backend) + Remote GUI Access

This guide is for the production model you are using now:
- Backend runs on EC2 (Ubuntu).
- Frontend GUI runs on any Windows PC.
- GUI connects to one stable backend URL: `http://<elastic-ip>:8080`.

---

## 1. Architecture You Are Deploying

- Backend process: `Backend/trading_automation_service.py`
- Backend API bind: `0.0.0.0:8080`
- Stable address: AWS Elastic IP
- Frontend host setting: `http://<elastic-ip>:8080`

No VPN or Tailscale required for this model.

---

## 2. AWS Console Setup (One-Time)

### 2.1 Launch instance

Use these values:
- AMI: Ubuntu 24.04 LTS
- Instance type: `t3.small` (recommended minimum)
- Key pair: create/download `.pem`
- Storage: 20 GB+
- Region: same region you plan to keep long-term

### 2.2 Allocate and associate Elastic IP

1. EC2 -> `Elastic IPs` -> `Allocate Elastic IP address`.
2. Select allocated IP -> `Actions` -> `Associate Elastic IP address`.
3. Resource type `Instance` -> choose your EC2 instance -> Associate.

After this, your backend URL base is stable:
- `http://<elastic-ip>:8080`

### 2.3 Security Group inbound rules

Required inbound rules:
- `SSH` / TCP / `22` / source `My IP` (recommended)
- `Custom TCP` / TCP / `8080` / source:
  - `My IP` while testing from one machine.
  - specific client IP ranges in production.
  - avoid `0.0.0.0/0` unless intentionally public.

---

## 3. Windows SSH Access to EC2

### 3.1 If `ssh` command is not recognized

Use full path:
```powershell
& "$env:WINDIR\System32\OpenSSH\ssh.exe" -V
```

### 3.2 Fix PEM permissions (Windows)

```powershell
$k="E:\Projects\Vijay_trading_setup\Backend\source\ubuntu-key.pem"
$u="$env:USERDOMAIN\$env:USERNAME"
icacls $k /inheritance:r
icacls $k /remove "Users" "Authenticated Users" "Everyone"
icacls $k /grant:r "${u}:(R)"
```

### 3.3 Connect

```powershell
& "$env:WINDIR\System32\OpenSSH\ssh.exe" -i "E:\Projects\Vijay_trading_setup\Backend\source\ubuntu-key.pem" ubuntu@<elastic-ip>
```

---

## 4. Ubuntu Server Provisioning

Run on EC2:

```bash
sudo apt update
sudo apt -y upgrade
sudo apt -y install git python3 python3-pip curl
python3 -m pip install --user --upgrade pip
```

Do not install `python3-playwright` via apt. Use pip:

```bash
python3 -m pip install --user --break-system-packages playwright
python3 -m playwright install chromium
```

---

## 5. Pull Backend-Only Code (Sparse Checkout)

Use one auth method below. If repo is private, HTTPS without auth will fail.

### 5.1 Option A (Recommended for private repo): SSH key auth on EC2

Generate key on EC2:
```bash
ssh-keygen -t ed25519 -C "ec2-rank-momentum" -f ~/.ssh/id_ed25519 -N ""
cat ~/.ssh/id_ed25519.pub
```

Add the printed public key in GitHub:
- Repo -> `Settings` -> `Deploy keys` -> `Add deploy key`
- Title: `ec2-backend-readonly`
- Key: paste `id_ed25519.pub`
- Keep write access disabled (read-only)

Pin GitHub host key once:
```bash
ssh-keyscan github.com >> ~/.ssh/known_hosts
chmod 600 ~/.ssh/known_hosts
```

Clone/pull with SSH remote:
```bash
mkdir -p ~/trade_backend
cd ~/trade_backend
git init
git remote add origin git@github.com:Yokai-2510/rank_mementum_setup_vijay.git
git sparse-checkout init --cone
git sparse-checkout set Backend Docs
git pull origin main
```

### 5.2 Option B: HTTPS + PAT (works for private repo too)

Create GitHub Personal Access Token (classic or fine-grained with repo read access), then:

```bash
mkdir -p ~/trade_backend
cd ~/trade_backend
git init
git remote add origin https://github.com/Yokai-2510/rank_mementum_setup_vijay.git
git sparse-checkout init --cone
git sparse-checkout set Backend Docs
git pull origin main
```

When prompted:
- Username: your GitHub username
- Password: your PAT (not GitHub account password)

Update later:
```bash
cd ~/trade_backend
git pull --ff-only origin main
```

---

## 6. Install Python Dependencies

From repo root (`~/trade_backend`):

```bash
python3 -m pip install --user --break-system-packages -r Docs/requirements.txt
```

If requirements file location differs in your branch, use that path.

---

## 7. Credentials Files

You need `Backend/source/credentials.json` on EC2.

1. Create file:
```bash
nano /home/ubuntu/trade_backend/Backend/source/credentials.json
```
2. Paste full JSON.
3. Save in nano:
   - `Ctrl+O`, Enter
   - `Ctrl+X`
4. Restrict permissions:
```bash
chmod 600 /home/ubuntu/trade_backend/Backend/source/credentials.json
```

Security note:
- Never commit `credentials.json`.
- Rotate any credential that was exposed in chat, screenshots, or logs.

---

## 8. Required Runtime Config for EC2

In `Backend/source/system_configs.json` ensure:
- `auth.headless = true`
- `market.ignore_market_hours = false`
- `market.market_calendar.enabled = true`
- `market.market_calendar.use_api_timings = true`
- `api_server.enabled = true`
- `api_server.host = "0.0.0.0"`
- `api_server.port = 8080`

---

## 9. Start Backend

```bash
cd ~/trade_backend
python3 Backend/trading_automation_service.py
```

Expected:
- `[API] Started on 0.0.0.0:8080`
- system init logs
- strategy/services ready log

Stop:
- `Ctrl+C`

---

## 10. Health Checks

From EC2:
```bash
curl http://127.0.0.1:8080/health
```

From your Windows machine:
```powershell
curl http://<elastic-ip>:8080/health
```

Browser check:
- `http://<elastic-ip>:8080/health`

---

## 11. Frontend Connection (Any PC)

On GUI login screen:
- Backend URL: `http://<elastic-ip>:8080`
- Username/password: from `system_configs.json -> gui_auth`

Default:
- username `admin`
- password `trading123`

---

## 12. Scheduling (Automatic Daily Start/Stop)

Use one of these patterns.

### 12.1 Recommended: systemd service + systemd timer

Create service `/etc/systemd/system/rank-momentum.service`:

```ini
[Unit]
Description=Rank Momentum Backend
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
User=ubuntu
WorkingDirectory=/home/ubuntu/trade_backend
ExecStart=/usr/bin/python3 /home/ubuntu/trade_backend/Backend/trading_automation_service.py
Restart=on-failure
RestartSec=5
Environment=PYTHONUNBUFFERED=1

[Install]
WantedBy=multi-user.target
```

Create timer `/etc/systemd/system/rank-momentum.timer`:

```ini
[Unit]
Description=Start Rank Momentum every weekday before market

[Timer]
OnCalendar=Mon..Fri 08:45:00 Asia/Kolkata
Persistent=true
Unit=rank-momentum.service

[Install]
WantedBy=timers.target
```

Enable:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now rank-momentum.timer
sudo systemctl list-timers | grep rank-momentum
```

### 12.2 Cron alternative

If server timezone is UTC, convert IST schedule correctly.

Example 08:45 IST = 03:15 UTC:
```bash
crontab -e
15 3 * * 1-5 /usr/bin/python3 /home/ubuntu/trade_backend/Backend/trading_automation_service.py >> /home/ubuntu/trade_backend/backend.log 2>&1
```

---

## 13. EOD and Shutdown Behavior

Current runtime model:
- Session starts before market open (`open - 30 min`).
- Session auto-shutdown is `market close + 15 min` (from Upstox timings when enabled).
- On shutdown:
  - active positions are closed (EOD cleanup path),
  - session state is saved,
  - artifacts are generated for GUI download.

---

## 14. Troubleshooting

### 14.1 EC2 console says running but browser SSH fails

Check:
- Security group has SSH/22 from your current IP.
- NACL/route table not blocking.
- instance status checks all green.
- retry from `SSH client` tab command locally.

### 14.2 `BrowserType.launch: Missing X server or $DISPLAY`

Cause:
- Playwright running headed mode on server.

Fix:
- set `auth.headless = true`.

### 14.3 `curl 127.0.0.1:8080/health` works on EC2 but not from local PC

Cause:
- SG rule for 8080 missing or wrong source.

Fix:
- add inbound TCP 8080 from your client IP / range.

### 14.4 `ModuleNotFoundError: No module named snapshots`

Fix:
- pull latest backend (`git pull origin main`), this branch includes snapshot import fallback.

### 14.5 Nifty fetch intermittent timeout

Fix:
- pull latest backend patch for Nifty fetcher fallback/cache behavior.

### 14.6 GUI shows old behavior after backend patch

Fix:
1. restart backend process.
2. restart GUI.
3. verify with `/health` and `/status`.

---

## 15. Backend Update Workflow

```bash
cd ~/trade_backend
git pull origin main
python3 -m py_compile Backend/trading_automation_service.py
sudo systemctl restart rank-momentum.service   # if using systemd service
```

---

## 16. Frontend EXE Build (Windows)

From project root on Windows dev machine:

```powershell
pip install pyinstaller customtkinter
pyinstaller `
  --onefile `
  --windowed `
  --name "RankMomentumGUI" `
  Frontend\GUI\app.py
```

Output:
- `dist\RankMomentumGUI.exe`

Distribute with:
- backend URL (`http://<elastic-ip>:8080`)
- GUI credentials

---

## 17. Command Quick Reference (Copy/Paste)

### 17.1 Windows -> SSH Login to EC2

```powershell
$KEY="E:\Projects\Vijay_trading_setup\Backend\source\ubuntu-key.pem"
& "$env:WINDIR\System32\OpenSSH\ssh.exe" -i $KEY ubuntu@<elastic-ip>
```

### 17.2 Backend Update from GitHub (EC2)

```bash
cd ~/trade_backend
git status
git pull --ff-only origin main
```

If repo is now private and remote still points to old HTTPS URL:
```bash
cd ~/trade_backend
git remote -v
git remote set-url origin git@github.com:Yokai-2510/rank_mementum_setup_vijay.git
ssh -T git@github.com
git pull --ff-only origin main
```

If local config files are modified on EC2:
```bash
cd ~/trade_backend
git stash push -m "ec2-local-config" -- Backend/source/system_configs.json Backend/source/strategy_configs.json
git pull --ff-only origin main
git stash pop
```

### 17.3 Start Backend (Foreground)

```bash
cd ~/trade_backend
python3 Backend/trading_automation_service.py
```

### 17.4 Start Backend (Background)

```bash
cd ~/trade_backend
nohup python3 Backend/trading_automation_service.py > backend.out 2>&1 &
tail -f backend.out
```

### 17.5 Stop Backend

If running in current terminal:
```bash
Ctrl+C
```

If running in background:
```bash
ps -ef | grep trading_automation_service.py
pkill -f trading_automation_service.py
```

### 17.6 Health and Port Checks

```bash
curl http://127.0.0.1:8080/health
curl http://127.0.0.1:8080/status
ss -ltnp | grep 8080
```

From local Windows:
```powershell
curl http://<elastic-ip>:8080/health
```

### 17.7 systemd Service Commands

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now rank-momentum.timer
sudo systemctl start rank-momentum.service
sudo systemctl stop rank-momentum.service
sudo systemctl restart rank-momentum.service
sudo systemctl status rank-momentum.service --no-pager
sudo journalctl -u rank-momentum.service -n 200 --no-pager
sudo journalctl -u rank-momentum.service -f
sudo systemctl list-timers | grep rank-momentum
```

### 17.8 Logs and Recent Errors

```bash
cd ~/trade_backend
tail -f backend.out
tail -n 200 Backend/data/$(date +%F)/strategies/default/logs/system.log
tail -n 200 Backend/data/$(date +%F)/strategies/default/logs/strategy.log
```

### 17.9 Python/Dependency Commands

```bash
python3 --version
python3 -m pip --version
python3 -m pip install --user --break-system-packages -r Docs/requirements.txt
python3 -m pip install --user --break-system-packages playwright
python3 -m playwright install chromium
python3 -m py_compile Backend/trading_automation_service.py
```

### 17.10 Cron Commands (if using cron, not systemd timer)

```bash
crontab -e
crontab -l
```
