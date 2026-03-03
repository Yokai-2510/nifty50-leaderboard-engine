"""
brokers.upstox.positions — GET /v2/portfolio/short-term-positions.

Fetches all intraday (short-term) positions for the current trading day.

URL constant:
  _POSITIONS_URL — https://api.upstox.com/v2/portfolio/short-term-positions

API: GET /v2/portfolio/short-term-positions
  Headers:
    Authorization : "Bearer <access_token>"
    Accept        : "application/json"

  Query params: none

  Response (200 OK):
    {
      "status": "success",
      "data": [
        {
          "exchange":           "NSE",          # exchange segment
          "multiplier":         1,              # lot multiplier
          "value":              float,          # current market value
          "pnl":                float,          # P&L (unrealized)
          "product":            "D",            # product type (D=Intraday, I=Delivery)
          "instrument_token":   "NSE_FO|...",   # full instrument key
          "average_price":      float,          # average buy price
          "buy_value":          float,          # total buy value
          "overnight_quantity": 0,              # held overnight (usually 0 for intraday)
          "day_buy_quantity":   int,            # quantity bought today
          "day_buy_price":      float,          # average buy price today
          "day_buy_value":      float,          # total buy value today
          "day_sell_quantity":  int,            # quantity sold today
          "day_sell_price":     float,          # average sell price today
          "day_sell_value":     float,          # total sell value today
          "quantity":           int,            # net quantity (0 = closed)
          "last_price":         float,          # current LTP from broker
          "unrealised":         float,          # unrealized P&L
          "realised":           float,          # realized P&L
          "sell_value":         float,          # total sell value
          "trading_symbol":     "INFY25JAN...", # human-readable symbol
          "close_price":        float,          # previous close
          "buy_quantity":       int,            # total buy quantity
          "sell_quantity":      int             # total sell quantity
        }
      ]
    }

  Error Response:
    {
      "status": "error",
      "errors": [{ "errorCode": "UDAPI...", "message": "..." }]
    }

Functions:
  get_positions   — fetch and return raw positions list from Upstox.
  test            — standalone: reads token from cache, calls get_positions, prints result.
"""

import json
from pathlib import Path
from typing import Optional, List

import requests


# ---------------------------------------------------------------------------
# URL constant
# ---------------------------------------------------------------------------

_POSITIONS_URL = "https://api.upstox.com/v2/portfolio/short-term-positions"


# ---------------------------------------------------------------------------
# Public function
# ---------------------------------------------------------------------------

def get_positions(headers: dict, timeout: int = 10) -> Optional[List[dict]]:
    """
    Fetch short-term (intraday) positions from Upstox.

    Args:
        headers : dict with Authorization and Accept keys.
        timeout : request timeout in seconds (default 10).

    Returns:
        List of position dicts, or None on failure.
        Empty list means no positions today.
    """
    try:
        response = requests.get(_POSITIONS_URL, headers=headers, timeout=timeout)
        data     = response.json()
        if data.get("status") == "success":
            return data.get("data", [])
        return None
    except Exception:
        return None


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------

def test() -> None:
    """
    Standalone test: reads cached token and calls get_positions.
    Run directly:  python -m brokers.upstox.positions
    """
    import sys

    cache_path = Path("data/cache/access_token.json")
    if not cache_path.exists():
        print("[positions] No cached token at data/cache/access_token.json")
        sys.exit(1)

    with open(cache_path) as f:
        cache = json.load(f)

    token   = cache.get("access_token", "")
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}

    print(f"[positions] Fetching {_POSITIONS_URL} ...")
    positions = get_positions(headers)

    if positions is None:
        print("[positions] API call failed or returned error")
        sys.exit(1)

    if not positions:
        print("[positions] No positions today")
    else:
        open_pos   = [p for p in positions if p.get("quantity", 0) != 0]
        closed_pos = [p for p in positions if p.get("quantity", 0) == 0]
        total_pnl  = sum(p.get("pnl", 0.0) for p in positions)

        print(f"[positions] Total     : {len(positions)}")
        print(f"[positions] Open      : {len(open_pos)}")
        print(f"[positions] Closed    : {len(closed_pos)}")
        print(f"[positions] Total PnL : ₹{total_pnl:,.2f}")
        print()

        header = f"  {'Symbol':<30} {'Qty':>6}  {'Avg':>8}  {'LTP':>8}  {'PnL':>10}"
        print(header)
        print("  " + "-" * (len(header) - 2))
        for p in positions:
            sym = p.get("trading_symbol", p.get("instrument_token", "?"))[:30]
            print(f"  {sym:<30} {p.get('quantity',0):>6}  "
                  f"{p.get('average_price',0):>8.2f}  "
                  f"{p.get('last_price',0):>8.2f}  "
                  f"{p.get('pnl',0):>10.2f}")

    print("[positions] OK")


if __name__ == "__main__":
    test()
