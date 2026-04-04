"""
nifty_50_fetcher — fetches and caches the Nifty 50 constituent symbol list.

Flow:
  1. fetch_nifty_50: check cache; download fresh CSV if force_fetch or cache missing.
  2. _load_from_cache: parse CSV, extract symbols, write to state["config"]["nifty_50_symbols"].
  3. _update_system_status: record fetch result in system_status.json.

Functions:
  fetch_nifty_50          — main entry point; returns True on success.
  get_nifty_symbols       — convenience accessor for state["config"]["nifty_50_symbols"].

Notes:
  - CSV source is NSE; URL configured via state["config"]["nifty_fetcher"]["csv_url"].
  - Symbols are read from column index 2 (after header row).
  - force_fetch_nifty50=True in system_configs bypasses the cache check.
"""

import json
import time
import requests
from pathlib import Path
from typing import Dict, Any, List
from datetime import datetime
from zoneinfo import ZoneInfo
from loguru import logger

_IST = ZoneInfo("Asia/Kolkata")
_DAILY_REFRESH_HOUR = 7   # Re-fetch if cache is from before 07:00 IST today


def _cache_is_stale(csv_path: Path) -> bool:
    """Return True if the cache file is from before today's 07:00 IST."""
    if not csv_path.exists():
        return True
    mtime = datetime.fromtimestamp(csv_path.stat().st_mtime, tz=_IST)
    now   = datetime.now(_IST)
    today_refresh = now.replace(hour=_DAILY_REFRESH_HOUR, minute=0,
                                second=0, microsecond=0)
    # Stale if: file is from a previous calendar day, OR from before 07:00 today
    return mtime.date() < now.date() or (mtime.date() == now.date()
                                         and mtime < today_refresh)


def fetch_nifty_50(state: Dict[str, Any]) -> bool:
    # Downloads Nifty 50 CSV (or uses cache), parses symbols into state["config"].
    logger_nifty = logger.bind(module="NIFTY50")
    
    # Get paths and config from state
    cache_dir = Path(state["config"]["paths"]["cache"])
    cache_filename = state["config"]["nifty_fetcher"].get("cache_filename", "ind_nifty50list.csv")
    csv_path = cache_dir / cache_filename
    
    csv_url = state["config"]["nifty_fetcher"].get("csv_url")
    
    force_fetch = state["config"].get("force_fetch_nifty50", False)
    
    # Check if we need to fetch (stale = older than today 07:00 IST)
    if not force_fetch and not _cache_is_stale(csv_path):
        logger_nifty.debug("Using cached Nifty 50 list")
        success = _load_from_cache(state, csv_path, source="cached")
        if success:
            _update_system_status(state, csv_path, True)
        return success

    # Download fresh list
    logger_nifty.debug("Downloading Nifty 50 list")
    
    try:
        user_agent = state["config"]["nifty_fetcher"].get(
            "user_agent",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
        )
        timeout = state["config"].get("api", {}).get("nifty_fetch_timeout", 10)
        headers = {
            "User-Agent": user_agent,
            "Accept": "text/csv,*/*;q=0.8",
        }
        response = requests.get(csv_url, headers=headers, timeout=timeout)
        response.raise_for_status()
        
        # Ensure cache directory exists
        cache_dir.mkdir(parents=True, exist_ok=True)
        
        # Save to cache
        with open(csv_path, "wb") as f:
            f.write(response.content)
        
        logger_nifty.debug(f"Downloaded Nifty 50 list to {csv_path.name}")

        # Load into state
        success = _load_from_cache(state, csv_path, source="fresh")
        
        # Update system status
        if success:
            _update_system_status(state, csv_path, True)
        
        return success
        
    except Exception as e:
        logger_nifty.error(f"Failed to fetch Nifty 50 list: {e}")

        # Fallback: if network fetch fails but a cache file exists, use it.
        if csv_path.exists():
            logger_nifty.warning("Using cached Nifty 50 list after fetch failure")
            success = _load_from_cache(state, csv_path, source="cached_fallback")
            if success:
                _update_system_status(state, csv_path, True)
            return success

        _update_system_status(state, csv_path, False)
        return False


def _load_from_cache(state: Dict[str, Any], csv_path: Path, source: str = "cached") -> bool:
    # Parses CSV at csv_path and writes symbol list to state["config"]["nifty_50_symbols"].
    logger_nifty = logger.bind(module="NIFTY50")

    try:
        import csv

        symbols = []

        with open(csv_path, "r", encoding="utf-8") as f:
            reader = csv.reader(f)
            next(reader, None)  # skip header
            for row in reader:
                if len(row) >= 3:
                    symbol = row[2].strip().strip('"')
                    if symbol and "DUMMY" not in symbol.upper():
                        symbols.append(symbol)

        expected_count = state["config"]["nifty_fetcher"].get("expected_symbols", 50)

        # Log mismatch to file only (debug)
        if len(symbols) != expected_count:
            logger_nifty.debug(f"Expected {expected_count} symbols, got {len(symbols)}")

        with state["locks"]["config"]:
            state["config"]["nifty_50_symbols"] = symbols

        # Single console-visible summary line
        note = "" if len(symbols) == expected_count else f", expected {expected_count}"
        logger_nifty.success(f"Nifty 50 — {len(symbols)} symbols ready ({source}{note})")
        return True

    except Exception as e:
        logger_nifty.error(f"Failed to parse Nifty 50 CSV: {e}")
        return False


def _update_system_status(state: Dict[str, Any], csv_path: Path, success: bool) -> None:
    # Writes fetch result (count, timestamp, status) to system_status.json["data_fetches"]["nifty_50"].
    if not state["config"]["nifty_fetcher"].get("status_update_enabled", True):
        return
    
    try:
        source_dir = Path(state["config"]["paths"]["source"])
        status_file = source_dir / "system_status.json"
        
        # Load existing status
        if status_file.exists() and status_file.stat().st_size > 0:
            with open(status_file, "r") as f:
                full_status = json.load(f)
        else:
            full_status = {}
        
        # Get last fetch time from file
        last_fetch = int(csv_path.stat().st_mtime) if csv_path.exists() else int(time.time())
        
        # Update nifty_50 section
        nifty_section = {
            "last_fetch": last_fetch,
            "last_fetch_ist": datetime.fromtimestamp(last_fetch, tz=_IST).isoformat(timespec="seconds"),
            "symbols_count": len(state["config"].get("nifty_50_symbols", [])),
            "status": "SUCCESS" if success else "FAILED"
        }
        
        full_status.setdefault("data_fetches", {})["nifty_50"] = nifty_section
        
        # Save to file
        with open(status_file, "w") as f:
            json.dump(full_status, f, indent=2)
        
        # Update state
        with state["locks"]["config"]:
            if "system_status" not in state:
                state["system_status"] = {}
            if "data_fetches" not in state["system_status"]:
                state["system_status"]["data_fetches"] = {}
            state["system_status"]["data_fetches"]["nifty_50"] = nifty_section
        
    except Exception as e:
        logger.bind(module="NIFTY50").warning(f"Could not update system status: {e}")


def get_nifty_symbols(state: Dict[str, Any]) -> List[str]:
    # Returns the cached Nifty 50 symbol list from state["config"].
    return state["config"].get("nifty_50_symbols", [])
