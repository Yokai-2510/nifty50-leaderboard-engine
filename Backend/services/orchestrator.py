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
  8.  Start schedule service (updates market_status and trading_active by session window).
  9.  Start WebSocket service (IO + data-processor threads).
  10. Wait 3s for initial market data to flow.
  11. Run system checkup (data, WS, config health checks + optional position close).
  12. Start strategy, snapshot, and background services.
  13. Block in keep-alive loop until is_running=False.
  14. Graceful shutdown (wait for threads to drain, print runtime).
"""

import sys
import time
from pathlib import Path

# -- Bootstrap: suppress DEBUG noise on console before logging is configured --
from loguru import logger


logger.configure(extra={"module": "SYS"})   # default module tag for all records
logger.remove()                             # drop loguru's default DEBUG handler
logger.add(
    sys.stderr,
    level="INFO",
    format="<green>{time:HH:mm:ss}</green> | <level>{level:<7}</level> | {message}",
    colorize=True,
)
# -----------------------------------------------------------------------------

_BACKEND = Path(__file__).resolve().parent.parent   # -> Backend/
sys.path.insert(0, str(_BACKEND / "modules"))       # utils, data_management, strategy, snapshots
sys.path.insert(0, str(_BACKEND))                   # services, brokers

from utils.initialize_state               import initialize_state, start_session
from utils.config_loader                  import load_configs
from utils.setup_schema                   import setup_runtime_schema, clear_today_data
from utils.logging_setup                  import setup_logging
from utils.shutdown                       import register_signal_handlers, graceful_shutdown
from utils.upstox_auth                    import authenticate_upstox
from utils.session_restore                import restore_session
from utils.system_checkup                 import run_system_checkup
from utils.preflight                      import run_preflight_checks
from data_management.nifty_50_fetcher     import fetch_nifty_50
from data_management.instruments_manager  import fetch_master_contract, build_instrument_maps
from services.websocket_service           import start_websocket_service
from services.strategy_service            import start_strategy_service
from services.snapshot_service            import start_snapshot_service
from services.background_service          import start_background_service
from services.schedule_service            import start_schedule_service
from services.api_server                  import start_api_server
from services.portfolio_stream_service    import start_portfolio_stream
from utils.data_cleanup                   import cleanup_old_data
from utils.market_calendar                import fetch_market_day_info


# ---------------------------------------------------------------------------
# System initialisation helper — groups the setup-only phase
# ---------------------------------------------------------------------------

def _initialize_system(state: dict) -> None:
    load_configs(state)                # Load system_configs + strategy_configs + credentials
    setup_runtime_schema(state)        # Create data/{date}/logs|snapshots|orders dirs
    clear_today_data(state)            # Wipe logs/snapshots/session if clear_on_startup enabled
    setup_logging(state)               # Switch console to module-aware format; open log files
    register_signal_handlers(state)    # Bind SIGINT/SIGTERM -> is_running=False


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def main() -> None:
    _sys_log = logger.bind(module="SYS")
    _sys_log.info("=" * 60)
    _sys_log.info("  OBSIDIAN TRADING TERMINAL — Nifty 50 Constituents Algo Setup")
    _sys_log.info("=" * 60)

    log = logger.bind(module="MAIN")
    state = initialize_state()         # Build SSOT dict with all sections and runtime locks

    _initialize_system(state)          # Configs, dirs, log files, signal handlers

    # Seed paper capital from config (must happen after load_configs).
    starting = state["config"].get("paper_trading", {}).get("starting_capital", 500000.0)
    with state["locks"]["capital"]:
        state["capital"]["paper"]["starting_capital"] = float(starting)
        state["capital"]["paper"]["current_capital"] = float(starting)

    start_api_server(state)            # Launch FastAPI + uvicorn EARLY so frontend can connect

    if not authenticate_upstox(state):  # Load cached or perform fresh OAuth login
        log.error("Authentication failed — exiting")
        return
    fetch_market_day_info(state)       # Check if today is a trading day (holiday/weekend guard)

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
    start_schedule_service(state)      # Keep API alive while auto-gating trading by schedule

    if not start_websocket_service(state):  # Launch WS-IO thread + data-processor thread
        log.error("WebSocket service failed to start — exiting")
        return

    log.info("Waiting for initial market data...")
    time.sleep(3)

    run_preflight_checks(state)        # Startup readiness checks before strategy starts
    run_system_checkup(state)          # Health checks + optional close_positions_on_startup

    start_strategy_service(state)      # Launch signal generator + position-worker threads
    start_snapshot_service(state)      # Launch timed snapshot thread (leaderboard, EOD, etc.)
    start_background_service(state)    # Launch capital-sync + hot-reload + status writer
    start_portfolio_stream(state)      # Live order-update stream (cache + UI; non-invasive)

    log.success("READY — all services running  |  Ctrl+C to exit")

    while state["system"]["is_running"]:
        time.sleep(1)

    graceful_shutdown(state)           # Wait for threads to drain, print session runtime


def start_trading_session(state: dict) -> None:
    """
    Phase 2 entry -- starts the trading session assuming all data fetches
    and checks were already done in Phase 1 (daily_scheduler).

    This function does NOT perform auth, nifty fetch, or instrument fetch.
    It picks up from session start onward.
    """
    log = logger.bind(module="MAIN")

    # Ensure file logging is configured for the trading session. Phase 1 normally
    # does this, but a crash-restart can re-enter directly via Phase 2 — and
    # without this only the bootstrap console sink survives, so system.log freezes
    # and strategy.log stays empty (observed 2026-06-09). setup_* are idempotent.
    try:
        setup_runtime_schema(state)
        setup_logging(state)
    except Exception as e:
        log.warning(f"Phase 2 logging re-init skipped: {e}")

    restore_session(state)
    _reload_option_premiums_if_needed(state)
    cleanup_old_data(state)

    log.success("Phase 2 -- starting trading session (data already fetched)")

    start_session(state)
    start_schedule_service(state)

    if not start_websocket_service(state):
        log.error("WebSocket service failed to start")
        return

    log.info("Waiting for initial market data...")
    time.sleep(3)

    run_preflight_checks(state)
    run_system_checkup(state)

    try:
        from data_management.tick_recorder import start as _start_tick_recorder
        _start_tick_recorder(state)
    except Exception as _e:      # never block the session on the recorder
        log.warning(f"Tick recorder not started: {_e}")

    start_strategy_service(state)
    start_snapshot_service(state)
    start_background_service(state)
    start_portfolio_stream(state)

    log.success("READY -- all services running  |  Ctrl+C to exit")

    while state["system"]["is_running"]:
        time.sleep(1)

    graceful_shutdown(state)


def _reload_option_premiums_if_needed(state: dict) -> None:
    """Reload pre-settlement option premiums from disk if memory is empty.
    This handles process restarts after 09:10 where the snapshot was taken
    but is no longer in memory."""
    log = logger.bind(module="MAIN")
    with state["locks"]["market_data"]:
        if state["market_data"].get("pre_settlement_option_premiums"):
            return  # already in memory

    snapshots_dir = Path(state["config"]["paths"].get("snapshots", ""))
    premiums_path = snapshots_dir / "pre_market_option_premiums.json"
    if not premiums_path.exists():
        return

    try:
        import json as _json
        raw = _json.loads(premiums_path.read_text(encoding="utf-8"))
        premiums = raw.get("premiums", {})
        thresholds = raw.get("leaderboard_thresholds", {})

        # Convert string strike keys back to the type used at capture time
        option_premiums = {}
        for sym, data in premiums.items():
            option_premiums[sym] = {}
            for ot, strikes in data.items():
                option_premiums[sym][ot] = {}
                for strike_str, ltp in strikes.items():
                    try:
                        strike_key = int(float(strike_str))
                    except (ValueError, TypeError):
                        strike_key = strike_str
                    option_premiums[sym][ot][strike_key] = ltp

        with state["locks"]["market_data"]:
            state["market_data"]["pre_settlement_option_premiums"] = option_premiums
            state["market_data"]["pre_settlement_leaderboard"] = {
                "top_gainer_pct": thresholds.get("top_gainer_pct", 0.0),
                "top_loser_pct":  thresholds.get("top_loser_pct", 0.0),
                "timestamp_epoch": raw.get("metadata", {}).get("timestamp_epoch", 0.0),
                "timestamp_ist":   raw.get("metadata", {}).get("timestamp_ist", ""),
            }

        log.info(f"Reloaded option premiums from disk — {len(option_premiums)} symbols")
    except Exception as e:
        log.warning(f"Could not reload option premiums: {e}")


if __name__ == "__main__":
    main()

