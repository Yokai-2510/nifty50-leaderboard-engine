#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────
# Rank Momentum — One-Time EC2 Server Hardening
#
# Run this ONCE after cloning the repo on a fresh EC2 instance.
# Disables unattended-upgrades, caps journald/syslog, sets up
# daily maintenance cron, and fixes system_status.json if corrupted.
#
# Usage:
#   bash scripts/server_setup.sh
#
# What it does:
#   1. Disables unattended-upgrades (prevents mid-session service kills)
#   2. Caps journald at 200M / 7 days
#   3. Caps syslog rotation at 50M / 3 rotations
#   4. Fixes corrupted system_status.json (empty file → {})
#   5. Sets up daily maintenance cron at 01:00 IST (19:30 UTC)
#   6. Reports disk usage
#
# Safe to run multiple times — all operations are idempotent.
# ──────────────────────────────────────────────────────────────────────

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
BACKEND_DIR="$(cd "$SCRIPT_DIR/../Backend" && pwd)"

echo "============================================="
echo "  Rank Momentum — Server Setup"
echo "============================================="
echo ""

# ── 1. Disable unattended-upgrades ──────────────────────────────────
echo "--- 1. Disabling unattended-upgrades ---"

# Stop and disable the service
if systemctl is-active --quiet unattended-upgrades 2>/dev/null; then
    sudo systemctl stop unattended-upgrades
    echo "  Stopped unattended-upgrades service"
fi
sudo systemctl disable unattended-upgrades 2>/dev/null && echo "  Disabled unattended-upgrades service" || true
sudo systemctl mask unattended-upgrades 2>/dev/null && echo "  Masked unattended-upgrades service" || true

# Disable the apt periodic timers
sudo tee /etc/apt/apt.conf.d/20auto-upgrades > /dev/null << EOF
APT::Periodic::Update-Package-Lists "0";
APT::Periodic::Unattended-Upgrade "0";
APT::Periodic::Download-Upgradeable-Packages "0";
APT::Periodic::AutocleanInterval "0";
EOF
echo "  Disabled all APT periodic tasks"

# Also disable the apt-daily timers (belt and suspenders)
sudo systemctl disable apt-daily.timer 2>/dev/null || true
sudo systemctl disable apt-daily-upgrade.timer 2>/dev/null || true
sudo systemctl stop apt-daily.timer 2>/dev/null || true
sudo systemctl stop apt-daily-upgrade.timer 2>/dev/null || true
echo "  Disabled apt-daily timers"
echo ""

# ── 2. Cap journald log size ────────────────────────────────────────
echo "--- 2. Capping journald logs (200M / 7 days) ---"
sudo mkdir -p /etc/systemd/journald.conf.d
sudo tee /etc/systemd/journald.conf.d/limits.conf > /dev/null << EOF
[Journal]
SystemMaxUse=200M
SystemKeepFree=500M
MaxRetentionSec=7day
EOF
sudo systemctl restart systemd-journald
echo "  Journald limits applied and restarted"
echo ""

# ── 3. Cap syslog rotation ──────────────────────────────────────────
echo "--- 3. Capping syslog rotation (50M / 3 rotations) ---"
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
echo "  Syslog logrotate config written"
echo ""

# ── 4. Fix corrupted system_status.json ──────────────────────────────
echo "--- 4. Checking system_status.json ---"
STATUS_FILE="$BACKEND_DIR/source/system_status.json"
if [[ -f "$STATUS_FILE" ]]; then
    # Check if file is empty or not valid JSON
    if [[ ! -s "$STATUS_FILE" ]] || ! python3 -c "import json; json.load(open('$STATUS_FILE'))" 2>/dev/null; then
        echo '{}' > "$STATUS_FILE"
        echo "  Fixed corrupted system_status.json (was empty/invalid → {})"
    else
        echo "  system_status.json is valid"
    fi
else
    echo '{}' > "$STATUS_FILE"
    echo "  Created system_status.json"
fi
echo ""

# ── 5. Set up daily maintenance cron ─────────────────────────────────
echo "--- 5. Setting up daily maintenance cron ---"
MAINT_SCRIPT="$SCRIPT_DIR/maintenance.sh"
CRON_LINE="30 19 * * * $MAINT_SCRIPT --keep 7 >> /tmp/maintenance.log 2>&1"

# Check if cron entry already exists
if crontab -l 2>/dev/null | grep -qF "maintenance.sh"; then
    echo "  Maintenance cron already exists — skipping"
else
    # Add to existing crontab (or create new one)
    (crontab -l 2>/dev/null; echo "$CRON_LINE") | crontab -
    echo "  Added daily maintenance cron (01:00 IST / 19:30 UTC)"
fi
echo ""

# ── 6. Disk usage report ─────────────────────────────────────────────
echo "--- 6. Disk usage ---"
df -h / | tail -1 | awk '{printf "  Disk:  %s used / %s total (%s)\n", $3, $2, $5}'
if [[ -d "$BACKEND_DIR/data" ]]; then
    echo "  Data:  $(du -sh "$BACKEND_DIR/data" 2>/dev/null | cut -f1)"
fi
echo "  Syslog: $(du -sh /var/log/syslog 2>/dev/null | cut -f1 || echo 'N/A')"
echo "  Journal: $(sudo journalctl --disk-usage 2>/dev/null | grep -oP '[\d.]+[KMGT]' || echo 'N/A')"
echo ""

# ── 7. Verify ─────────────────────────────────────────────────────────
echo "--- 7. Verification ---"
echo -n "  unattended-upgrades: "
if systemctl is-active --quiet unattended-upgrades 2>/dev/null; then
    echo "STILL ACTIVE (warning!)"
else
    echo "DISABLED ✓"
fi

echo -n "  apt-daily.timer: "
if systemctl is-active --quiet apt-daily.timer 2>/dev/null; then
    echo "STILL ACTIVE (warning!)"
else
    echo "DISABLED ✓"
fi

echo -n "  journald limits: "
if [[ -f /etc/systemd/journald.conf.d/limits.conf ]]; then
    echo "SET ✓"
else
    echo "MISSING"
fi

echo -n "  maintenance cron: "
if crontab -l 2>/dev/null | grep -qF "maintenance.sh"; then
    echo "SET ✓"
else
    echo "MISSING"
fi

echo ""
echo "============================================="
echo "  Server setup complete."
echo "  Run 'sudo apt update && sudo apt upgrade -y'"
echo "  manually on weekends to keep packages current."
echo "============================================="
