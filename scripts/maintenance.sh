#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────
# Rank Momentum — Periodic Maintenance Script
#
# Cleans up old logs, data directories, and system journal entries.
# Safe to run daily via cron. Does NOT touch today's data.
#
# Usage:
#   bash scripts/maintenance.sh              # default: keep 7 days
#   bash scripts/maintenance.sh --keep 3     # keep only 3 days
#   bash scripts/maintenance.sh --dry-run    # show what would be deleted
#
# Cron example (run daily at 01:00 IST):
#   0 1 * * * /home/ubuntu/trade_backend/scripts/maintenance.sh >> /tmp/maintenance.log 2>&1
# ──────────────────────────────────────────────────────────────────────

set -euo pipefail

# ── Config ──────────────────────────────────────────────────────────
KEEP_DAYS=7
DRY_RUN=false
BACKEND_DIR="$(cd "$(dirname "$0")/../Backend" && pwd)"
DATA_DIR="$BACKEND_DIR/data"
LOG_DIR="$BACKEND_DIR/logs"

# ── Parse args ──────────────────────────────────────────────────────
while [[ $# -gt 0 ]]; do
  case "$1" in
    --keep)  KEEP_DAYS="$2"; shift 2 ;;
    --dry-run) DRY_RUN=true; shift ;;
    *) echo "Unknown arg: $1"; exit 1 ;;
  esac
done

TODAY=$(date +%Y-%m-%d)
CUTOFF=$(date -d "$KEEP_DAYS days ago" +%Y-%m-%d 2>/dev/null || date -v-${KEEP_DAYS}d +%Y-%m-%d)

echo "=== Rank Momentum Maintenance ==="
echo "Date:       $TODAY"
echo "Keep days:  $KEEP_DAYS (cutoff: $CUTOFF)"
echo "Dry run:    $DRY_RUN"
echo ""

# ── 1. Clean old date-based data directories ───────────────────────
echo "--- Data directories ---"
if [[ -d "$DATA_DIR" ]]; then
  for dir in "$DATA_DIR"/????-??-??; do
    [[ -d "$dir" ]] || continue
    dirname=$(basename "$dir")
    if [[ "$dirname" < "$CUTOFF" ]]; then
      echo "  DELETE: $dirname"
      if [[ "$DRY_RUN" == "false" ]]; then
        rm -rf "$dir"
      fi
    else
      echo "  KEEP:   $dirname"
    fi
  done
else
  echo "  (no data directory found)"
fi
echo ""

# ── 2. Clean old application log files ─────────────────────────────
echo "--- Application logs ---"
if [[ -d "$LOG_DIR" ]]; then
  find "$LOG_DIR" -type f -name "*.log" -mtime +"$KEEP_DAYS" | while read -r f; do
    echo "  DELETE: $(basename "$f")"
    if [[ "$DRY_RUN" == "false" ]]; then
      rm -f "$f"
    fi
  done
  # Also clean rotated logs
  find "$LOG_DIR" -type f -name "*.log.*" -mtime +"$KEEP_DAYS" | while read -r f; do
    echo "  DELETE: $(basename "$f")"
    if [[ "$DRY_RUN" == "false" ]]; then
      rm -f "$f"
    fi
  done
else
  echo "  (no logs directory found)"
fi
echo ""

# ── 3. Compact system journal (if running on EC2 with systemd) ─────
echo "--- System journal ---"
if command -v journalctl &>/dev/null; then
  if [[ "$DRY_RUN" == "false" ]]; then
    sudo journalctl --vacuum-time="${KEEP_DAYS}d" 2>/dev/null || echo "  (journalctl vacuum skipped — no sudo or not systemd)"
  else
    echo "  Would run: journalctl --vacuum-time=${KEEP_DAYS}d"
  fi
else
  echo "  (journalctl not available)"
fi
echo ""

# ── 4. Clean old session_state.json backups ────────────────────────
echo "--- Session state backups ---"
for f in "$BACKEND_DIR"/session_state.json.bak*; do
  [[ -f "$f" ]] || continue
  echo "  DELETE: $(basename "$f")"
  if [[ "$DRY_RUN" == "false" ]]; then
    rm -f "$f"
  fi
done
echo ""

# ── 5. Report disk usage ──────────────────────────────────────────
echo "--- Disk usage ---"
if [[ -d "$DATA_DIR" ]]; then
  echo "  Data:  $(du -sh "$DATA_DIR" 2>/dev/null | cut -f1)"
fi
if [[ -d "$LOG_DIR" ]]; then
  echo "  Logs:  $(du -sh "$LOG_DIR" 2>/dev/null | cut -f1)"
fi
df -h / 2>/dev/null | tail -1 | awk '{printf "  Disk:  %s used / %s total (%s)\n", $3, $2, $5}'
echo ""
echo "=== Done ==="
