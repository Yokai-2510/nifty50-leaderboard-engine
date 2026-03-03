"""
setup_schema — creates the daily runtime directory structure.

Flow:
  1. setup_runtime_schema: reads paths from state["config"]["paths"] and mkdir all dirs.
  2. clear_today_data: optionally wipes logs/snapshots/session based on clear_on_startup config.
  3. _initialize_system_status: writes a blank system_status.json if none exists.

Functions:
  setup_runtime_schema        — creates cache/logs/snapshots/orders dirs; called at startup.
  clear_today_data            — deletes today's log/snapshot/session files if enabled in config.
  load_system_status          — reads system_status.json from source dir into a dict.
  save_system_status          — writes a status dict to system_status.json and state.

Config (system_configs.json → clear_on_startup):
  enabled                     — master switch; nothing is deleted unless true.
  clear_logs                  — delete all files in data/{date}/logs/.
  clear_snapshots             — delete all files in data/{date}/snapshots/.
  clear_session_state         — delete data/{date}/session_state.json.

Notes:
  - Must run after load_configs (paths must already be in state["config"]["paths"]).
  - Uses exist_ok=True — safe to call multiple times on the same day.
  - Does NOT define paths; path templates are resolved by config_loader._build_runtime_paths.
"""
import json
from pathlib import Path
from datetime import datetime, time as dt_time
from typing import Dict, Any
from loguru import logger


def setup_runtime_schema(state: Dict[str, Any]) -> bool:
    # Creates all runtime directories using paths already in state["config"]["paths"].
    logger_setup = logger.bind(module="SETUP")
    
    try:
        # Get paths from state (already loaded by config_loader)
        paths = state["config"].get("paths", {})
        
        if not paths:
            logger_setup.error("No paths found in state config - run load_configs first")
            return False
        
        # Create all directories from config
        directories_to_create = [
            paths.get("cache"),
            paths.get("logs"),
            paths.get("snapshots"),
            paths.get("orders"),
            paths.get("source"),
        ]
        
        created_count = 0
        for dir_path in directories_to_create:
            if dir_path:
                Path(dir_path).mkdir(parents=True, exist_ok=True)
                created_count += 1
        
        logger_setup.success(f"Runtime schema initialized ({created_count} directories)")
        
        # Initialize system_status.json if not exists
        _initialize_system_status(state)
        
        return True
        
    except Exception as e:
        logger_setup.error(f"Failed to setup runtime schema: {e}")
        return False


def _initialize_system_status(state: Dict[str, Any]) -> None:
    # Writes a blank system_status.json to source dir if none exists yet.
    logger_setup = logger.bind(module="SETUP")
    
    try:
        source_dir = Path(state["config"]["paths"]["source"])
        status_file = source_dir / "system_status.json"
        
        if status_file.exists():
            logger_setup.debug("system_status.json already exists")
            return
        
        initial_status = {
            "session": {
                "session_id": None,
                "date": None,
                "mode": "PAPER",
                "system_start_time": None
            },
            "authentication": {
                "last_token_fetch": None,
                "token_expires_at": None,
                "status": "PENDING"
            },
            "data_fetches": {
                "nifty_50": {
                    "last_fetch": None,
                    "symbols_count": 0,
                    "status": "PENDING"
                },
                "instruments": {
                    "last_fetch": None,
                    "stocks_mapped": 0,
                    "options_mapped": 0,
                    "status": "PENDING"
                }
            },
            "snapshots": {
                "pre_market_09_08": None,
                "pre_market_09_12": None,
                "eod_15_30": None
            },
            "daily_summary": {
                "total_trades": 0,
                "open_positions": 0,
                "closed_positions": 0,
                "total_pnl": 0.0,
                "overtakes_detected": 0,
                "max_drawdown": 0.0
            }
        }
        
        with open(status_file, "w") as f:
            json.dump(initial_status, f, indent=2)
        
        logger_setup.info("Initialized system_status.json")
        
    except Exception as e:
        logger_setup.warning(f"Could not initialize system_status.json: {e}")


def load_system_status(state: Dict[str, Any]) -> Dict[str, Any]:
    # Reads system_status.json from source dir; returns {} if missing.
    try:
        source_dir = Path(state["config"]["paths"]["source"])
        status_file = source_dir / "system_status.json"
        
        if status_file.exists():
            with open(status_file, "r") as f:
                return json.load(f)
        
        return {}
        
    except Exception as e:
        logger.bind(module="SETUP").warning(f"Could not load system_status.json: {e}")
        return {}


def save_system_status(state: Dict[str, Any], status: Dict[str, Any]) -> bool:
    # Writes status dict to system_status.json and mirrors it into state.
    try:
        source_dir = Path(state["config"]["paths"]["source"])
        status_file = source_dir / "system_status.json"
        
        # Save to file
        with open(status_file, "w") as f:
            json.dump(status, f, indent=2)
        
        # Update state
        with state["locks"]["config"]:
            state["system_status"] = status
        
        return True
        
    except Exception as e:
        logger.bind(module="SETUP").error(f"Failed to save system_status.json: {e}")
        return False


# ---------------------------------------------------------------------------
# Startup cleanup
# ---------------------------------------------------------------------------

def clear_today_data(state: Dict[str, Any]) -> None:
    # Deletes today's log/snapshot/session files based on clear_on_startup config.
    # Only runs within the configured time window (default 08:30–09:15).
    # Must be called after setup_runtime_schema so dirs already exist.
    log = logger.bind(module="SETUP")
    cfg = state["config"].get("clear_on_startup", {})

    if not cfg.get("enabled", False):
        return

    # Time window guard
    window = cfg.get("time_window", {})
    if window.get("enabled", False):
        now      = datetime.now().time()
        earliest = _parse_hms(window.get("earliest", "08:30:00"), dt_time(8, 30, 0))
        latest   = _parse_hms(window.get("latest",   "09:15:00"), dt_time(9, 15, 0))
        if not (earliest <= now <= latest):
            log.info(f"clear_on_startup: outside time window [{window.get('earliest')}–{window.get('latest')}] — skipped")
            return

    paths      = state["config"]["paths"]
    cleared    = []

    if cfg.get("clear_logs", False):
        count = _wipe_dir(Path(paths["logs"]))
        if count:
            cleared.append(f"logs ({count} files)")

    if cfg.get("clear_snapshots", False):
        count = _wipe_dir(Path(paths["snapshots"]))
        if count:
            cleared.append(f"snapshots ({count} files)")

    if cfg.get("clear_session_state", False):
        session_file = Path(paths["logs"]).parent / "session_state.json"
        if session_file.exists():
            session_file.unlink()
            cleared.append("session_state.json")

    if cleared:
        log.info(f"Cleared on startup: {', '.join(cleared)}")


def _wipe_dir(path: Path) -> int:
    # Deletes all files directly inside path (not recursive). Returns file count deleted.
    count = 0
    if path.exists():
        for f in path.iterdir():
            if f.is_file():
                f.unlink()
                count += 1
    return count


def _parse_hms(time_str: str, default: dt_time) -> dt_time:
    try:
        parts = [int(x) for x in str(time_str).split(":")]
        return dt_time(*parts[:3])
    except Exception:
        return default