"""
shutdown — signal handling and graceful shutdown sequencing.

Flow:
  1. register_signal_handlers: binds SIGINT + SIGTERM to set is_running=False.
  2. graceful_shutdown: called after main loop exits.
     a. EOD exit all active positions.
     b. Save session state to disk.
     c. Write final system_status.json.
     d. Print session runtime summary.
"""

import json
import signal
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Dict, Any

_IST = ZoneInfo("Asia/Kolkata")


def register_signal_handlers(state: Dict[str, Any]) -> None:
    def _handler(signum, frame):
        state["system"]["is_running"]                = False
        state["system"]["explicit_shutdown_requested"] = True

    signal.signal(signal.SIGINT,  _handler)
    signal.signal(signal.SIGTERM, _handler)


def graceful_shutdown(state: Dict[str, Any]) -> None:
    print("\n[SYS] Shutting down...")

    # 1. Exit all active positions
    try:
        from utils.eod_exit import exit_all_positions_eod
        closed = exit_all_positions_eod(state)
        if closed:
            time.sleep(1)  # Brief wait for broker acknowledgment
    except Exception as e:
        print(f"[SYS] Exit positions error: {e}")

    # 2. Save session state
    try:
        from utils.session_restore import save_session_state
        save_session_state(state)
    except Exception as e:
        print(f"[SYS] Save session error: {e}")

    # 3. Prepare downloadable artifacts (JSON/CSV/XLSX best effort)
    try:
        from utils.artifacts import prepare_session_artifacts
        artifacts = prepare_session_artifacts(state, reason="shutdown")
        print(
            f"[SYS] Artifacts ready: {artifacts.get('artifacts_dir')} "
            f"(manifest={artifacts.get('manifest')})"
        )
    except Exception as e:
        print(f"[SYS] Artifacts error: {e}")

    # 4. Final system status file
    try:
        _write_final_status(state)
    except Exception as e:
        print(f"[SYS] Status write error: {e}")

    # 5. Runtime summary
    _print_summary(state)


def _write_final_status(state: Dict[str, Any]) -> None:
    root = Path(state["config"]["paths"].get("root", "."))

    with state["locks"]["positions"]:
        all_pos = state["positions"]["positions"]
        active  = sum(1 for p in all_pos if p.get("position_details", {}).get("status") == "ACTIVE")
        closed  = sum(1 for p in all_pos if p.get("position_details", {}).get("status") == "CLOSED")
        pnl     = dict(state["positions"]["pnl"])

    now     = time.time()
    now_ist = datetime.fromtimestamp(now, tz=_IST).strftime("%Y-%m-%d %H:%M:%S")
    started = state["system"].get("session_started_at", now)

    status = {
        "is_running":       False,
        "shutdown_at":      now,
        "shutdown_at_ist":  now_ist,
        "runtime_seconds":  int(now - started),
        "session_date":     state["system"].get("session_date", ""),
        "mode":             state["config"].get("strategy", {}).get("trading_mode", {}).get("mode", "paper"),
        "instance_id":      state["config"].get("api_server", {}).get("instance_id", "local"),
        "active_positions": active,
        "closed_positions": closed,
        "pnl":              pnl,
    }

    with open(root / "system_status.json", "w") as f:
        json.dump(status, f, indent=2)


def _print_summary(state: Dict[str, Any]) -> None:
    started = state["system"].get("session_started_at", time.time())
    runtime = int(time.time() - started)

    with state["locks"]["positions"]:
        all_pos = state["positions"]["positions"]
        pnl     = state["positions"]["pnl"]
        stats   = state["positions"]["stats"]
        active  = sum(1 for p in all_pos if p.get("position_details", {}).get("status") == "ACTIVE")
        closed  = sum(1 for p in all_pos if p.get("position_details", {}).get("status") == "CLOSED")

    total_pnl  = pnl.get("total", 0.0)
    win_rate   = stats.get("win_rate", 0.0)
    mode       = state["config"].get("strategy", {}).get("trading_mode", {}).get("mode", "paper")

    print(
        f"\n  Runtime    : {runtime // 60}m {runtime % 60}s"
        f"\n  Mode       : {mode.upper()}"
        f"\n  Closed     : {closed}  |  Remaining: {active}"
        f"\n  Total PnL  : ₹{total_pnl:,.2f}"
        f"\n  Win Rate   : {win_rate:.1f}%"
        f"\n  Shutdown   : {datetime.now().strftime('%H:%M:%S')}"
    )
