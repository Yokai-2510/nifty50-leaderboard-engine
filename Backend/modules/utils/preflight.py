"""
preflight — system health checks run after data warmup, before strategy starts.

Flow:
  1. run_preflight_checks: runs all checks sequentially; logs PASS/WARN per check.
  2. Does NOT abort on failure — logs warnings so the operator can decide.
     Critical failures (no data at all) are surfaced visibly for manual intervention.

Checks:
  1. Market data flowing       — at least 10 stocks with ltp > 0.
  2. Nifty index available     — ltp > 0 in market_data["nifty_index"].
  3. Instruments populated     — options map is non-empty.
  4. WebSocket heartbeat fresh — WS_IO heartbeat within the last 60 seconds.
  5. Config sanity             — strategy config key fields are present.

Functions:
  run_preflight_checks    — runs all checks; prints one summary line.
"""

import time
from typing import Dict, Any
import requests


def run_preflight_checks(state: Dict[str, Any]) -> None:
    results = []

    results.append(("Market data",    _check_market_data(state)))
    results.append(("Nifty index",    _check_nifty_index(state)))
    results.append(("Instruments",    _check_instruments(state)))
    results.append(("WS heartbeat",   _check_ws_heartbeat(state)))
    results.append(("Strategy config", _check_strategy_config(state)))
    results.append(("Internet",       _check_internet()))
    results.append(("Upstox API",     _check_upstox_api(state)))
    results.append(("Google Sheets",  _check_google_sheets(state)))

    passed = sum(1 for _, ok in results if ok)
    total  = len(results)
    lines  = [f"{'OK' if ok else 'WARN'} {name}" for name, ok in results]

    print(f"[SYS] Preflight {passed}/{total} — " + " | ".join(lines))


# ---------------------------------------------------------------------------
# Individual checks — each returns True (pass) or False (warn)
# ---------------------------------------------------------------------------

def _check_market_data(state: Dict[str, Any]) -> bool:
    try:
        with state["locks"]["market_data"]:
            stocks     = state["market_data"]["stocks"]
            live_count = sum(1 for s in stocks.values() if s.get("ltp", 0) > 0)
        return live_count >= 10
    except Exception:
        return False


def _check_nifty_index(state: Dict[str, Any]) -> bool:
    try:
        with state["locks"]["market_data"]:
            ltp = state["market_data"]["nifty_index"].get("ltp", 0.0)
        return ltp > 0
    except Exception:
        return False


def _check_instruments(state: Dict[str, Any]) -> bool:
    try:
        with state["locks"]["market_data"]:
            options = state["market_data"]["options"]
        return len(options) > 0
    except Exception:
        return False


def _check_ws_heartbeat(state: Dict[str, Any]) -> bool:
    try:
        last = state["system"]["heartbeats"].get("websocket_io", 0.0)
        return (time.time() - last) < 60
    except Exception:
        return False


def _check_strategy_config(state: Dict[str, Any]) -> bool:
    required = [
        "positions",
        "instrument_selection",
        "trading_mode",
    ]
    try:
        cfg = state["config"]["strategy"]
        return all(k in cfg for k in required)
    except Exception:
        return False


def _check_internet() -> bool:
    try:
        resp = requests.get("https://api.upstox.com/v2/market/status/NSE", timeout=5)
        return resp.status_code in (200, 401, 403)
    except Exception:
        return False


def _check_upstox_api(state: Dict[str, Any]) -> bool:
    try:
        from brokers.upstox.capital import get_capital
        headers = state.get("config", {}).get("headers", {})
        if not headers:
            return False
        cap = get_capital(headers, timeout=5)
        return cap is not None
    except Exception:
        return False


def _check_google_sheets(state: Dict[str, Any]) -> bool:
    try:
        gs_cfg = state.get("config", {}).get("google_sheets", {})
        if not gs_cfg.get("enabled", False):
            return True  # Not enabled => not a blocker.

        creds = (
            state.get("config", {})
            .get("credentials", {})
            .get("gsheets", {})
        )
        if not creds:
            return False

        from google.oauth2.service_account import Credentials
        Credentials.from_service_account_info(
            creds,
            scopes=["https://www.googleapis.com/auth/spreadsheets"],
        )
        return True
    except Exception:
        return False
