#!/usr/bin/env bash
# ══════════════════════════════════════════════════════════════════════
# Rank Momentum — Full Server Deploy Script
#
# One script to go from a fresh EC2 Ubuntu instance to a running
# trading bot. Handles everything: system packages, Python, repo clone,
# pip install, Playwright, credentials, systemd, log limits, cron.
#
# Usage (fresh server):
#   curl -sL https://raw.githubusercontent.com/Yokai-2510/rank_mementum_setup_vijay/main/scripts/deploy.sh | bash
#
# Usage (existing server — redeploy/update):
#   cd ~/trade_backend && bash scripts/deploy.sh
#
# What it does:
#    1. Install system packages (python3, pip, git, playwright deps)
#    2. Generate SSH key + verify GitHub access (interactive)
#    3. Clone repo (Backend + scripts only, skips Frontend/Docs)
#    4. Create Python venv + pip install + playwright install
#    5. Preserve credentials.json (or create placeholder)
#    6. Ensure system_status.json is valid
#    7. Disable unattended-upgrades
#    8. Cap journald + syslog
#    9. Create systemd service
#   10. Set up daily maintenance cron
#   11. Start the trading bot
#
# Idempotent — safe to run multiple times. Preserves credentials.
# ══════════════════════════════════════════════════════════════════════

set -euo pipefail

# ── Config ────────────────────────────────────────────────────────────
REPO_URL="git@github.com:Yokai-2510/rank_mementum_setup_vijay.git"
INSTALL_DIR="$HOME/trade_backend"
SERVICE_NAME="rankmomentum"
VENV_DIR="$INSTALL_DIR/Backend/.venv"
BACKEND_DIR="$INSTALL_DIR/Backend"
SCRIPTS_DIR="$INSTALL_DIR/scripts"
CREDS_FILE="$BACKEND_DIR/source/credentials.json"
STATUS_FILE="$BACKEND_DIR/source/system_status.json"

# Colors for output
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
CYAN='\033[0;36m'
NC='\033[0m' # No Color

step() { echo -e "\n${CYAN}══════════════════════════════════════════${NC}"; echo -e "${CYAN}  $1${NC}"; echo -e "${CYAN}══════════════════════════════════════════${NC}"; }
ok()   { echo -e "  ${GREEN}✓${NC} $1"; }
warn() { echo -e "  ${YELLOW}!${NC} $1"; }
fail() { echo -e "  ${RED}✗${NC} $1"; }

echo -e "${CYAN}"
echo "  ____             _      __  __                            _                  "
echo " |  _ \ __ _ _ __ | | __ |  \/  | ___  _ __ ___   ___ _ __ | |_ _   _ _ __ ___ "
echo " | |_) / _\` | '_ \| |/ / | |\/| |/ _ \| '_ \` _ \ / _ \ '_ \| __| | | | '_ \` _ \\"
echo " |  _ < (_| | | | |   <  | |  | | (_) | | | | | |  __/ | | | |_| |_| | | | | | |"
echo " |_| \_\__,_|_| |_|_|\_\ |_|  |_|\___/|_| |_| |_|\___|_| |_|\__|\__,_|_| |_| |_|"
echo ""
echo "  Full Server Deploy"
echo -e "${NC}"

# ══════════════════════════════════════════════════════════════════════
# 1. System Packages
# ══════════════════════════════════════════════════════════════════════
step "1/11  System Packages"

sudo apt update -qq
sudo apt install -y -qq \
    python3 python3-pip python3-venv git unzip curl \
    libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 \
    libxkbcommon0 libxcomposite1 libxdamage1 libxrandr2 \
    libgbm1 libpango-1.0-0 libasound2t64 2>/dev/null \
  || sudo apt install -y -qq \
    python3 python3-pip python3-venv git unzip curl \
    libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 \
    libxkbcommon0 libxcomposite1 libxdamage1 libxrandr2 \
    libgbm1 libpango-1.0-0 libasound2 2>/dev/null

ok "System packages installed"

# ══════════════════════════════════════════════════════════════════════
# 2. SSH Key + GitHub Access
# ══════════════════════════════════════════════════════════════════════
step "2/11  GitHub SSH Access"

SSH_KEY="$HOME/.ssh/id_ed25519"

if [[ -f "$SSH_KEY" ]]; then
    ok "SSH key already exists at $SSH_KEY"
else
    echo "  Generating SSH key..."
    ssh-keygen -t ed25519 -C "ec2-trading-$(hostname)" -f "$SSH_KEY" -N ""
    ok "SSH key generated"
fi

# Ensure ssh-agent knows about the key
eval "$(ssh-agent -s)" > /dev/null 2>&1
ssh-add "$SSH_KEY" 2>/dev/null || true

# Add GitHub to known hosts (prevents "authenticity of host" prompt)
mkdir -p "$HOME/.ssh"
ssh-keyscan -t ed25519 github.com >> "$HOME/.ssh/known_hosts" 2>/dev/null
ok "GitHub added to known_hosts"

# Test GitHub access — if it fails, show the key and wait for user
_github_ok=false
if ssh -T git@github.com 2>&1 | grep -qi "successfully authenticated"; then
    _github_ok=true
    ok "GitHub SSH access verified"
fi

while [[ "$_github_ok" == "false" ]]; do
    echo ""
    echo -e "  ${YELLOW}Your SSH public key:${NC}"
    echo ""
    echo -e "  ${CYAN}$(cat "${SSH_KEY}.pub")${NC}"
    echo ""
    echo -e "  ${YELLOW}Add this key to your GitHub repo:${NC}"
    echo "    1. Go to: https://github.com/Yokai-2510/rank_mementum_setup_vijay/settings/keys"
    echo "    2. Click 'Add deploy key'"
    echo "    3. Title: EC2 Trading Server"
    echo "    4. Paste the key above"
    echo "    5. Check 'Allow write access' (optional)"
    echo "    6. Click 'Add key'"
    echo ""
    read -rp "  Press ENTER after adding the key to GitHub (or type 'skip' to use HTTPS)... " _user_input

    if [[ "$_user_input" == "skip" ]]; then
        warn "Skipping SSH — will use HTTPS (may require token for private repos)"
        REPO_URL="https://github.com/Yokai-2510/rank_mementum_setup_vijay.git"
        break
    fi

    # Test again
    if ssh -T git@github.com 2>&1 | grep -qi "successfully authenticated"; then
        _github_ok=true
        ok "GitHub SSH access verified!"
    else
        fail "GitHub SSH test failed — make sure you added the key correctly"
        echo "  Let's try again..."
    fi
done

# ══════════════════════════════════════════════════════════════════════
# 3. Clone / Update Repository
# ══════════════════════════════════════════════════════════════════════
step "3/11  Repository"

# Backup credentials before any git operation
CREDS_BACKUP=""
if [[ -f "$CREDS_FILE" ]]; then
    CREDS_BACKUP=$(mktemp)
    cp "$CREDS_FILE" "$CREDS_BACKUP"
    ok "Backed up existing credentials.json"
fi

if [[ -d "$INSTALL_DIR/.git" ]]; then
    # Existing repo — update remote to SSH if github_ok
    cd "$INSTALL_DIR"
    if [[ "$_github_ok" == "true" ]]; then
        git remote set-url origin "$REPO_URL"
    fi
    git pull --ff-only origin main
    ok "Repository updated (git pull)"
else
    # Fresh clone — sparse checkout (Backend + scripts only)
    git clone --filter=blob:none --sparse "$REPO_URL" "$INSTALL_DIR"
    cd "$INSTALL_DIR"
    git sparse-checkout init --cone
    git sparse-checkout set Backend scripts Docs/requirements.txt
    ok "Repository cloned (sparse: Backend + scripts only)"
fi

# Restore credentials if backed up
if [[ -n "$CREDS_BACKUP" && -f "$CREDS_BACKUP" ]]; then
    cp "$CREDS_BACKUP" "$CREDS_FILE"
    rm -f "$CREDS_BACKUP"
    ok "Restored credentials.json"
fi

# ══════════════════════════════════════════════════════════════════════
# 3. Python Environment
# ══════════════════════════════════════════════════════════════════════
step "4/11  Python Environment"

# Create venv if it doesn't exist
if [[ ! -d "$VENV_DIR" ]]; then
    python3 -m venv "$VENV_DIR"
    ok "Created virtual environment"
else
    ok "Virtual environment exists"
fi

# Activate and install
source "$VENV_DIR/bin/activate"

# Find requirements.txt (check Backend/ first, then Docs/)
REQ_FILE=""
if [[ -f "$BACKEND_DIR/requirements.txt" ]]; then
    REQ_FILE="$BACKEND_DIR/requirements.txt"
elif [[ -f "$INSTALL_DIR/Docs/requirements.txt" ]]; then
    REQ_FILE="$INSTALL_DIR/Docs/requirements.txt"
fi

if [[ -n "$REQ_FILE" ]]; then
    pip install --quiet --upgrade pip
    pip install --quiet -r "$REQ_FILE"
    ok "pip dependencies installed from $(basename $(dirname "$REQ_FILE"))/requirements.txt"
else
    # Fallback: install core deps directly
    pip install --quiet --upgrade pip
    pip install --quiet \
        upstox-python-sdk pandas openpyxl numpy loguru \
        websockets requests fastapi "uvicorn[standard]" \
        playwright pyotp apscheduler \
        gspread google-auth google-auth-oauthlib google-api-python-client
    ok "pip dependencies installed (inline fallback)"
fi

# Playwright browser
if ! "$VENV_DIR/bin/playwright" install chromium --with-deps 2>/dev/null; then
    "$VENV_DIR/bin/playwright" install chromium
    warn "Playwright chromium installed (deps may need manual install)"
else
    ok "Playwright chromium installed with deps"
fi

deactivate

# ══════════════════════════════════════════════════════════════════════
# 4. Credentials
# ══════════════════════════════════════════════════════════════════════
step "5/11  Credentials"

mkdir -p "$BACKEND_DIR/source"

if [[ -f "$CREDS_FILE" ]]; then
    # Check if it's still the placeholder template
    if grep -q "<UPSTOX_API_KEY>" "$CREDS_FILE" 2>/dev/null; then
        warn "credentials.json exists but contains placeholder values"
        warn "Add real credentials via the frontend Settings page"
    else
        ok "credentials.json exists with real values"
    fi
else
    # Create from example template
    if [[ -f "$BACKEND_DIR/source/credentials_example.json" ]]; then
        cp "$BACKEND_DIR/source/credentials_example.json" "$CREDS_FILE"
    else
        cat > "$CREDS_FILE" << 'CREDS_EOF'
{
  "upstox": {
    "api_key": "<UPSTOX_API_KEY>",
    "api_secret": "<UPSTOX_API_SECRET>",
    "redirect_uri": "<UPSTOX_REDIRECT_URI>",
    "totp_key": "<UPSTOX_TOTP_KEY>",
    "mobile_no": "<UPSTOX_MOBILE_NUMBER>",
    "pin": "<UPSTOX_PIN>"
  }
}
CREDS_EOF
    fi
    warn "Created placeholder credentials.json"
    warn "Add real credentials via the frontend Settings page"
fi

# ══════════════════════════════════════════════════════════════════════
# 5. Fix system_status.json
# ══════════════════════════════════════════════════════════════════════
step "6/11  System Status File"

if [[ -f "$STATUS_FILE" ]]; then
    if [[ ! -s "$STATUS_FILE" ]] || ! python3 -c "import json; json.load(open('$STATUS_FILE'))" 2>/dev/null; then
        echo '{}' > "$STATUS_FILE"
        ok "Fixed corrupted system_status.json"
    else
        ok "system_status.json is valid"
    fi
else
    echo '{}' > "$STATUS_FILE"
    ok "Created system_status.json"
fi

# ══════════════════════════════════════════════════════════════════════
# 6. Disable Unattended-Upgrades
# ══════════════════════════════════════════════════════════════════════
step "7/11  Disable Unattended-Upgrades"

# Stop and mask the service
if systemctl is-active --quiet unattended-upgrades 2>/dev/null; then
    sudo systemctl stop unattended-upgrades
fi
sudo systemctl disable unattended-upgrades 2>/dev/null || true
sudo systemctl mask unattended-upgrades 2>/dev/null || true

# Kill apt periodic tasks
sudo tee /etc/apt/apt.conf.d/20auto-upgrades > /dev/null << EOF
APT::Periodic::Update-Package-Lists "0";
APT::Periodic::Unattended-Upgrade "0";
APT::Periodic::Download-Upgradeable-Packages "0";
APT::Periodic::AutocleanInterval "0";
EOF

# Kill apt-daily timers
sudo systemctl disable apt-daily.timer 2>/dev/null || true
sudo systemctl disable apt-daily-upgrade.timer 2>/dev/null || true
sudo systemctl stop apt-daily.timer 2>/dev/null || true
sudo systemctl stop apt-daily-upgrade.timer 2>/dev/null || true

ok "Unattended-upgrades disabled and masked"
ok "APT periodic tasks disabled"
ok "apt-daily timers disabled"

# ══════════════════════════════════════════════════════════════════════
# 7. Cap System Logs
# ══════════════════════════════════════════════════════════════════════
step "8/11  Log Limits"

# Journald
sudo mkdir -p /etc/systemd/journald.conf.d
sudo tee /etc/systemd/journald.conf.d/limits.conf > /dev/null << EOF
[Journal]
SystemMaxUse=200M
SystemKeepFree=500M
MaxRetentionSec=7day
EOF
sudo systemctl restart systemd-journald
ok "Journald capped at 200M / 7 days"

# Syslog
sudo tee /etc/logrotate.d/rsyslog-custom > /dev/null << EOF
/var/log/syslog {
    rotate 3
    daily
    maxsize 50M
    compress
    missingok
    notifempty
}
EOF
ok "Syslog rotation capped at 50M / 3 rotations"

# ══════════════════════════════════════════════════════════════════════
# 8. Systemd Service
# ══════════════════════════════════════════════════════════════════════
step "9/11  Systemd Service"

sudo tee /etc/systemd/system/${SERVICE_NAME}.service > /dev/null << EOF
[Unit]
Description=Rank Momentum Trading Service
After=network.target

[Service]
Type=simple
User=$USER
WorkingDirectory=$INSTALL_DIR
ExecStart=$VENV_DIR/bin/python $BACKEND_DIR/trading_automation_service.py
Restart=always
RestartSec=5
TimeoutStopSec=30
StandardOutput=journal
StandardError=journal
SyslogIdentifier=$SERVICE_NAME

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable "$SERVICE_NAME"
ok "Service '$SERVICE_NAME' created and enabled"

# ══════════════════════════════════════════════════════════════════════
# 9. Maintenance Cron
# ══════════════════════════════════════════════════════════════════════
step "10/11  Maintenance Cron"

MAINT_SCRIPT="$SCRIPTS_DIR/maintenance.sh"
CRON_LINE="30 19 * * * $MAINT_SCRIPT --keep 7 >> /tmp/maintenance.log 2>&1"

if crontab -l 2>/dev/null | grep -qF "maintenance.sh"; then
    ok "Maintenance cron already exists"
else
    (crontab -l 2>/dev/null; echo "$CRON_LINE") | crontab -
    ok "Added daily maintenance cron (01:00 IST / 19:30 UTC)"
fi

# ══════════════════════════════════════════════════════════════════════
# 10. Start the Bot
# ══════════════════════════════════════════════════════════════════════
step "11/11  Start Trading Bot"

sudo systemctl restart "$SERVICE_NAME"
sleep 2

if systemctl is-active --quiet "$SERVICE_NAME"; then
    ok "Service '$SERVICE_NAME' is RUNNING"
else
    fail "Service failed to start — check: sudo journalctl -fu $SERVICE_NAME"
fi

# ══════════════════════════════════════════════════════════════════════
# Final Report
# ══════════════════════════════════════════════════════════════════════
echo ""
echo -e "${CYAN}══════════════════════════════════════════${NC}"
echo -e "${CYAN}  VERIFICATION${NC}"
echo -e "${CYAN}══════════════════════════════════════════${NC}"

echo -n "  Trading service:      "
systemctl is-active --quiet "$SERVICE_NAME" && echo -e "${GREEN}RUNNING ✓${NC}" || echo -e "${RED}STOPPED ✗${NC}"

echo -n "  unattended-upgrades:  "
systemctl is-active --quiet unattended-upgrades 2>/dev/null && echo -e "${RED}ACTIVE ✗${NC}" || echo -e "${GREEN}DISABLED ✓${NC}"

echo -n "  apt-daily.timer:      "
systemctl is-active --quiet apt-daily.timer 2>/dev/null && echo -e "${RED}ACTIVE ✗${NC}" || echo -e "${GREEN}DISABLED ✓${NC}"

echo -n "  journald limits:      "
[[ -f /etc/systemd/journald.conf.d/limits.conf ]] && echo -e "${GREEN}SET ✓${NC}" || echo -e "${RED}MISSING ✗${NC}"

echo -n "  maintenance cron:     "
crontab -l 2>/dev/null | grep -qF "maintenance.sh" && echo -e "${GREEN}SET ✓${NC}" || echo -e "${RED}MISSING ✗${NC}"

echo -n "  credentials.json:     "
if [[ -f "$CREDS_FILE" ]] && ! grep -q "<UPSTOX_API_KEY>" "$CREDS_FILE" 2>/dev/null; then
    echo -e "${GREEN}CONFIGURED ✓${NC}"
else
    echo -e "${YELLOW}PLACEHOLDER (add via frontend) !${NC}"
fi

echo ""
echo -e "  ${CYAN}Disk:${NC}    $(df -h / | tail -1 | awk '{printf "%s used / %s total (%s)", $3, $2, $5}')"
echo ""

echo -e "${GREEN}══════════════════════════════════════════${NC}"
echo -e "${GREEN}  Deploy complete!${NC}"
echo -e "${GREEN}══════════════════════════════════════════${NC}"
echo ""
echo "  View logs:     sudo journalctl -fu $SERVICE_NAME"
echo "  Restart:       sudo systemctl restart $SERVICE_NAME"
echo "  Stop:          sudo systemctl stop $SERVICE_NAME"
echo ""
echo "  Add credentials via the frontend Settings page,"
echo "  then restart the service."
echo ""
