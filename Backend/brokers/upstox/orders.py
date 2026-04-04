"""
brokers.upstox.orders — order placement, status polling, and bulk exit.

Functions:
  place_order          — POST /v3/order/place; returns {success, order_id, response, error}.
  get_order_status     — GET /v2/order/details; returns {success, data, error}.
  exit_all_positions   — POST /v2/order/positions/exit; exits all open intraday positions.
  save_api_log         — persist raw API response JSON to api_logs dir for audit.
"""

import json
import time
import requests
from pathlib import Path
from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

_IST = ZoneInfo("Asia/Kolkata")

from brokers.upstox.rate_limiter import increment_rate_counter


# ---------------------------------------------------------------------------
# URL constants
# ---------------------------------------------------------------------------

_ORDER_PLACE_URL   = "https://api-hft.upstox.com/v3/order/place"
_ORDER_DETAILS_URL = "https://api.upstox.com/v2/order/details"
_EXIT_ALL_URL      = "https://api.upstox.com/v2/order/positions/exit"


# ---------------------------------------------------------------------------
# Public functions
# ---------------------------------------------------------------------------

def place_order(
    api_cfg:          dict,
    order_cfg:        dict,
    headers:          dict,
    api_state:        dict,
    instrument_token: str,
    quantity:         int,
    price:            float,
    transaction_type: str,
    tag:              str,
    validity:         Optional[str] = None,
) -> dict:
    """
    Place a LIMIT order on Upstox.

    Args:
        api_cfg          : api section from state["config"]["api"].
        order_cfg        : order_details section from strategy_configs.
        headers          : dict with Authorization + Content-Type.
        api_state        : state["positions"]["api_state"] for rate limiting.
        instrument_token : full instrument key e.g. "NSE_FO|49520".
        quantity         : number of units.
        price            : limit price.
        transaction_type : "BUY" or "SELL".
        tag              : order tag string (max 20 chars).

    Returns:
        {
          "success":  bool,
          "order_id": str or None,
          "response": dict,
          "error":    str or None,
        }
    """
    payload = {
        "instrument_token":   instrument_token,
        "quantity":           quantity,
        "product":            order_cfg.get("product",            "D"),
        "validity":           validity or order_cfg.get("validity", "DAY"),
        "price":              price,
        "order_type":         order_cfg.get("order_type",         "LIMIT"),
        "transaction_type":   transaction_type,
        "tag":                tag,
        "disclosed_quantity": order_cfg.get("disclosed_quantity", 0),
        "trigger_price":      order_cfg.get("trigger_price",      0.0),
        "is_amo":             order_cfg.get("is_amo",             False),
        "slice":              True,
    }

    url     = api_cfg.get("order_place_url", _ORDER_PLACE_URL)
    timeout = api_cfg.get("order_request_timeout", 10)

    try:
        response = requests.post(url, json=payload, headers=headers, timeout=timeout)
        data     = response.json()
        increment_rate_counter(api_state, "order")

        if response.status_code == 200 and data.get("status") == "success":
            return {
                "success":  True,
                "order_id": data["data"]["order_ids"][0],
                "response": data,
                "error":    None,
            }

        return {
            "success":  False,
            "order_id": None,
            "response": data,
            "error":    data.get("errors", "UNKNOWN_ERROR"),
        }

    except Exception as e:
        return {
            "success":  False,
            "order_id": None,
            "response": {"error": str(e)},
            "error":    f"API_EXCEPTION: {e}",
        }


def get_order_status(api_cfg: dict, headers: dict, api_state: dict, order_id: str) -> dict:
    """
    Poll fill status for a given order_id.

    Returns:
        { "success": bool, "data": dict or None, "error": str or None }
    """
    url     = api_cfg.get("order_details_url", _ORDER_DETAILS_URL)
    timeout = api_cfg.get("order_request_timeout", 10)

    try:
        response = requests.get(
            url, headers=headers, params={"order_id": order_id}, timeout=timeout
        )
        data = response.json()
        increment_rate_counter(api_state, "order")
        return {"success": True, "data": data.get("data"), "error": None}

    except Exception as e:
        return {"success": False, "data": None, "error": str(e)}


def exit_all_positions(api_cfg: dict, headers: dict, api_state: dict) -> dict:
    """
    Exit all open intraday positions in one API call.

    POST /v2/order/positions/exit  (empty body)

    Returns:
        {
          "success":    bool,
          "order_ids":  list[str],
          "total":      int,
          "successful": int,
          "errors":     int,
          "response":   dict,
          "error":      str or None,
        }
    """
    url     = api_cfg.get("exit_all_url", _EXIT_ALL_URL)
    timeout = api_cfg.get("order_request_timeout", 10)

    try:
        response = requests.post(url, json={}, headers=headers, timeout=timeout)
        data     = response.json()
        increment_rate_counter(api_state, "order")

        if response.status_code == 200 and data.get("status") == "success":
            summary = data.get("summary", {})
            return {
                "success":    True,
                "order_ids":  data.get("data", {}).get("order_ids", []),
                "total":      summary.get("total", 0),
                "successful": summary.get("success", 0),
                "errors":     summary.get("error", 0),
                "response":   data,
                "error":      None,
            }

        return {
            "success":    False,
            "order_ids":  [],
            "total":      0,
            "successful": 0,
            "errors":     0,
            "response":   data,
            "error":      str(data.get("errors", "UNKNOWN")),
        }

    except Exception as e:
        return {
            "success":    False,
            "order_ids":  [],
            "total":      0,
            "successful": 0,
            "errors":     0,
            "response":   {"error": str(e)},
            "error":      f"API_EXCEPTION: {e}",
        }


def save_api_log(api_logs_path: str, log_type: str, response: dict, identifier: str) -> None:
    """
    Persist raw API response JSON to api_logs directory for audit/debugging.

    log_type "positions_sync" uses a fixed LATEST filename to avoid accumulation.
    """
    try:
        logs_dir  = Path(api_logs_path)
        logs_dir.mkdir(parents=True, exist_ok=True)

        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
        filename  = (
            "positions_sync_LATEST.json"
            if log_type == "positions_sync"
            else f"{log_type}_{identifier}_{timestamp}.json"
        )

        entry = {
            "log_type":        log_type,
            "identifier":      identifier,
            "timestamp_epoch": time.time(),
            "timestamp_ist":   datetime.now(_IST).isoformat(timespec="milliseconds"),
            "response":        response,
        }

        with open(logs_dir / filename, "w") as f:
            json.dump(entry, f, indent=2)

    except Exception as e:
        print(f"[SYS] API_LOG ERROR saving {log_type}: {e}")


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------

def test() -> None:
    """
    Standalone test: reads cached token and fetches status of a dummy order id
    (expected to return 'not found' — no actual order placed).
    Run directly:  python -m brokers.upstox.orders
    """
    import sys

    cache_path = Path("data/cache/access_token.json")
    if not cache_path.exists():
        print("[orders] No cached token at data/cache/access_token.json")
        sys.exit(1)

    with open(cache_path) as f:
        cache = json.load(f)

    token   = cache.get("access_token", "")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json",
               "Content-Type": "application/json"}
    api_cfg = {}
    api_state = {
        "last_request_second":           0,
        "order_requests_this_second":    0,
        "position_requests_this_second": 0,
        "last_order_place":              0.0,
    }

    dummy_order_id = "000000000000000"
    print(f"[orders] Fetching status for dummy order_id={dummy_order_id} ...")
    result = get_order_status(api_cfg, headers, api_state, dummy_order_id)

    print(f"[orders] Success : {result['success']}")
    print(f"[orders] Data    : {result.get('data')}")
    print(f"[orders] Error   : {result.get('error')}")
    print("[orders] OK (error expected for dummy order_id)")


if __name__ == "__main__":
    test()
