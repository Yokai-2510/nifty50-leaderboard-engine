"""
premarket_checks -- Phase 1 checks run at 08:00 IST daily.

Performs all data fetches and connectivity validations BEFORE the trading
session starts.  If any critical check fails, the day is marked as
no-trade so Phase 2 never begins.

Steps:
  1. Authenticate with Upstox (cached token or fresh 2FA).
  2. Fetch market day info (holiday/weekend guard + live timings).
  3. Fetch Nifty 50 symbol list.
  4. Fetch master contract and build instrument maps.
  5. Validate Google Sheets connectivity.
  6. Validate Upstox API responsiveness.
  7. Trial WebSocket connection (connect, receive 1 tick, disconnect).

Public:
  run_premarket_checks(state) -> dict   -- returns {"passed": bool, "results": [...]}
"""

import time
import requests
from typing import Dict, Any, List, Tuple
from loguru import logger


def run_premarket_checks(state: Dict[str, Any]) -> dict:
    """Run all Phase 1 pre-market checks. Returns result dict."""
    log = logger.bind(module="PREMARKET")
    log.info("Phase 1 -- pre-market checks starting")

    results: List[Tuple[str, bool, str]] = []  # (name, passed, detail)

    # 1. Authentication
    ok, detail = _check_auth(state)
    results.append(("Authentication", ok, detail))
    if not ok:
        return _build_result(results, log)

    # 2. Market day info
    ok, detail = _check_market_day(state)
    results.append(("Market day info", ok, detail))
    if not ok:
        return _build_result(results, log)

    # 3. Nifty 50
    ok, detail = _check_nifty_50(state)
    results.append(("Nifty 50 fetch", ok, detail))

    # 4. Master contract + instrument maps
    ok, detail = _check_instruments(state)
    results.append(("Instruments", ok, detail))

    # 5. Google Sheets connectivity
    ok, detail = _check_google_sheets(state)
    results.append(("Google Sheets", ok, detail))

    # 6. Upstox API responsiveness
    ok, detail = _check_upstox_api(state)
    results.append(("Upstox API", ok, detail))

    # 7. Trial WebSocket
    ok, detail = _check_trial_websocket(state)
    results.append(("Trial WebSocket", ok, detail))

    return _build_result(results, log)


def _build_result(results: list, log) -> dict:
    critical = ["Authentication", "Market day info", "Nifty 50 fetch", "Instruments"]
    all_passed = True
    for name, ok, detail in results:
        tag = "OK" if ok else "FAIL"
        log.info(f"  [{tag}] {name}: {detail}")
        if not ok and name in critical:
            all_passed = False

    passed_count = sum(1 for _, ok, _ in results if ok)
    total = len(results)
    log.info(f"Phase 1 result: {passed_count}/{total} checks passed | trade_allowed={all_passed}")
    return {"passed": all_passed, "results": results}


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------

def _check_auth(state: Dict[str, Any]) -> Tuple[bool, str]:
    try:
        from utils.upstox_auth import authenticate_upstox
        ok = authenticate_upstox(state)
        if ok:
            return True, "Authenticated with Upstox"
        return False, "Authentication failed"
    except Exception as e:
        return False, f"Auth error: {e}"


def _check_market_day(state: Dict[str, Any]) -> Tuple[bool, str]:
    try:
        from utils.market_calendar import fetch_market_day_info, is_trading_day
        fetch_market_day_info(state)
        if is_trading_day(state):
            mkt = state.get("system", {}).get("market_day", {})
            return True, f"Trading day: {mkt.get('open_time', '?')} - {mkt.get('close_time', '?')}"
        reason = state.get("system", {}).get("market_day", {}).get("reason", "UNKNOWN")
        return False, f"Not a trading day: {reason}"
    except Exception as e:
        return False, f"Market day check error: {e}"


def _check_nifty_50(state: Dict[str, Any]) -> Tuple[bool, str]:
    try:
        from data_management.nifty_50_fetcher import fetch_nifty_50
        ok = fetch_nifty_50(state)
        if ok:
            count = len(state.get("config", {}).get("nifty_50_symbols", []))
            return True, f"Loaded {count} symbols"
        return False, "Nifty 50 fetch returned False"
    except Exception as e:
        return False, f"Nifty 50 error: {e}"


def _check_instruments(state: Dict[str, Any]) -> Tuple[bool, str]:
    try:
        from data_management.instruments_manager import fetch_master_contract, build_instrument_maps
        if not fetch_master_contract(state):
            return False, "Master contract fetch failed"
        if not build_instrument_maps(state):
            return False, "Instrument map build failed"
        with state["locks"]["market_data"]:
            opts_count = len(state["market_data"].get("options", {}))
        return True, f"Instruments ready ({opts_count} option chains)"
    except Exception as e:
        return False, f"Instruments error: {e}"


def _check_google_sheets(state: Dict[str, Any]) -> Tuple[bool, str]:
    try:
        gs_cfg = state.get("config", {}).get("google_sheets", {})
        if not gs_cfg.get("enabled", False):
            return True, "Disabled (not a blocker)"
        creds = state.get("config", {}).get("credentials", {}).get("gsheets", {})
        if not creds:
            return False, "No GSheets credentials found"
        from google.oauth2.service_account import Credentials
        Credentials.from_service_account_info(
            creds, scopes=["https://www.googleapis.com/auth/spreadsheets"])
        return True, "Credentials valid"
    except Exception as e:
        return False, f"GSheets error: {e}"


def _check_upstox_api(state: Dict[str, Any]) -> Tuple[bool, str]:
    try:
        headers = state.get("config", {}).get("headers", {})
        if not headers:
            return False, "No auth headers"
        from brokers.upstox.capital import get_capital
        cap = get_capital(headers, timeout=5)
        if cap is not None:
            return True, "API responsive"
        return False, "API returned None"
    except Exception as e:
        return False, f"API error: {e}"


def _check_trial_websocket(state: Dict[str, Any]) -> Tuple[bool, str]:
    """Quick WebSocket connectivity test -- connect and disconnect."""
    try:
        headers = state.get("config", {}).get("headers", {})
        if not headers.get("Authorization"):
            return False, "No auth token for WS test"

        auth_token = headers["Authorization"].replace("Bearer ", "")
        url = f"wss://api.upstox.com/v2/feed/market-data-feed/authorize?token={auth_token}"

        import websocket
        ws = websocket.create_connection(url, timeout=10)
        ws.recv()  # wait for first message
        ws.close()
        return True, "WebSocket connected and received data"
    except ImportError:
        return True, "websocket-client not installed (skipped)"
    except Exception as e:
        return False, f"WS error: {e}"
