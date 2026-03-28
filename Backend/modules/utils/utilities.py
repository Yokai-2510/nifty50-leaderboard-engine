# utils/utilities.py
import json
import time
from datetime import time as dt_time
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Any, Dict, Optional
from loguru import logger

_log = logger.bind(module="SYS")

# Constants
IST = ZoneInfo("Asia/Kolkata")

def get_ist_now() -> datetime:
    """Returns the current datetime object in IST."""
    return datetime.now(IST)

def get_ist_time_str(fmt: str = "%H:%M:%S") -> str:
    """Returns current IST time as a formatted string."""
    return get_ist_now().strftime(fmt)

def get_epoch_ms() -> int:
    """Returns current time in milliseconds (integer)."""
    return int(time.time() * 1000)

def safe_read_json(filepath: str, default: Optional[Any] = None) -> Any:
    """
    Safely reads a JSON file.
    Returns 'default' (or empty dict) if file missing or corrupt.
    """
    path = Path(filepath)
    if not path.exists():
        return default if default is not None else {}
    
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (json.JSONDecodeError, OSError) as e:
        _log.error(f"Error reading {filepath}: {e}")
        return default if default is not None else {}

def safe_write_json(filepath: str, data: Any) -> None:
    """
    Writes data to JSON safely (atomic write pattern).
    Creates parent directories if they don't exist.
    """
    path = Path(filepath)
    path.parent.mkdir(parents=True, exist_ok=True)
    
    try:
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
    except Exception as e:
        _log.error(f"Error writing to {filepath}: {e}")

def check_file_exists(filepath: str) -> bool:
    """Checks if a file exists."""
    return Path(filepath).exists()


def is_market_active(state: Dict[str, Any]) -> bool:
    """
    Returns True if the market is open right now.

    Checks two independent guards (each can be bypassed in config):

    Guard 1 — Day guard (market.market_calendar.ignore_market_day):
      Fails on weekends and Upstox-confirmed holidays.
      Set ignore_market_day=true to bypass (e.g. muhurat / special sessions).

    Guard 2 — Hours guard (market.ignore_market_hours):
      Fails outside the configured (or API-fetched) open/close window.
      Set ignore_market_hours=true to bypass for testing.

    Use this everywhere instead of raw time comparisons.
    """
    cfg = state.get("config", {})

    # ── Guard 1: is today a valid trading day? ────────────────────────────────
    cal_cfg = cfg.get("market_calendar", {})
    if not cal_cfg.get("ignore_market_day", False):
        market_day = state.get("system", {}).get("market_day", {})
        # Only enforce if market_calendar has been populated (reason != "UNKNOWN")
        if market_day.get("reason", "UNKNOWN") != "UNKNOWN":
            if not market_day.get("is_trading_day", True):
                return False

    # ── Guard 2: are we within market hours? ─────────────────────────────────
    if cfg.get("ignore_market_hours", False):
        return True

    # Prefer API-fetched timings when available
    from utils.market_calendar import get_market_timings
    open_str, close_str = get_market_timings(state)

    now = datetime.now(ZoneInfo("Asia/Kolkata")).time()
    try:
        oh, om, os_ = map(int, open_str.split(":"))
        ch, cm, cs  = map(int, close_str.split(":"))
        market_open  = dt_time(oh, om, os_)
        market_close = dt_time(ch, cm, cs)
        return market_open <= now <= market_close
    except Exception:
        return False