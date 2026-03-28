"""
schedule_service — keeps infrastructure online while enforcing trading windows.

Responsibilities:
  - Set system.market_status from market-day + session timing rules.
  - Enforce system.trading_active based on schedule and manual pause.
  - Trigger one daily square-off pass at timing.square_off_time.
  - Apply one daily trading pause at timing.auto_shutdown_time.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo
from typing import Dict, Any, Tuple

from loguru import logger
from utils.eod_exit import exit_all_positions_eod
from utils.market_calendar import is_trading_day, get_market_timings

IST = ZoneInfo("Asia/Kolkata")
_log = logger.bind(module="SCHED")


def start_schedule_service(state: Dict[str, Any]) -> bool:
    """Start the schedule controller thread."""
    _apply_market_window(state, datetime.now(IST))

    threading.Thread(
        target=_schedule_loop,
        name="Schedule",
        args=(state,),
        daemon=True,
    ).start()
    _log.info("Schedule service started")
    return True


def _schedule_loop(state: Dict[str, Any]) -> None:
    last_squareoff_date = None
    last_shutdown_date = None
    last_status = None
    last_trading_active = None

    while state["system"]["is_running"]:
        try:
            now = datetime.now(IST)
            status, trading_active = _apply_market_window(state, now)

            if status != last_status or trading_active != last_trading_active:
                _log.info(f"{status} | trading_active={trading_active}")
                last_status = status
                last_trading_active = trading_active

            timing = state.get("config", {}).get("timing", {})
            square_off_time = _parse_hms(
                timing.get("square_off_time", "15:20:00"),
                dt_time(15, 20, 0),
            )
            auto_shutdown_time = _parse_hms(
                timing.get("auto_shutdown_time", "15:45:00"),
                dt_time(15, 45, 0),
            )

            today = now.date()
            now_t = now.time()

            if is_trading_day(state) and now_t >= square_off_time and last_squareoff_date != today:
                closed = exit_all_positions_eod(state)
                last_squareoff_date = today
                _log.info(f"Square-off pass completed | closed_positions={closed}")

            if now_t >= auto_shutdown_time and last_shutdown_date != today:
                _set_system_field(state, "trading_active", False)
                last_shutdown_date = today
                _log.info(f"Auto-shutdown window reached ({auto_shutdown_time}) — trading paused")
                # End the session so daily_scheduler can reset for the next day
                ds_cfg = state.get("config", {}).get("daily_scheduler", {})
                if ds_cfg.get("enabled", False):
                    _set_system_field(state, "is_running", False)
                    _log.info("Daily scheduler mode — setting is_running=False for end-of-day reset")

            state["system"]["heartbeats"]["schedule"] = time.time()

        except Exception as e:
            _log.error(f"ERROR: {e}")

        time.sleep(1.0)


def _apply_market_window(state: Dict[str, Any], now: datetime) -> Tuple[str, bool]:
    status = _compute_market_status(state, now.time())
    manual_pause = bool(state.get("system", {}).get("manual_pause", False))
    trading_active = status == "OPEN" and not manual_pause

    _set_system_field(state, "market_status", status)
    _set_system_field(state, "trading_active", trading_active)
    return status, trading_active


def _compute_market_status(state: Dict[str, Any], now_t: dt_time) -> str:
    if not is_trading_day(state):
        reason = str(state.get("system", {}).get("market_day", {}).get("reason", "HOLIDAY")).upper()
        return "WEEKEND" if reason == "WEEKEND" else "HOLIDAY"

    open_str, close_str = get_market_timings(state)
    market_open = _parse_hms(open_str, dt_time(9, 15, 0))
    market_close = _parse_hms(close_str, dt_time(15, 30, 0))

    if now_t < market_open:
        return "PRE_OPEN"
    if market_open <= now_t <= market_close:
        return "OPEN"
    return "CLOSED"


def _parse_hms(value: str, fallback: dt_time) -> dt_time:
    try:
        h, m, s = map(int, str(value).split(":"))
        return dt_time(h, m, s)
    except Exception:
        return fallback


def _set_system_field(state: Dict[str, Any], key: str, value: Any) -> None:
    lock = state.get("locks", {}).get("system")
    if lock:
        with lock:
            state.setdefault("system", {})[key] = value
    else:
        state.setdefault("system", {})[key] = value

