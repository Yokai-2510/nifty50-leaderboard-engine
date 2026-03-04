#!/usr/bin/env python3

"""
main — system entry point and startup orchestrator.

Flow:
  1.  Initialize SSOT state.
  2.  Bootstrap console logger (INFO-only) to silence DEBUG during setup.
  3.  _initialize_system: load configs → create dirs → configure log files → bind signals.
  4.  Authenticate with Upstox (cached token or playwright 2FA).
  5.  Fetch Nifty 50 symbol list and build instrument maps.
  6.  Restore previous session positions/signals (if resume_on_restart=true).
  7.  Start session (is_running=True, record start time).
  8.  Start WebSocket service (IO + data-processor threads).
  9.  Wait 3s for initial market data to flow.
  10. Run system checkup (data, WS, config health checks + optional position close).
  11. Start strategy, snapshot, background, and display services.
  12. Block in keep-alive loop until is_running=False.
  13. Graceful shutdown (wait for threads to drain, print runtime).
"""

import sys
import time
from datetime import datetime, timedelta, time as dt_time
from zoneinfo import ZoneInfo
from pathlib import Path

# ── Bootstrap: suppress DEBUG noise on console before logging is configured ──
from loguru import logger
# ─────────────────────────────────────────────────────────────────────────────\

logger.configure(extra={"module": "SYS"})   # default module tag for all records
logger.remove()                              # drop loguru's default DEBUG handler
logger.add(sys.stderr, level="INFO",
           format="<green>{time:HH:mm:ss}</green> | <level>{level:<7}</level> | {message}",
           colorize=True)
# ─────────────────────────────────────────────────────────────────────────────

_BACKEND = Path(__file__).resolve().parent.parent   # → Backend/
sys.path.insert(0, str(_BACKEND / "modules"))        # utils, data_management, strategy, google_sheets, snapshots
sys.path.insert(0, str(_BACKEND))                    # services, brokers

from utils.initialize_state               import initialize_state, start_session
from utils.config_loader                  import load_configs
from utils.setup_schema                   import setup_runtime_schema, clear_today_data
from utils.logging_setup                  import setup_logging
from utils.shutdown                       import register_signal_handlers, graceful_shutdown
from utils.upstox_auth                    import authenticate_upstox
from utils.session_restore                import restore_session
from utils.system_checkup                 import run_system_checkup
from utils.preflight                      import run_preflight_checks
from utils.system_utils                   import run_startup_diagnostics
from data_management.nifty_50_fetcher     import fetch_nifty_50
from data_management.instruments_manager  import fetch_master_contract, build_instrument_maps
from services.websocket_service           import start_websocket_service
from services.strategy_service            import start_strategy_service
from services.snapshot_service            import start_snapshot_service
from services.background_service          import start_background_service
from services.google_sheets_service       import start_google_sheets_service
from services.api_server                  import start_api_server
from utils.terminal_display               import start_display_service
from utils.data_cleanup                   import cleanup_old_data
from utils.market_calendar                import fetch_market_day_info, is_trading_day, get_market_timings

_IST = ZoneInfo("Asia/Kolkata")


# ---------------------------------------------------------------------------
# System initialisation helper — groups the setup-only phase
# ---------------------------------------------------------------------------

def _initialize_system(state: dict) -> None:
    load_configs(state)                # Load system_configs + strategy_configs + credentials
    setup_runtime_schema(state)        # Create data/{date}/logs|snapshots|orders dirs
    clear_today_data(state)            # Wipe logs/snapshots/session if clear_on_startup enabled
    setup_logging(state)               # Switch console to module-aware format; open log files
    register_signal_handlers(state)    # Bind SIGINT/SIGTERM → is_running=False


def _parse_hms(hms: str, default: dt_time) -> dt_time:
    try:
        parts = [int(x) for x in str(hms).split(":")]
        if len(parts) == 2:
            parts.append(0)
        return dt_time(parts[0], parts[1], parts[2])
    except Exception:
        return default


def _build_session_window(state: dict) -> tuple:
    """
    Returns session window datetimes in IST:
      start_dt    = market_open - 30 minutes
      shutdown_dt = market_close + 15 minutes
    """
    open_str, close_str = get_market_timings(state)
    now = datetime.now(_IST)

    open_t = _parse_hms(open_str, dt_time(9, 15, 0))
    close_t = _parse_hms(close_str, dt_time(15, 30, 0))

    open_dt = datetime.combine(now.date(), open_t).replace(tzinfo=_IST)
    close_dt = datetime.combine(now.date(), close_t).replace(tzinfo=_IST)

    return open_dt - timedelta(minutes=30), close_dt + timedelta(minutes=15), open_dt, close_dt


def _sync_runtime_eod_squareoff(state: dict, close_dt: datetime, log) -> None:
    """
    Keep strategy EOD trigger aligned with today's market close.
    Runtime target = market_close - 2 minutes.
    """
    runtime_eod = (close_dt - timedelta(minutes=2)).time().strftime("%H:%M:%S")
    try:
        with state["locks"]["config"]:
            eod_cfg = (
                state["config"]
                .get("strategy", {})
                .get("exit_conditions", {})
                .get("eod_exit", {})
            )
            if eod_cfg.get("enabled", True):
                eod_cfg["square_off_time"] = runtime_eod
                log.info(f"EOD square-off aligned to market close: {runtime_eod} IST")
    except Exception:
        pass


def _sleep_until(target_dt: datetime, log) -> None:
    while True:
        now = datetime.now(_IST)
        remain = (target_dt - now).total_seconds()
        if remain <= 0:
            return
        log.info(
            f"Waiting for session window: starts at {target_dt.strftime('%H:%M:%S')} IST "
            f"({int(remain // 60)}m {int(remain % 60)}s remaining)"
        )
        time.sleep(min(60, max(1, int(remain))))


def _update_market_status(
    state: dict,
    now_ist: datetime,
    open_dt: datetime,
    close_dt: datetime,
    shutdown_dt: datetime
) -> None:
    if now_ist < open_dt:
        status = "PRE_OPEN"
    elif now_ist <= close_dt:
        status = "OPEN"
    elif now_ist < shutdown_dt:
        status = "POST_CLOSE"
    else:
        status = "SHUTDOWN"

    with state["locks"]["system"]:
        state["system"]["market_status"] = status


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def main() -> None:
    print("=" * 60)
    print("  RANK MOMENTUM — HFT v2")
    print("=" * 60)

    log   = logger.bind(module="MAIN")
    state = initialize_state()         # Build SSOT dict with all sections and runtime locks

    _initialize_system(state)          # Configs, dirs, log files, signal handlers

    # Seed paper capital from config (must happen after load_configs).
    starting = state["config"].get("paper_trading", {}).get("starting_capital", 500000.0)
    with state["locks"]["capital"]:
        state["capital"]["paper"]["starting_capital"] = float(starting)
        state["capital"]["paper"]["current_capital"]  = float(starting)

    start_api_server(state)            # Launch FastAPI + uvicorn EARLY so frontend can connect

    if not authenticate_upstox(state):  # Load cached or perform fresh OAuth login
        log.error("Authentication failed — exiting")
        return
    fetch_market_day_info(state)       # Check if today is a trading day (holiday/weekend guard)

    # Session window guard:
    #  - start processing at market_open - 30m
    #  - auto-shutdown at market_close + 15m
    if not is_trading_day(state):
        log.warning("Today is a non-trading day per market calendar; exiting")
        return

    start_dt, shutdown_dt, open_dt, close_dt = _build_session_window(state)
    _sync_runtime_eod_squareoff(state, close_dt, log)
    now = datetime.now(_IST)

    if now >= shutdown_dt:
        log.warning(
            f"Current time {now.strftime('%H:%M:%S')} is past shutdown window "
            f"({shutdown_dt.strftime('%H:%M:%S')} IST); exiting"
        )
        return

    if now < start_dt:
        _sleep_until(start_dt, log)

    log.info(
        f"Session window active | market={open_dt.strftime('%H:%M:%S')}–{close_dt.strftime('%H:%M:%S')} IST "
        f"| auto-shutdown={shutdown_dt.strftime('%H:%M:%S')} IST"
    )

    if not fetch_nifty_50(state):      # Load Nifty 50 symbol list (cached CSV or fresh fetch)
        log.error("Nifty 50 fetch failed — exiting")
        return
    if not fetch_master_contract(state):  # Download/cache NSE master contract (.json.gz)
        log.error("Master contract fetch failed — exiting")
        return
    if not build_instrument_maps(state):  # Map stocks + option strikes into market_data
        log.error("Instrument map build failed — exiting")
        return

    restore_session(state)             # Reload past positions/signals if resume_on_restart=true
    cleanup_old_data(state)            # Delete data folders older than retention_days

    log.success("System initialized — auth, instruments, session ready")

    start_session(state)               # Set is_running=True, record session_started_at
    _update_market_status(state, datetime.now(_IST), open_dt, close_dt, shutdown_dt)

    if not start_websocket_service(state):  # Launch WS-IO thread + data-processor thread
        log.error("WebSocket service failed to start — exiting")
        return

    log.info("Waiting for initial market data...")
    time.sleep(3)

    run_preflight_checks(state)        # Startup readiness checks before strategy starts
    run_system_checkup(state)          # Health checks + optional close_positions_on_startup
    run_startup_diagnostics(state)     # One-shot prints (capital, positions, etc.) if enabled

    start_strategy_service(state)      # Launch signal generator + position-worker threads
    start_snapshot_service(state)      # Launch timed snapshot thread (leaderboard, EOD, etc.)
    start_background_service(state)    # Launch capital-sync + hot-reload + status writer
    start_google_sheets_service(state) # Launch Google Sheets sync (SSOT -> 9 tabs)
    start_display_service(state)       # Launch live terminal dashboard (daemon thread)

    log.success("READY — all services running  |  Ctrl+C to exit")

    while state["system"]["is_running"]:
        now_ist = datetime.now(_IST)
        _update_market_status(state, now_ist, open_dt, close_dt, shutdown_dt)
        if now_ist >= shutdown_dt:
            log.info(
                f"Auto-shutdown trigger reached ({shutdown_dt.strftime('%H:%M:%S')} IST) "
                f"— stopping session"
            )
            state["system"]["is_running"] = False
            break
        time.sleep(1)

    graceful_shutdown(state)           # Wait for threads to drain, print session runtime


if __name__ == "__main__":
    main()
