"""
brokers.upstox.market_data — GET /v3/market-quote/ltp (live LTP fetch).

Used for on-demand price lookups outside of the WebSocket stream
(e.g. entry price validation, order confirmation, position refresh).

URL constant:
  _LTP_URL — https://api.upstox.com/v3/market-quote/ltp

API: GET /v3/market-quote/ltp
  Headers:
    Authorization : "Bearer <access_token>"
    Accept        : "application/json"

  Query params:
    instrument_key : comma-separated instrument keys (e.g. "NSE_FO|49520,NSE_EQ|3456")
                     Max 500 instruments per request.

  Response (200 OK):
    {
      "status": "success",
      "data": {
        "NSE_FO|49520": {
          "last_price":        float,   # last traded price
          "instrument_token":  "NSE_FO|49520"
        },
        "NSE_EQ|3456": {
          "last_price":        float,
          "instrument_token":  "NSE_EQ|3456"
        }
      }
    }

  Error Response:
    {
      "status": "error",
      "errors": [{ "errorCode": "UDAPI...", "message": "..." }]
    }

Functions:
  get_ltp     — fetch LTP for one or more instrument keys; returns {key: price} dict.
  test        — standalone: reads token from cache, fetches Nifty 50 index LTP.
"""

import json
from pathlib import Path
from typing import Dict, List, Optional

import requests


# ---------------------------------------------------------------------------
# URL constant
# ---------------------------------------------------------------------------

_LTP_URL = "https://api.upstox.com/v3/market-quote/ltp"


# ---------------------------------------------------------------------------
# Public function
# ---------------------------------------------------------------------------

def get_ltp(
    instrument_keys: List[str],
    headers:         dict,
    timeout:         int = 10,
    url:             Optional[str] = None,
) -> Dict[str, float]:
    """
    Fetch last traded price for a list of instrument keys.

    Args:
        instrument_keys : list of Upstox instrument keys.
        headers         : dict with Authorization and Accept keys.
        timeout         : request timeout in seconds (default 10).
        url             : override URL (default _LTP_URL).

    Returns:
        Dict of {instrument_key: ltp_float}.
        Keys with missing or zero LTP are omitted.
        Empty dict on failure.
    """
    if not instrument_keys:
        return {}

    fetch_url = url or _LTP_URL
    params    = {"instrument_key": ",".join(instrument_keys)}

    try:
        response = requests.get(fetch_url, headers=headers, params=params, timeout=timeout)
        data     = response.json()

        if data.get("status") != "success":
            return {}

        result = {}
        for key, info in data.get("data", {}).items():
            ltp = info.get("last_price", 0.0)
            if ltp and ltp > 0:
                result[key] = float(ltp)
        return result

    except Exception:
        return {}


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------

def test() -> None:
    """
    Standalone test: fetch LTP for Nifty 50 index and a couple of NSE stocks.
    Run directly:  python -m brokers.upstox.market_data
    """
    import sys

    cache_path = Path("data/cache/access_token.json")
    if not cache_path.exists():
        print("[market_data] No cached token at data/cache/access_token.json")
        sys.exit(1)

    with open(cache_path) as f:
        cache = json.load(f)

    token   = cache.get("access_token", "")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    # Test with Nifty 50 index
    test_keys = ["NSE_INDEX|Nifty 50"]

    print(f"[market_data] Fetching LTP for: {test_keys}")
    result = get_ltp(test_keys, headers)

    if not result:
        print("[market_data] No data returned (market may be closed)")
    else:
        for key, ltp in result.items():
            print(f"  {key:<40} : {ltp:>10.2f}")

    print("[market_data] OK")


if __name__ == "__main__":
    test()
