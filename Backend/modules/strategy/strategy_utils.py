"""
strategy_utils — shared utility functions for strategy modules.

Functions:
  calculate_entry_limit_price  — ask-based entry price with slippage buffer.
  calculate_exit_limit_price   — bid-based exit price with slippage buffer.
  calculate_paper_charges      — simulate realistic NFO options round-trip charges.
  epoch_to_ist                 — convert epoch float to IST datetime string.
  filter_active_positions      — filter unified positions list to ACTIVE only.
  filter_closed_positions      — filter unified positions list to CLOSED or FAILED.

Notes:
  - Pure functions: no state, no I/O, no side effects (except epoch_to_ist uses datetime).
  - order_cfg from state["config"]["strategy"]["instrument_selection"]["order_placement"].
  - Entry uses ask + buffer → fills nearly as fast as a market order.
  - Exit uses bid - small buffer → competitive sell fills quickly.
  - calculate_paper_charges uses Upstox NFO options fee structure (as of 2024).
"""

from datetime import datetime
from zoneinfo import ZoneInfo

_IST = ZoneInfo("Asia/Kolkata")


# ---------------------------------------------------------------------------
# Order price helpers
# ---------------------------------------------------------------------------

def calculate_entry_limit_price(order_cfg: dict, option: dict) -> float:
    # Use ask + slippage buffer → fills nearly as fast as a market order on LIMIT.
    slippage_pct = order_cfg.get("entry_slippage_buffer_pct", 0.2)
    source       = order_cfg.get("entry_price_source", "ask")
    ltp          = option.get("ltpc", {}).get("ltp", 0.0)
    ask          = option.get("best_ask", {}).get("price", 0.0)
    bid          = option.get("best_bid", {}).get("price", 0.0)

    # No live orderbook (both ask and bid = 0 → market is closed / no tick data).
    # Apply zero slippage so entry = exit, avoiding artificial paper losses in testing.
    if order_cfg.get("disable_slippage_when_no_orderbook", True) and ask <= 0 and bid <= 0:
        return round(ltp, 2)

    if source == "ltp":
        return round(ltp * (1 + slippage_pct / 100), 2)

    if source == "ask" and ask > 0:
        return round(ask * (1 + slippage_pct / 100), 2)

    if source == "mid" and ask > 0 and bid > 0:
        mid = (ask + bid) / 2
        return round(mid * (1 + slippage_pct / 100), 2)

    if source == "bid" and bid > 0:
        return round(bid * (1 + slippage_pct / 100), 2)

    # Fallback: ltp + slippage (live market but thin orderbook)
    return round(ltp * (1 + slippage_pct / 100), 2)


def calculate_exit_limit_price(order_cfg: dict, option: dict) -> float:
    # Use bid - small buffer → competitive sell that fills almost immediately.
    slippage_pct = order_cfg.get("exit_slippage_buffer_pct", 0.1)
    source       = order_cfg.get("exit_price_source", "bid")
    ltp          = option.get("ltpc", {}).get("ltp", 0.0)
    ask          = option.get("best_ask", {}).get("price", 0.0)
    bid          = option.get("best_bid", {}).get("price", 0.0)

    # No live orderbook — use raw LTP so exit price matches entry (no slippage penalty).
    if order_cfg.get("disable_slippage_when_no_orderbook", True) and ask <= 0 and bid <= 0:
        return round(ltp, 2)

    if source == "ltp":
        return round(ltp * (1 - slippage_pct / 100), 2)

    if source == "bid" and bid > 0:
        return round(bid * (1 - slippage_pct / 100), 2)

    if source == "mid" and ask > 0 and bid > 0:
        mid = (ask + bid) / 2
        return round(mid * (1 - slippage_pct / 100), 2)

    if source == "ask" and ask > 0:
        return round(ask * (1 - slippage_pct / 100), 2)

    return round(ltp, 2)


# ---------------------------------------------------------------------------
# Paper mode charge simulation
# ---------------------------------------------------------------------------

def calculate_paper_charges(entry_price: float, exit_price: float, quantity: int) -> float:
    """
    Simulate realistic trading charges for an NFO options buy+sell round-trip.

    Upstox fee structure for NFO options (2024):
      Brokerage:       flat ₹20 per executed order (2 orders = ₹40)
      STT:             0.0125% on sell-side turnover only (Section 88E)
      Exchange (NFO):  0.053% on buy + sell turnover (NSE transaction charge)
      SEBI:            0.0001% on buy + sell turnover
      GST:             18% on (brokerage + exchange charges)
      Stamp duty:      0.003% on buy-side turnover only

    Returns total estimated charges in INR.
    """
    if entry_price <= 0 or exit_price <= 0 or quantity <= 0:
        return 0.0

    entry_turnover = entry_price * quantity
    exit_turnover  = exit_price  * quantity

    brokerage = 20.0 * 2                                    # ₹20/order × 2 orders
    stt       = exit_turnover  * 0.000125                   # 0.0125% sell-side only
    exchange  = (entry_turnover + exit_turnover) * 0.00053  # 0.053% both sides
    sebi      = (entry_turnover + exit_turnover) * 0.000001 # 0.0001% both sides
    gst       = (brokerage + exchange) * 0.18               # 18% on brokerage + exchange
    stamp     = entry_turnover * 0.00003                    # 0.003% buy-side only

    return round(brokerage + stt + exchange + sebi + gst + stamp, 2)


# ---------------------------------------------------------------------------
# Timestamp helper
# ---------------------------------------------------------------------------

def epoch_to_ist(epoch: float) -> str:
    # Convert epoch timestamp to IST datetime string (ms precision).
    # Explicitly uses IST timezone so output is correct regardless of server locale.
    if epoch <= 0:
        return ""
    return datetime.fromtimestamp(epoch, tz=_IST).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]


# ---------------------------------------------------------------------------
# Position list helpers (operate on already-extracted list — caller holds lock)
# ---------------------------------------------------------------------------

def filter_active_positions(positions: list) -> list:
    # Returns positions with status ACTIVE (entry filled, monitoring).
    return [p for p in positions if p["position_details"]["status"] == "ACTIVE"]


def filter_closed_positions(positions: list) -> list:
    # Returns positions with status CLOSED or FAILED.
    return [p for p in positions
            if p["position_details"]["status"] in ("CLOSED", "FAILED")]


def is_symbol_active(positions: list, symbol: str) -> bool:
    # Returns True if any ACTIVE position exists for this underlying symbol.
    return any(
        p["instrument_details"]["symbol"] == symbol
        for p in positions
        if p["position_details"]["status"] == "ACTIVE"
    )
