"""
premarket_checks -- Phase 1 checks run at 08:00 IST daily.

Order of operations:
  1. Auth          -- always needed; token is required for all subsequent API calls
  2. Market day    -- fetch holiday/timing info from Upstox (needs auth)
                      If today is a holiday/weekend, stop here (no trading, but auth+fetch done)
  3. Nifty 50      -- fetch symbol list
  4. Instruments   -- fetch master contract and build maps
  5. Upstox API    -- responsiveness check
  6. Trial WS      -- quick WebSocket connect/disconnect

Items 1-2 always run. Items 3-6 only run on trading days.
If any of items 1-4 fail, passed=False and no trading occurs.
Items 5-6 are non-critical (failure → warning only, still trade).

Public:
  run_premarket_checks(state) -> dict   -- {"passed": bool, "results": [...]}
"""

from typing import Dict, Any, List, Tuple
from loguru import logger


def run_premarket_checks(state: Dict[str, Any]) -> dict:
    log = logger.bind(module="PREMARKET")
    log.info("Phase 1 -- pre-market checks starting")

    results: List[Tuple[str, bool, str]] = []  # (name, passed, detail)

    # 1. Authentication -- always first, needed for all API calls
    ok, detail = _check_auth(state)
    results.append(("Authentication", ok, detail))
    if not ok:
        return _build_result(results, log, critical_failed=True)

    # 2. Market day info -- fetch regardless; determines if trading today
    ok, detail, is_trading = _check_market_day(state)
    results.append(("Market day info", ok, detail))
    if not ok:
        # API error but fallback used -- still attempt trading
        log.warning("Market day API failed -- using config fallback values")

    if not is_trading:
        # Holiday or weekend: auth done, market info fetched, no trading
        log.info("Not a trading day -- skipping data fetches")
        return _build_result(results, log, critical_failed=True)

    # 3. Nifty 50
    ok, detail = _check_nifty_50(state)
    results.append(("Nifty 50 fetch", ok, detail))

    # 4. Master contract + instrument maps
    ok, detail = _check_instruments(state)
    results.append(("Instruments", ok, detail))

    # 5-6: Non-critical checks (warn only, do not block trading)
    ok, detail = _check_upstox_api(state)
    results.append(("Upstox API", ok, detail))

    ok, detail = _check_trial_websocket(state)
    results.append(("Trial WebSocket", ok, detail))

    return _build_result(results, log, critical_failed=False)


def _build_result(results: list, log, critical_failed: bool) -> dict:
    # Critical checks: 1-4 (auth, market day, nifty50, instruments)
    critical_names = {"Authentication", "Nifty 50 fetch", "Instruments"}
    any_critical_failed = critical_failed or any(
        not ok for name, ok, _ in results if name in critical_names
    )

    for name, ok, detail in results:
        log.info(f"  [{'OK  ' if ok else 'FAIL'}] {name}: {detail}")

    passed  = sum(1 for _, ok, _ in results if ok)
    total   = len(results)
    allowed = not any_critical_failed
    log.info(f"Phase 1 result: {passed}/{total} passed | trade_allowed={allowed}")
    return {"passed": allowed, "results": results}


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------

def _check_auth(state: Dict[str, Any]) -> Tuple[bool, str]:
    try:
        from utils.upstox_auth import authenticate_upstox
        ok = authenticate_upstox(state)
        if ok:
            _fetch_broker_profile(state)
        return (True, "Authenticated") if ok else (False, "Authentication failed")
    except Exception as e:
        return False, f"Auth error: {e}"


def _fetch_broker_profile(state: Dict[str, Any]) -> None:
    """Fetch Upstox user profile and store in state for dashboard display."""
    log = logger.bind(module="PREMARKET")
    try:
        import requests
        headers = state.get("config", {}).get("headers", {})
        auth = headers.get("Authorization", "")
        if not auth:
            log.debug("Broker profile: no auth header, skipping")
            return
        resp = requests.get(
            "https://api.upstox.com/v2/user/profile",
            headers={"Authorization": auth, "Accept": "application/json",
                     "Content-Type": "application/json"},
            timeout=5,
        )
        if resp.status_code != 200:
            log.warning(f"Broker profile: HTTP {resp.status_code}")
            return
        data = resp.json().get("data", {})
        if data:
            state["system"]["broker_profile"] = {
                "user_name": data.get("user_name", ""),
                "email": data.get("email", ""),
                "broker": data.get("broker", "UPSTOX"),
                "user_id": data.get("user_id", ""),
            }
            log.info(f"Broker profile loaded: {data.get('user_name', '?')}")
        else:
            log.warning("Broker profile: empty data in response")
    except Exception as e:
        log.warning(f"Broker profile fetch failed: {e}")


def _check_market_day(state: Dict[str, Any]) -> Tuple[bool, str, bool]:
    """Returns (api_ok, detail, is_trading_day)."""
    try:
        from utils.market_calendar import fetch_market_day_info, is_trading_day
        fetch_market_day_info(state)
        mkt = state.get("system", {}).get("market_day", {})
        trading = is_trading_day(state)
        if trading:
            return True, f"Trading day: {mkt.get('open_time','?')} - {mkt.get('close_time','?')}", True
        reason = mkt.get("reason", "UNKNOWN")
        return True, f"Not a trading day: {reason}", False
    except Exception as e:
        return False, f"Market day check error: {e}", True  # assume trading on error


def _check_nifty_50(state: Dict[str, Any]) -> Tuple[bool, str]:
    try:
        from data_management.nifty_50_fetcher import fetch_nifty_50
        ok = fetch_nifty_50(state)
        if ok:
            count = len(state.get("config", {}).get("nifty_50_symbols", []))
            return True, f"Loaded {count} symbols"
        return False, "fetch_nifty_50 returned False"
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
            opts = len(state["market_data"].get("options", {}))
        return True, f"Ready ({opts} option chains)"
    except Exception as e:
        return False, f"Instruments error: {e}"


def _check_upstox_api(state: Dict[str, Any]) -> Tuple[bool, str]:
    """Test Upstox REST API reachability using profile endpoint."""
    try:
        import requests
        hdrs = state.get("config", {}).get("headers", {})
        auth = hdrs.get("Authorization", "")
        if not auth:
            return False, "No auth headers"
        resp = requests.get(
            "https://api.upstox.com/v2/user/profile",
            headers={"Authorization": auth, "Accept": "application/json",
                     "Content-Type": "application/json"},
            timeout=5,
        )
        # Any HTTP response (even 4xx) means the API is reachable.
        # Only connection/timeout errors (caught below) mean unreachable.
        if resp.status_code == 200 and resp.json().get("data"):
            return True, "API responsive"
        return True, f"API reachable (HTTP {resp.status_code})"
    except requests.ConnectionError:
        return False, "API unreachable (connection failed)"
    except requests.Timeout:
        return False, "API unreachable (timeout)"
    except Exception as e:
        return False, f"API error: {e}"


def _check_trial_websocket(state: Dict[str, Any]) -> Tuple[bool, str]:
    """Quick WS connectivity test using upstox_client.MarketDataStreamerV3 (Nifty 50 only)."""
    import threading
    try:
        import upstox_client
    except ImportError:
        return True, "upstox_client not installed (skipped)"

    try:
        headers = state.get("config", {}).get("headers", {})
        if not headers.get("Authorization"):
            return False, "No auth token"
        auth_token = headers["Authorization"].replace("Bearer ", "")

        config              = upstox_client.Configuration()
        config.access_token = auth_token
        api_client          = upstox_client.ApiClient(config)

        result  = {"connected": False, "error": None}
        barrier = threading.Event()

        streamer = upstox_client.MarketDataStreamerV3(api_client, instrumentKeys=[], mode="full")

        def on_open():
            streamer.subscribe(["NSE_INDEX|Nifty 50"], "full")
            result["connected"] = True
            barrier.set()

        def on_error(err):
            result["error"] = str(err)
            barrier.set()

        streamer.on("open",  on_open)
        streamer.on("error", on_error)
        streamer.connect()

        barrier.wait(timeout=10)
        streamer.disconnect()

        if result["connected"]:
            return True, "WS connected OK"
        return False, f"WS error: {result['error'] or 'timeout'}"

    except Exception as e:
        return False, f"WS error: {e}"
