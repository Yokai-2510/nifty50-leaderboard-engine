"""
session_restore — persists and restores trading session state across restarts.

Flow:
  Resume path:
    1. restore_session reads session_state.json from today's data/{date}/ dir.
    2. If date matches and resume_on_restart is true, loads active/closed positions
       and signal stats back into SSOT state.
  Save path:
    3. save_session_state serializes current positions/signals to session_state.json.
       Called periodically by background_service or on position events.

Config keys (system_configs.json → resume):
  resume_on_restart        — bool; restore positions/signals on startup if same date.
  close_positions_on_startup — bool; close open broker positions at system_checkup.
                               (handled in system_checkup.py, key lives here for docs)

Functions:
  restore_session     — loads past session into SSOT; call after instruments are mapped.
  save_session_state  — writes current positions/signals to disk; safe to call anytime.

Notes:
  - Session file lives at data/{date}/session_state.json (sibling of logs/ and snapshots/).
  - Locks are acquired per-section; do not hold across blocking I/O.
  - signal_queue is runtime-only and is never restored (signals are re-generated).
"""

import json
import queue
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Dict, Any

_IST = ZoneInfo("Asia/Kolkata")

from loguru import logger
from utils.initialize_state import create_positions_stats_template


def restore_session(state: Dict[str, Any]) -> None:
    # Load previous positions/signals from disk if resume_on_restart is enabled.
    log = logger.bind(module="RESTORE")

    resume_cfg = state["config"].get("resume", {})
    if not resume_cfg.get("resume_on_restart", False):
        return

    session_file = _session_file(state)
    if not session_file.exists():
        log.info("No previous session state found — starting fresh")
        return

    try:
        with open(session_file) as f:
            saved = json.load(f)

        saved_date = saved.get("date", "")
        today      = state["system"]["session_date"]

        if saved_date != today:
            log.info(f"Previous session date {saved_date} ≠ today {today} — starting fresh")
            return

        positions    = saved.get("positions",    [])
        pnl          = saved.get("pnl",          {})
        stats        = saved.get("stats",         {})
        sig_stats    = saved.get("signal_stats",  {})
        summary_rows = saved.get("summary_rows",  [])

        with state["locks"]["positions"]:
            state["positions"]["positions"] = positions
            state["positions"]["resume_queue"] = queue.Queue()
            if pnl:
                state["positions"]["pnl"].update(pnl)
            merged_stats = create_positions_stats_template()
            if isinstance(stats, dict):
                merged_stats.update(stats)
            state["positions"]["stats"] = merged_stats

        with state["locks"]["signals"]:
            if sig_stats:
                state["signals"]["stats"].update(sig_stats)
            if summary_rows:
                state["signals"]["summary_rows"] = summary_rows

        # Rebuild portfolio stats from restored positions
        _rebuild_portfolio_stats(state)

        active_count = sum(1 for p in positions if p.get("position_details", {}).get("status") == "ACTIVE")
        closed_count = sum(1 for p in positions if p.get("position_details", {}).get("status") == "CLOSED")
        log.success(
            f"Session restored — {active_count} active, {closed_count} closed positions, "
            f"{len(summary_rows)} overtake events"
        )

        # Live mode: reconcile with broker
        mode = state["config"].get("strategy", {}).get("trading_mode", {}).get("mode", "paper")
        if mode == "live" and active_count > 0:
            _reconcile_with_broker(state, log)
        if active_count > 0:
            _queue_active_positions_for_resume(state)
            log.info(f"Queued {active_count} ACTIVE position(s) for monitoring resume")

    except Exception as e:
        log.warning(f"Could not restore session state: {e} — starting fresh")


def save_session_state(state: Dict[str, Any]) -> None:
    # Serialise current positions and signal stats to session_state.json.
    try:
        with state["locks"]["positions"]:
            positions = list(state["positions"]["positions"])
            pnl       = dict(state["positions"]["pnl"])
            stats     = dict(state["positions"]["stats"])

        with state["locks"]["signals"]:
            sig_stats    = dict(state["signals"]["stats"])
            summary_rows = list(state["signals"].get("summary_rows", []))

        payload = {
            "date":         state["system"]["session_date"],
            "saved_at":     datetime.now(_IST).isoformat(timespec="seconds"),
            "positions":    positions,
            "pnl":          pnl,
            "stats":        stats,
            "signal_stats": sig_stats,
            "summary_rows": summary_rows,
        }

        session_file = _session_file(state)
        session_file.parent.mkdir(parents=True, exist_ok=True)

        with open(session_file, "w") as f:
            json.dump(payload, f, indent=2, default=str)

    except Exception as e:
        logger.bind(module="RESTORE").warning(f"Could not save session state: {e}")


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _rebuild_portfolio_stats(state: Dict[str, Any]) -> None:
    """Rebuild PnL and stats from existing positions after restore."""
    with state["locks"]["positions"]:
        all_pos = state["positions"]["positions"]

        active = [p for p in all_pos if p.get("position_details", {}).get("status") == "ACTIVE"]
        closed = [p for p in all_pos if p.get("position_details", {}).get("status") == "CLOSED"]

        realized = sum(p.get("position_stats", {}).get("final_pnl", 0.0) for p in closed)
        unrealized = sum(p.get("position_stats", {}).get("pnl", 0.0) for p in active)
        state["positions"]["pnl"]["realized"] = round(realized, 2)
        state["positions"]["pnl"]["unrealized"] = round(unrealized, 2)
        state["positions"]["pnl"]["total"]    = round(realized + unrealized, 2)

        wins   = [p for p in closed if p.get("position_details", {}).get("outcome") == "WIN"]
        losses = [p for p in closed if p.get("position_details", {}).get("outcome") == "LOSS"]

        total_closed = len(closed)
        stats = state["positions"]["stats"]
        stats["avg_holding_time_seconds"] = round(
            sum(p.get("position_stats", {}).get("holding_time_seconds", 0.0) for p in closed) / total_closed,
            2,
        ) if total_closed > 0 else 0.0
        stats["win_rate"] = round((len(wins) / total_closed * 100) if total_closed > 0 else 0.0, 2)
        stats["avg_win_pct"] = 0.0
        stats["avg_loss_pct"] = 0.0
        stats["largest_win"] = 0.0
        stats["largest_loss"] = 0.0

        if wins:
            stats["avg_win_pct"] = round(
                sum(p.get("position_stats", {}).get("final_pnl_pct", 0.0) for p in wins) / len(wins), 2
            )
            stats["largest_win"] = round(max(p.get("position_stats", {}).get("final_pnl", 0.0) for p in wins), 2)

        if losses:
            stats["avg_loss_pct"] = round(
                sum(p.get("position_stats", {}).get("final_pnl_pct", 0.0) for p in losses) / len(losses), 2
            )
            stats["largest_loss"] = round(min(p.get("position_stats", {}).get("final_pnl", 0.0) for p in losses), 2)


def _queue_active_positions_for_resume(state: Dict[str, Any]) -> None:
    # ACTIVE positions are reattached to workers through a runtime-only queue.
    with state["locks"]["positions"]:
        resume_queue = queue.Queue()
        active = [
            p for p in state["positions"]["positions"]
            if p.get("position_details", {}).get("status") == "ACTIVE"
        ]
        for position in active:
            resume_queue.put(position)
        state["positions"]["resume_queue"] = resume_queue


def _reconcile_with_broker(state: Dict[str, Any], log) -> None:
    """Live mode: compare ACTIVE positions against broker. Mark stale ones as MANUAL close."""
    try:
        from brokers.upstox.positions import get_positions

        headers = state["config"].get("headers", {})
        timeout = state["config"].get("api", {}).get("position_sync_timeout", 10)

        broker_positions = get_positions(headers, timeout=timeout)
        if broker_positions is None:
            log.warning("Broker reconciliation: could not fetch positions")
            return

        # Build set of tokens with qty > 0
        broker_open = set()
        for bp in broker_positions:
            if bp.get("quantity", 0) > 0:
                broker_open.add(bp.get("instrument_token", ""))

        with state["locks"]["positions"]:
            for p in state["positions"]["positions"]:
                if p.get("position_details", {}).get("status") != "ACTIVE":
                    continue
                token = p.get("instrument_details", {}).get("instrument_token", "")
                if token and token not in broker_open:
                    symbol = p.get("instrument_details", {}).get("symbol", "?")
                    log.warning(f"Reconciliation: {symbol} ({token}) not open at broker — marking MANUAL")
                    p["exit_details"]["trigger"] = "MANUAL"

    except Exception as e:
        log.warning(f"Broker reconciliation failed: {e}")


def _session_file(state: Dict[str, Any]) -> Path:
    # Returns path to today's session_state.json (sibling of logs/ dir).
    logs_path = Path(state["config"]["paths"]["logs"])
    return logs_path.parent / "session_state.json"
