"""
strategy_utils — shared utility functions for strategy modules.

Functions:
  calculate_entry_limit_price  — ask-based entry price with slippage buffer.
  calculate_exit_limit_price   — bid-based exit price with slippage buffer.
  entry_data_is_valid          — freshness + quote-sanity gate before entry.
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
# Entry data validation (stale-tick / quote-sanity gate)
# ---------------------------------------------------------------------------

def entry_data_is_valid(option: dict, stock: dict, feed_ts_ms: int, cfg: dict) -> tuple:
    """Validate that an instrument's live data is fresh and sane before entry.

    Guards against recording an entry off a stale pre-open / settlement print
    (e.g. a deep-ITM PE quoted at ~2.5 when it is really ~400, which produced
    fake +15000% trades). Returns (ok: bool, reason: str, entry_price: float);
    entry_price is the ask (executable buy price) when a live book exists.

    cfg keys (all optional; safe defaults so no config change is required):
      enabled                 (bool,  default True)
      max_trade_age_ms        (int,   default 30000)  age = feed_ts - last_trade_time
      max_spread_pct          (float, default 0.15)   (ask - bid) / ask
      require_two_sided_quote (bool,  default True)    reject if no live bid/ask
      ltp_book_tolerance_pct  (float, default 0.02)    slack on bid <= ltp <= ask
    """
    ltpc = option.get("ltpc", {}) if option else {}
    try:
        ltp = float(ltpc.get("ltp", 0.0) or 0.0)
    except (TypeError, ValueError):
        return (False, "NO_LTP", 0.0)

    if not cfg.get("enabled", True):
        return (ltp > 0, "OK" if ltp > 0 else "NO_LTP", ltp)

    if ltp <= 0:
        return (False, "NO_LTP", 0.0)

    def _ms(v):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return 0

    # --- freshness: broker-clock age of the last trade (skip if unavailable) ---
    max_age = cfg.get("max_trade_age_ms", 30000)
    if feed_ts_ms and feed_ts_ms > 0:
        opt_ltt = _ms(ltpc.get("ltt", 0))
        stk_ltt = _ms(stock.get("ltt", 0)) if stock else 0
        if opt_ltt > 0 and (feed_ts_ms - opt_ltt) > max_age:
            return (False, "STALE_OPTION_TICK", 0.0)
        if stk_ltt > 0 and (feed_ts_ms - stk_ltt) > max_age:
            return (False, "STALE_STOCK_TICK", 0.0)

    # --- quote sanity ---
    bid = float(option.get("best_bid", {}).get("price", 0.0) or 0.0)
    ask = float(option.get("best_ask", {}).get("price", 0.0) or 0.0)
    if bid > 0 and ask > 0:
        if ask < bid:
            return (False, "CROSSED_BOOK", 0.0)
        if (ask - bid) / ask > cfg.get("max_spread_pct", 0.15):
            return (False, "WIDE_SPREAD", 0.0)
        tol = cfg.get("ltp_book_tolerance_pct", 0.02)
        if not (bid * (1 - tol) <= ltp <= ask * (1 + tol)):
            return (False, "LTP_OUTSIDE_BOOK", 0.0)
        return (True, "OK", ask)   # buy fills at ask; independent of last-trade print

    # no live two-sided quote (market closed / replay / illiquid)
    if cfg.get("require_two_sided_quote", True):
        return (False, "NO_TWO_SIDED_QUOTE", 0.0)
    return (True, "OK", ltp)


# ---------------------------------------------------------------------------
# Paper mode charge simulation
# ---------------------------------------------------------------------------

def calculate_paper_charges(entry_price: float, exit_price: float, quantity: int) -> float:
    """
    Simulate realistic trading charges for an NFO options buy+sell round-trip.

    Upstox fee structure for NFO options, rates current as of 2026-07:
      Brokerage:       flat ₹20 per executed order (2 orders = ₹40)
      STT:             0.15%    on SELL-side premium only   (from 01-Apr-2026)
      Exchange (NFO):  0.03553% on buy + sell premium       (from 01-Mar-2026)
      SEBI:            0.0001%  on buy + sell premium        (₹10 per crore)
      GST:             18% on (brokerage + exchange charges)
      Stamp duty:      0.003%   on BUY-side premium only

    Measured against a real session: at the median ticket of ~₹30,000 this comes
    to ~0.40% of premium for the round trip, which is what the strategies' cost
    gate assumes (charges_pct). Small tickets cost proportionally more, because
    the ₹40 brokerage is fixed: ~0.46% at a ₹21,000 ticket, ~0.33% at ₹49,000.

    NOTE ON BROKERAGE: orders placed through the Upstox **Developer API** are
    charged ₹10 per executed order, not ₹20, which would put the round trip at
    ~0.32% instead. ₹20 is kept deliberately — overstating cost makes the gate
    conservative, and a gate that is too generous is the more expensive error.

    Returns total estimated charges in INR.
    """
    if entry_price <= 0 or exit_price <= 0 or quantity <= 0:
        return 0.0

    entry_turnover = entry_price * quantity
    exit_turnover  = exit_price  * quantity

    brokerage = 20.0 * 2                                    # ₹20/order × 2 orders
    stt       = exit_turnover  * 0.0015                       # 0.15% sell-side on premium (01-Apr-2026)
    exchange  = (entry_turnover + exit_turnover) * 0.0003553  # NSE 0.03553% on premium (01-Mar-2026)
    sebi      = (entry_turnover + exit_turnover) * 0.000001 # 0.0001% both sides
    gst       = (brokerage + exchange) * 0.18               # 18% on brokerage + exchange
    stamp     = entry_turnover * 0.00003                    # 0.003% buy-side only

    return round(brokerage + stt + exchange + sebi + gst + stamp, 2)


# ---------------------------------------------------------------------------
# Timestamp helper
# ---------------------------------------------------------------------------

def epoch_to_ist(epoch: float) -> str:
    # Convert epoch timestamp to IST ISO 8601 string (ms precision, with +05:30 offset).
    # Unambiguous for frontend parsing — no GMT/IST confusion.
    if epoch <= 0:
        return ""
    return datetime.fromtimestamp(epoch, tz=_IST).isoformat(timespec="milliseconds")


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
