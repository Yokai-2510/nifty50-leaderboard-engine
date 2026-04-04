"""
brokers.upstox.capital — GET /v2/user/get-funds-and-margin.

Fetches available funds and margin breakdown for all segments.

URL constant:
  _CAPITAL_URL — https://api.upstox.com/v2/user/get-funds-and-margin

API: GET /v2/user/get-funds-and-margin
  Headers:
    Authorization : "Bearer <access_token>"
    Accept        : "application/json"

  Query params: none (returns all segments)

  Response (200 OK):
    {
      "status": "success",
      "data": {
        "equity": {
          "available_margin":  float,   # cash available to trade
          "used_margin":       float,   # margin currently blocked
          "payin_amount":      float,   # today's payin
          "span_margin":       float,   # SPAN margin used
          "adhoc_margin":      float,   # adhoc margin
          "notional_cash":     float,   # total notional cash
          "exposure_margin":   float,   # exposure margin used
          "option_premium":    float,   # option premium blocked
          "t1_fund":           float,   # T+1 funds
          "realized_mtm":      float,   # realized MTM
          "unrealized_mtm":    float    # unrealized MTM
        },
        "commodity": {                  # present if commodity segment enabled
          "available_margin":  float,
          "used_margin":       float
        }
      }
    }

  Error Response:
    {
      "status": "error",
      "errors": [{ "errorCode": "UDAPI...", "message": "...", "propertyPath": null }]
    }

Functions:
  get_capital   — fetch and return raw capital data dict from Upstox.
  test          — standalone: reads token from cache, calls get_capital, prints result.
"""

import json
from pathlib import Path
from typing import Optional

import requests


# ---------------------------------------------------------------------------
# URL constant
# ---------------------------------------------------------------------------

_CAPITAL_URL = "https://api.upstox.com/v2/user/get-funds-and-margin"


# ---------------------------------------------------------------------------
# Public function
# ---------------------------------------------------------------------------

def get_capital(headers: dict, timeout: int = 10) -> Optional[dict]:
    """
    Fetch funds and margin data from Upstox.

    Args:
        headers : dict with Authorization and Accept keys.
        timeout : request timeout in seconds (default 10).

    Returns:
        data dict with 'equity' (and optionally 'commodity') keys,
        or None on failure.
    """
    try:
        response = requests.get(_CAPITAL_URL, headers=headers, timeout=timeout)
        data     = response.json()
        if data.get("status") == "success":
            return data.get("data")
        return None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------

def test() -> None:
    """
    Standalone test: reads cached token and calls get_capital.
    Run directly:  python -m brokers.upstox.capital
    """
    import sys

    cache_path = Path("data/cache/access_token.json")
    if not cache_path.exists():
        print("[capital] No cached token at data/cache/access_token.json")
        sys.exit(1)

    with open(cache_path) as f:
        cache = json.load(f)

    token   = cache.get("access_token", "")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    print(f"[capital] Fetching {_CAPITAL_URL} ...")
    data = get_capital(headers)

    if data is None:
        print("[capital] API call failed or returned error")
        sys.exit(1)

    eq = data.get("equity", {})
    print(f"[capital] Available margin : ₹{eq.get('available_margin', 0):>12,.2f}")
    print(f"[capital] Used margin      : ₹{eq.get('used_margin',      0):>12,.2f}")
    print(f"[capital] Payin amount     : ₹{eq.get('payin_amount',     0):>12,.2f}")
    print(f"[capital] Notional cash    : ₹{eq.get('notional_cash',    0):>12,.2f}")
    print(f"[capital] Span margin      : ₹{eq.get('span_margin',      0):>12,.2f}")
    print(f"[capital] Exposure margin  : ₹{eq.get('exposure_margin',  0):>12,.2f}")

    if "commodity" in data:
        com = data["commodity"]
        print(f"[capital] Commodity avail  : ₹{com.get('available_margin', 0):>12,.2f}")

    print("[capital] OK")


if __name__ == "__main__":
    test()
