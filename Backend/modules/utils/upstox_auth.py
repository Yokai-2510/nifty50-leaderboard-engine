"""
utils.upstox_auth — state-aware authentication orchestrator.

Calls the pure broker functions in brokers/upstox/auth.py and handles all
state mutations (headers, system_status) in one place.

Functions:
  authenticate_upstox — check cache → fresh login if needed → update state headers.
"""

import time
import json
from pathlib import Path
from datetime import datetime
from typing import Dict, Any, Optional

from loguru import logger

from brokers.upstox.auth import (
    load_token_cache,
    is_token_valid,
    fetch_auth_code,
    exchange_code_for_token,
    save_token_cache,
)


def authenticate_upstox(state: Dict[str, Any]) -> bool:
    """
    Main authentication entry point for the trading system.

    Flow:
      1. Load cached token → return if still valid.
      2. Otherwise: run Playwright login → exchange code for token → save cache.
      3. Write Authorization header into state["config"]["headers"].
      4. Write auth result to system_status.json + state["system_status"].

    Returns:
        True if authenticated successfully, False otherwise.
    """
    log = logger.bind(module="AUTH")

    creds = state["config"]["credentials"].get("upstox")
    if not creds:
        log.error("Upstox credentials not found in config")
        _write_system_status(state, success=False)
        return False

    force_auth      = state["config"].get("force_fetch_login", False)
    cache_dir       = Path(state["config"]["paths"]["cache"])
    token_cache_path = cache_dir / "access_token.json"

    # Try cached token first
    if not force_auth and token_cache_path.exists():
        cache = load_token_cache(token_cache_path)
        if cache and is_token_valid(cache):
            _write_state_headers(state, cache["access_token"])
            _write_system_status(state, success=True)
            log.success("Authenticated (cached token)")
            return True

    # Fresh authentication
    log.info("Performing fresh authentication")
    try:
        auth_cfg  = state["config"].get("auth", {})
        auth_code = fetch_auth_code(creds, auth_cfg)

        token_url = auth_cfg.get("token_url")  # None → broker module uses its constant
        token     = exchange_code_for_token(creds, auth_code, *([token_url] if token_url else []))

        reset_time = auth_cfg.get("token_reset_time", "03:30")
        save_token_cache(token_cache_path, token, reset_time)

        _write_state_headers(state, token)
        _write_system_status(state, success=True)

        log.success("Authentication successful")
        return True

    except Exception as e:
        log.error(f"Authentication failed: {e}")
        _write_system_status(state, success=False)
        return False


# ---------------------------------------------------------------------------
# State helpers (state mutations live here, not in broker module)
# ---------------------------------------------------------------------------

def _write_state_headers(state: Dict[str, Any], token: str) -> None:
    with state["locks"]["config"]:
        state["config"].setdefault("headers", {})
        state["config"]["headers"]["Authorization"] = f"Bearer {token}"
        state["config"]["headers"]["Accept"]        = "application/json"
        algo_name = state["config"].get("algo_name", "")
        if algo_name:
            state["config"]["headers"]["X-Algo-Name"] = algo_name


def _write_system_status(state: Dict[str, Any], success: bool) -> None:
    try:
        source_dir  = Path(state["config"]["paths"]["source"])
        status_file = source_dir / "system_status.json"

        full_status = {}
        if status_file.exists() and status_file.stat().st_size > 0:
            with open(status_file, "r") as f:
                full_status = json.load(f)

        from zoneinfo import ZoneInfo
        now_ist = datetime.now(ZoneInfo("Asia/Kolkata"))
        auth_section = {
            "last_token_fetch":     int(time.time()),
            "last_token_fetch_ist": now_ist.isoformat(timespec="seconds"),
            "status":               "VALID" if success else "FAILED",
        }

        full_status["authentication"] = auth_section
        with open(status_file, "w") as f:
            json.dump(full_status, f, indent=2)

        with state["locks"]["config"]:
            state.setdefault("system_status", {})["authentication"] = auth_section

    except Exception as e:
        logger.bind(module="AUTH").warning(f"Could not update system status: {e}")
