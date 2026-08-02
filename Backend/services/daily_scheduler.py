"""
daily_scheduler -- two-phase daily lifecycle for the trading system.

When daily_scheduler.enabled=true in system_configs.json, replaces the
single-shot main() call with a repeating daily loop:

  Phase 1 (premarket_check_time IST):  Fresh auth, fresh data fetches, API check.
  Phase 2 (market_open - offset):      Start the full trading session.

The service waits in IDLE until premarket_check_time to ensure fresh tokens
and data. If the service starts after premarket_check_time, Phase 1 runs
immediately (fresh auth is guaranteed because cached tokens expire at 03:30).

Phase flow per day:
  IDLE -> PHASE_1 -> PHASE_1_DONE -> PHASE_2 -> (reset) -> IDLE (next day)
  IDLE -> PHASE_1 -> PHASE_1_FAIL -> (wait) -> IDLE (next day)

The scheduler runs indefinitely (auto_continue_daily=true) until an
explicit shutdown (SIGTERM / /control/shutdown / /control/restart).
It does NOT exit on a normal end-of-day close.

Phases stored in state["system"]["scheduler_phase"]:
  SETUP         -- credentials not configured, waiting for frontend setup
  IDLE          -- waiting for premarket window
  PHASE_1       -- running premarket checks
  PHASE_1_DONE  -- checks passed, waiting for trading start time
  PHASE_1_FAIL  -- checks failed, no trading today
  PHASE_2       -- trading session active
  STOPPED       -- auto_continue=false after one day, or explicit stop

Public:
  run_daily_scheduler(state, run_loop_state) -- blocking; called from trading_automation_service
"""

import time
from datetime import datetime, timedelta, time as dt_time
from zoneinfo import ZoneInfo
from typing import Dict, Any
from loguru import logger

IST = ZoneInfo("Asia/Kolkata")

# Log a "waiting" message every N seconds in IDLE to show the process is alive
_IDLE_LOG_INTERVAL = 300  # 5 minutes


def run_daily_scheduler(state: Dict[str, Any], run_loop_state: dict) -> None:
    """
    Blocking daily lifecycle loop.
    Returns only on explicit shutdown or restart request.
    Normal end-of-day resets state and loops for the next day automatically.
    """
    log = logger.bind(module="SCHED_DAILY")

    ds_cfg = state.get("config", {}).get("daily_scheduler", {})
    if not ds_cfg.get("enabled", False):
        log.info("Daily scheduler disabled -- falling back to single-shot main()")
        from services.orchestrator import main
        main()
        return

    log.success("Daily scheduler started")

    # Check if credentials are configured — enter SETUP if not
    if _needs_setup(state):
        _set_phase(state, "SETUP")
        log.warning("Credentials not configured — waiting for setup via frontend")
    else:
        _set_phase(state, "IDLE")

    _active = True          # scheduler-level loop flag (not session-level)
    _last_idle_log = 0.0    # throttle IDLE status messages

    while _active:
        if _scheduler_stop_requested(state, run_loop_state):
            _active = False
            break

        # Re-read config each cycle so live changes take effect
        ds_cfg = state.get("config", {}).get("daily_scheduler", {})
        now = datetime.now(IST)

        premarket_time   = _get_premarket_time(ds_cfg, state)
        trading_start    = _get_trading_start_time(ds_cfg, state)
        market_close     = _get_market_close_time(state)
        entry_cutoff     = _get_entry_cutoff_time(state, market_close)
        phase            = state["system"].get("scheduler_phase", "IDLE")

        # ── SETUP (waiting for credentials) ──────────────────────────────
        if phase == "SETUP":
            # Stay here until /control/validate_creds transitions to IDLE
            if time.time() - _last_idle_log >= _IDLE_LOG_INTERVAL:
                _last_idle_log = time.time()
                log.info("[SETUP] Waiting for credentials — configure via frontend Credentials page")

        # ── IDLE ──────────────────────────────────────────────────────────
        elif phase == "IDLE":
            now_t = now.time()

            if premarket_time <= now_t < trading_start:
                _set_phase(state, "PHASE_1")
                log.info(f"Phase 1 triggered at {now.strftime('%H:%M:%S')}")

            elif trading_start <= now_t < entry_cutoff:
                # Missed the Phase 1 window -- run checks immediately
                _set_phase(state, "PHASE_1")
                log.warning("Missed Phase 1 window -- running checks immediately before trading")

            else:
                # Outside all windows -- log periodically so user sees it's alive
                if time.time() - _last_idle_log >= _IDLE_LOG_INTERVAL:
                    _last_idle_log = time.time()
                    reason = _idle_wait_reason(now_t, premarket_time, entry_cutoff)
                    next_window = _next_premarket_str(now, premarket_time)
                    log.info(f"[IDLE] {reason}; waiting for next premarket window at {next_window} IST "
                             f"| phase={phase} | auto_continue={ds_cfg.get('auto_continue_daily', True)}")

        # ── PHASE 1 ───────────────────────────────────────────────────────
        elif phase == "PHASE_1":
            if now.time() >= entry_cutoff:
                _set_phase(state, "IDLE")
                log.warning("Trading entry window already closed -- skipping Phase 1/Phase 2")
                continue

            log.info("=" * 55)
            log.info("  PHASE 1 -- PRE-MARKET CHECKS")
            log.info("=" * 55)
            result = _run_phase_1(state)

            if result["passed"]:
                state["system"]["preflight_result"] = result
                if datetime.now(IST).time() >= entry_cutoff:
                    _set_phase(state, "IDLE")
                    log.warning("Phase 1 passed, but trading entry window closed -- skipping Phase 2")
                else:
                    _set_phase(state, "PHASE_1_DONE")
                    log.success("Phase 1 PASSED -- waiting for trading start time")
            else:
                _set_phase(state, "PHASE_1_FAIL")
                state["system"]["preflight_result"] = result
                log.error("Phase 1 FAILED -- no trading today")

        # ── PHASE 1 DONE ──────────────────────────────────────────────────
        elif phase == "PHASE_1_DONE":
            if now.time() < trading_start:
                if time.time() - _last_idle_log >= _IDLE_LOG_INTERVAL:
                    _last_idle_log = time.time()
                    log.info(f"[PHASE_1_DONE] Waiting for Phase 2 start at {trading_start} IST")

            elif trading_start <= now.time() < entry_cutoff:
                _set_phase(state, "PHASE_2")
                log.info(f"Phase 2 triggered at {now.strftime('%H:%M:%S')}")
            else:
                _set_phase(state, "IDLE")
                log.warning("Trading entry window already closed -- skipping Phase 2")

        # ── PHASE 2 ───────────────────────────────────────────────────────
        elif phase == "PHASE_2":
            if datetime.now(IST).time() >= entry_cutoff:
                _set_phase(state, "IDLE")
                log.warning("Trading entry window already closed -- refusing to start Phase 2")
                continue

            # Update session_date to today before starting the trading session
            state["system"]["session_date"] = datetime.now(IST).strftime("%Y-%m-%d")
            log.info("=" * 55)
            log.info("  PHASE 2 -- TRADING SESSION STARTING")
            log.info("=" * 55)
            _run_phase_2(state)
            # _run_phase_2 returns when is_running=False (end of session)

            # Explicit shutdown or restart -- propagate out to outer loop
            if _scheduler_stop_requested(state, run_loop_state):
                _active = False
                break

            # Normal daily close: auto_continue logic
            if not ds_cfg.get("auto_continue_daily", True):
                _set_phase(state, "STOPPED")
                log.info("Auto-continue disabled -- scheduler stopped after session")
                _active = False
                break

            log.info("Session ended normally -- resetting for next trading day")
            _reset_for_next_day(state)
            _wait_until_next_day(state, run_loop_state, log)
            if not _active:
                break

        # ── PHASE 1 FAIL ──────────────────────────────────────────────────
        elif phase == "PHASE_1_FAIL":
            if _scheduler_stop_requested(state, run_loop_state):
                _active = False
                break

            if not ds_cfg.get("auto_continue_daily", True):
                _set_phase(state, "STOPPED")
                log.info("Auto-continue disabled -- stopping after Phase 1 failure")
                _active = False
                break

            _reset_for_next_day(state)
            _wait_until_next_day(state, run_loop_state, log)
            if not _active:
                break

        # ── STOPPED ───────────────────────────────────────────────────────
        elif phase == "STOPPED":
            _active = False
            break

        time.sleep(5)

    log.info("Daily scheduler exited")


# ---------------------------------------------------------------------------
# Phase runners
# ---------------------------------------------------------------------------

def _run_phase_1(state: Dict[str, Any]) -> dict:
    """Execute all pre-market checks and set up daily config/dirs."""
    from utils.premarket_checks import run_premarket_checks
    from utils.config_loader import load_configs
    from utils.setup_schema import setup_runtime_schema, clear_today_data
    from utils.logging_setup import setup_logging
    from utils.shutdown import register_signal_handlers

    load_configs(state)
    setup_runtime_schema(state)
    clear_today_data(state)
    setup_logging(state)
    register_signal_handlers(state)

    starting = state["config"].get("paper_trading", {}).get("starting_capital", 500000.0)
    with state["locks"]["capital"]:
        state["capital"]["paper"]["starting_capital"] = float(starting)
        state["capital"]["paper"]["current_capital"] = float(starting)

    return run_premarket_checks(state)


def _run_phase_2(state: Dict[str, Any]) -> None:
    """Start the trading session. Blocks until session ends."""
    from services.orchestrator import start_trading_session
    start_trading_session(state)


# ---------------------------------------------------------------------------
# State reset between days
# ---------------------------------------------------------------------------

def _reset_for_next_day(state: Dict[str, Any]) -> None:
    """
    Full state reset between trading days.
    Clears positions, PnL, overtakes, signals so next day starts clean.
    is_running stays True so the GUI can connect at any time.
    """
    import queue as _queue
    from utils.initialize_state import create_positions_stats_template

    log = logger.bind(module="SCHED_DAILY")

    with state["locks"]["system"]:
        state["system"]["is_running"]                = True   # keep GUI reachable
        state["system"]["trading_active"]            = False
        state["system"]["manual_pause"]              = False
        state["system"]["market_status"]             = "CLOSED"
        mkt = state["system"].get("market_day", {})
        mkt["is_trading_day"] = False
        mkt["reason"] = "SESSION_ENDED"
        state["system"]["market_day"]                = mkt
        state["system"]["session_date"]              = datetime.now(IST).strftime("%Y-%m-%d")
        state["system"]["session_started_at"]        = 0.0
        state["system"]["preflight_result"]          = None
        state["system"]["explicit_shutdown_requested"] = False

    # Clear positions (all closed by EOD squareoff; active=0)
    with state["locks"]["positions"]:
        state["positions"]["positions"] = []
        state["positions"]["resume_queue"] = _queue.Queue()
        state["positions"]["pnl"] = {"realized": 0.0, "unrealized": 0.0, "total": 0.0}
        state["positions"]["stats"] = create_positions_stats_template()

    # Clear overtake history (today only)
    with state["locks"]["strategy"]:
        state["strategy"]["overtake_history"] = []
        state["strategy"]["evaluation_queue"] = []
        state["strategy"]["state"]["market_open_bootstrap_done"] = False
        state["strategy"]["state"].pop("_bootstrap_latch_checked", None)
        # EVERY session-scoped strategy tracker, found by suffix rather than
        # listed by hand — a list drifts, and this one did.
        #
        # These hold latches, session baselines, session extremes and per-symbol
        # previous values. None of them mean anything across midnight:
        #   odc_tracker          a done-latch that froze the strategy AND its
        #                        screener across days (2026-07-20→23:
        #                        /screener/odc still served the Jul-20 09:15:59
        #                        snapshot; zero entries on the 22nd and 23rd)
        #   triad_tracker        session baselines/extremes/flow history; their
        #                        accumulation decayed CONFIRM 12 → 2 → 0 on
        #                        identical code
        #   nd_threshold_tracker prev_nd is the reference a crossover is measured
        #                        against, and ND is cumulative volume that resets
        #                        daily — comparing today's open against
        #                        yesterday's close invents or masks a crossing.
        #                        Its `seeded` latch would also skip the pass that
        #                        establishes today's baseline.
        # Every tracker here is created with setdefault(), so popping is safe.
        sstate = state["strategy"]["state"]
        for _key in [k for k in sstate if k.endswith("_tracker")]:
            sstate.pop(_key, None)

    # Clear signals
    with state["locks"]["signals"]:
        state["signals"]["stats"] = {"total_generated": 0, "total_rejected": 0}
        state["signals"]["summary_rows"] = []

    # Reset paper capital for new day
    with state["locks"]["capital"]:
        starting = state["config"].get("paper_trading", {}).get("starting_capital", 500000.0)
        state["capital"]["paper"] = {
            "starting_capital": float(starting),
            "current_capital": float(starting),
            "total_pnl": 0.0, "total_charges": 0.0, "total_pnl_net": 0.0,
            "trades_count": 0, "wins": 0, "losses": 0,
        }

    # Clear pre-settlement option premiums (re-captured at 09:10)
    with state["locks"]["market_data"]:
        state["market_data"]["pre_settlement_option_premiums"] = {}
        state["market_data"]["pre_settlement_leaderboard"] = {}

    log.info("State reset for next trading day — positions, PnL, overtakes, signals cleared")


# ---------------------------------------------------------------------------
# Wait helpers
# ---------------------------------------------------------------------------

def _wait_until_next_day(
    state: Dict[str, Any],
    run_loop_state: dict,
    log,
) -> None:
    """Sleep until midnight+30s, polling every 30s for shutdown/restart signals."""
    now      = datetime.now(IST)
    tomorrow = (now + timedelta(days=1)).replace(
        hour=0, minute=0, second=30, microsecond=0)
    hours    = (tomorrow - now).total_seconds() / 3600
    log.info(f"Waiting {hours:.1f}h until next day cycle ({tomorrow.strftime('%Y-%m-%d 00:00:30')} IST)")
    _set_phase(state, "IDLE")

    while True:
        if datetime.now(IST) >= tomorrow:
            break
        if (state["system"].get("explicit_shutdown_requested", False)
                or run_loop_state.get("restart_requested", False)
                or run_loop_state.get("stop_requested", False)):
            break
        time.sleep(30)


# ---------------------------------------------------------------------------
# Timing helpers
# ---------------------------------------------------------------------------

def _get_premarket_time(ds_cfg: dict, state: dict) -> dt_time:
    if ds_cfg.get("use_manual_timings", False):
        return _parse_time(ds_cfg.get("manual_premarket_time", "08:00:00"), dt_time(8, 0, 0))
    return _parse_time(ds_cfg.get("premarket_check_time", "08:00:00"), dt_time(8, 0, 0))


def _get_trading_start_time(ds_cfg: dict, state: dict) -> dt_time:
    if ds_cfg.get("use_manual_timings", False):
        return _parse_time(ds_cfg.get("manual_trading_start_time", "08:45:00"), dt_time(8, 45, 0))

    from utils.market_calendar import get_market_timings
    open_str, _ = get_market_timings(state)
    offset_min  = ds_cfg.get("trading_start_offset_minutes", 30)
    try:
        h, m, s  = map(int, open_str.split(":"))
        open_dt  = datetime.now(IST).replace(hour=h, minute=m, second=s, microsecond=0)
        start_dt = open_dt - timedelta(minutes=offset_min)
        return start_dt.time()
    except Exception:
        return dt_time(8, 45, 0)


def _get_market_close_time(state: dict) -> dt_time:
    from utils.market_calendar import get_market_timings
    try:
        _, close_str = get_market_timings(state)
        return _parse_time(close_str, dt_time(15, 30, 0))
    except Exception:
        return _parse_time(
            state.get("config", {}).get("timing", {}).get("market_close", "15:30:00"),
            dt_time(15, 30, 0),
        )


def _get_entry_cutoff_time(state: dict, market_close: dt_time) -> dt_time:
    square_off = _parse_time(
        state.get("config", {}).get("timing", {}).get("square_off_time", "15:28:00"),
        dt_time(15, 28, 0),
    )
    return min(square_off, market_close)


def _idle_wait_reason(now_t: dt_time, premarket_time: dt_time, entry_cutoff: dt_time) -> str:
    if now_t < premarket_time:
        return "Before premarket window"
    if now_t >= entry_cutoff:
        return "Trading entry window closed"
    return "Outside scheduler windows"


def _parse_time(value: str, fallback: dt_time = dt_time(8, 0, 0)) -> dt_time:
    try:
        h, m, s = map(int, str(value).split(":"))
        return dt_time(h, m, s)
    except Exception:
        return fallback


def _next_premarket_str(now: datetime, premarket_time: dt_time) -> str:
    """Return the next premarket window as a human-readable string."""
    target = now.replace(
        hour=premarket_time.hour,
        minute=premarket_time.minute,
        second=premarket_time.second,
        microsecond=0,
    )
    if target <= now:
        target += timedelta(days=1)
    return target.strftime("%Y-%m-%d %H:%M:%S")


def _scheduler_stop_requested(state: Dict[str, Any], run_loop_state: dict) -> bool:
    return bool(
        state.get("system", {}).get("explicit_shutdown_requested", False)
        or run_loop_state.get("restart_requested", False)
        or run_loop_state.get("stop_requested", False)
    )


def _needs_setup(state: Dict[str, Any]) -> bool:
    """Return True if credentials are placeholder/missing (first-time setup)."""
    try:
        creds = state.get("config", {}).get("credentials", {}).get("upstox", {})
        if not creds:
            return True
        # Check for placeholder values from credentials_example.json
        api_key = creds.get("api_key", "")
        return not api_key or api_key.startswith("<") or api_key == ""
    except Exception:
        return True


def _set_phase(state: Dict[str, Any], phase: str) -> None:
    lock = state.get("locks", {}).get("system")
    if lock:
        with lock:
            state["system"]["scheduler_phase"] = phase
    else:
        state["system"]["scheduler_phase"] = phase
