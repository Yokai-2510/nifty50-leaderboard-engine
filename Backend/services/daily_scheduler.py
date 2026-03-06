"""
daily_scheduler -- two-phase daily lifecycle for the trading system.

When daily_scheduler.enabled=true in system_configs.json, replaces the
single-shot main() call with a repeating daily loop:

  Phase 1 (08:00 IST):  Pre-market checks -- auth, data fetches, connectivity.
  Phase 2 (market_open - 30 min):  Start the full trading session, skipping
                                    all fetches since Phase 1 already did them.

If Phase 1 fails, the day is marked no-trade and Phase 2 is skipped.
If auto_continue_daily=true, the cycle repeats the next calendar day.
If auto_continue_daily=false, the scheduler stops after one day.

The scheduler stores its phase in state["system"]["scheduler_phase"]:
  IDLE         -- waiting for next premarket window
  PHASE_1      -- running premarket checks
  PHASE_1_DONE -- checks passed, waiting for trading start time
  PHASE_1_FAIL -- checks failed, skipping today
  PHASE_2      -- trading session running
  STOPPED      -- scheduler disabled or auto_continue_daily=false after one day

Public:
  run_daily_scheduler(state) -- blocking loop; called from trading_automation_service
"""

import time
import threading
from datetime import datetime, timedelta, time as dt_time
from zoneinfo import ZoneInfo
from typing import Dict, Any, Optional
from loguru import logger

IST = ZoneInfo("Asia/Kolkata")


def run_daily_scheduler(state: Dict[str, Any]) -> None:
    """Blocking daily lifecycle loop. Runs until is_running=False."""
    log = logger.bind(module="SCHED_DAILY")

    ds_cfg = state.get("config", {}).get("daily_scheduler", {})
    if not ds_cfg.get("enabled", False):
        log.info("Daily scheduler disabled -- falling back to single-shot main()")
        from services.orchestrator import main
        main()
        return

    log.success("Daily scheduler started")
    _set_phase(state, "IDLE")

    while state["system"]["is_running"]:
        now = datetime.now(IST)
        ds_cfg = state.get("config", {}).get("daily_scheduler", {})  # re-read for live changes

        premarket_time = _get_premarket_time(ds_cfg, state)
        trading_start_time = _get_trading_start_time(ds_cfg, state)
        shutdown_time = _get_shutdown_time(ds_cfg, state)

        phase = state["system"].get("scheduler_phase", "IDLE")

        # --- IDLE: wait for premarket time ---
        if phase == "IDLE":
            if now.time() >= premarket_time and now.time() < trading_start_time:
                _set_phase(state, "PHASE_1")
                log.info(f"Phase 1 triggered at {now.strftime('%H:%M:%S')}")
            elif now.time() >= trading_start_time and now.time() < shutdown_time:
                # Missed Phase 1 window but still before shutdown -- run Phase 1 now
                _set_phase(state, "PHASE_1")
                log.warning("Missed Phase 1 window -- running checks now before trading")

        # --- PHASE 1: run premarket checks ---
        elif phase == "PHASE_1":
            log.info("=" * 50)
            log.info("PHASE 1 -- PRE-MARKET CHECKS")
            log.info("=" * 50)
            result = _run_phase_1(state)

            if result["passed"]:
                _set_phase(state, "PHASE_1_DONE")
                state["system"]["preflight_result"] = result
                log.success("Phase 1 PASSED -- waiting for trading start time")
            else:
                _set_phase(state, "PHASE_1_FAIL")
                state["system"]["preflight_result"] = result
                log.error("Phase 1 FAILED -- no trading today")

        # --- PHASE 1 DONE: wait for trading start time ---
        elif phase == "PHASE_1_DONE":
            if now.time() >= trading_start_time:
                _set_phase(state, "PHASE_2")
                log.info(f"Phase 2 triggered at {now.strftime('%H:%M:%S')}")

        # --- PHASE 2: start trading session ---
        elif phase == "PHASE_2":
            log.info("=" * 50)
            log.info("PHASE 2 -- TRADING SESSION")
            log.info("=" * 50)
            _run_phase_2(state)

            # Phase 2 returns when is_running=False or session ends
            if not state["system"]["is_running"]:
                break

            # Session ended naturally (shutdown/square-off)
            _set_phase(state, "IDLE" if ds_cfg.get("auto_continue_daily", True) else "STOPPED")
            if state["system"].get("scheduler_phase") == "STOPPED":
                log.info("Auto-continue disabled -- scheduler stopped")
                break

            # Wait until next day
            _wait_until_next_day(state, log)

        # --- PHASE 1 FAIL: wait until next day ---
        elif phase == "PHASE_1_FAIL":
            if not ds_cfg.get("auto_continue_daily", True):
                _set_phase(state, "STOPPED")
                log.info("Auto-continue disabled -- scheduler stopped after Phase 1 failure")
                break
            _wait_until_next_day(state, log)

        # --- STOPPED ---
        elif phase == "STOPPED":
            break

        time.sleep(5)  # poll interval

    log.info("Daily scheduler exited")


# ---------------------------------------------------------------------------
# Phase runners
# ---------------------------------------------------------------------------

def _run_phase_1(state: Dict[str, Any]) -> dict:
    """Execute all pre-market checks."""
    from utils.premarket_checks import run_premarket_checks
    from utils.initialize_state import initialize_state
    from utils.config_loader import load_configs
    from utils.setup_schema import setup_runtime_schema, clear_today_data
    from utils.logging_setup import setup_logging
    from utils.shutdown import register_signal_handlers

    # Re-initialize configs and dirs for the new day
    load_configs(state)
    setup_runtime_schema(state)
    clear_today_data(state)
    setup_logging(state)
    register_signal_handlers(state)

    # Seed paper capital
    starting = state["config"].get("paper_trading", {}).get("starting_capital", 500000.0)
    with state["locks"]["capital"]:
        state["capital"]["paper"]["starting_capital"] = float(starting)
        state["capital"]["paper"]["current_capital"] = float(starting)

    return run_premarket_checks(state)


def _run_phase_2(state: Dict[str, Any]) -> None:
    """Start the trading session. All fetches were done in Phase 1."""
    from services.orchestrator import start_trading_session
    start_trading_session(state)


# ---------------------------------------------------------------------------
# Timing helpers
# ---------------------------------------------------------------------------

def _get_premarket_time(ds_cfg: dict, state: dict) -> dt_time:
    if ds_cfg.get("use_manual_timings", False):
        return _parse_time(ds_cfg.get("manual_premarket_time", "08:00:00"))
    return _parse_time(ds_cfg.get("premarket_check_time", "08:00:00"))


def _get_trading_start_time(ds_cfg: dict, state: dict) -> dt_time:
    if ds_cfg.get("use_manual_timings", False):
        return _parse_time(ds_cfg.get("manual_trading_start_time", "08:45:00"))

    # Calculate from market_open - offset
    from utils.market_calendar import get_market_timings
    open_str, _ = get_market_timings(state)
    offset_min = ds_cfg.get("trading_start_offset_minutes", 30)

    try:
        h, m, s = map(int, open_str.split(":"))
        open_dt = datetime.now(IST).replace(hour=h, minute=m, second=s, microsecond=0)
        start_dt = open_dt - timedelta(minutes=offset_min)
        return start_dt.time()
    except Exception:
        return dt_time(8, 45, 0)


def _get_shutdown_time(ds_cfg: dict, state: dict) -> dt_time:
    if ds_cfg.get("use_manual_timings", False):
        return _parse_time(ds_cfg.get("manual_auto_shutdown_time", "15:45:00"))
    return _parse_time(
        state.get("config", {}).get("timing", {}).get("auto_shutdown_time", "15:45:00")
    )


def _parse_time(value: str) -> dt_time:
    try:
        h, m, s = map(int, str(value).split(":"))
        return dt_time(h, m, s)
    except Exception:
        return dt_time(8, 0, 0)


def _set_phase(state: Dict[str, Any], phase: str) -> None:
    lock = state.get("locks", {}).get("system")
    if lock:
        with lock:
            state["system"]["scheduler_phase"] = phase
    else:
        state["system"]["scheduler_phase"] = phase


def _wait_until_next_day(state: Dict[str, Any], log) -> None:
    """Sleep until midnight + a small buffer, checking is_running every 30s."""
    now = datetime.now(IST)
    tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=30, microsecond=0)
    wait_secs = (tomorrow - now).total_seconds()

    log.info(f"Waiting {wait_secs/3600:.1f}h until next day cycle")
    _set_phase(state, "IDLE")

    while state["system"]["is_running"]:
        now = datetime.now(IST)
        if now >= tomorrow:
            break
        time.sleep(30)
