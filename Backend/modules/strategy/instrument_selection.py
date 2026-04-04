"""
instrument_selection — picks the option strike to trade after direction is determined.

Flow:
  1. select_instrument: resolves moneyness (ATM/OTM/ITM) + strike_offset -> nearest valid strike.

Functions:
  select_instrument        — main entry; returns (option_dict, strike, reject_reason).
  _select_custom           — ATM/OTM/ITM + numeric offset; pure position in strike list.
  _validate_option_data    — checks LTP > 0 and instrument_key present.
  _find_atm_strike         — finds closest strike to spot price.
  _apply_offset            — shifts ATM index by offset within the sorted strike list.

Notes:
  - custom strike_offset: 0 = exact ATM/OTM/ITM, 1 = one strike further out, etc.
  - OTM for CE = higher strikes; OTM for PE = lower strikes (caller passes correct chain).
  - All pricing reads come from state["market_data"]["options"] under market_data lock.

Order placement guidance (via config instrument_selection.order_placement):
  - entry: use ask price + slippage_buffer_pct to get nearly-instant fills on LIMIT orders.
  - exit:  use bid price - slippage_buffer_pct to ensure quick fills on exit.
"""


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def select_instrument(
    state:       dict,
    symbol:      str,
    option_type: str,
    ltp:         float,
) -> tuple:
    # Returns (option_dict, strike, reject_reason).
    # option_dict is None on failure; reject_reason is "" on success.
    cfg = state["config"]["strategy"]["instrument_selection"]

    with state["locks"]["market_data"]:
        option_chain = state["market_data"]["options"].get(symbol, {}).get(option_type, {})

    if not option_chain:
        return None, 0, "NO_OPTION_CHAIN"

    moneyness = cfg.get("moneyness", "ATM")
    offset    = cfg.get("strike_offset", 0)
    return _select_custom(option_chain, ltp, moneyness, offset)


# ---------------------------------------------------------------------------
# Custom selection — ATM / OTM / ITM + numeric offset
# ---------------------------------------------------------------------------

def _select_custom(
    option_chain: dict,
    spot:         float,
    moneyness:    str,
    offset:       int
) -> tuple:
    # Finds the right strike based on moneyness bucket and numeric offset.
    strikes = sorted(option_chain.keys())
    if not strikes:
        return None, 0, "NO_STRIKES"

    atm_idx    = _find_atm_index(strikes, spot)
    target_idx = _apply_offset(atm_idx, strikes, moneyness, offset)
    strike     = strikes[target_idx]
    option     = option_chain.get(strike)

    if option is None:
        return None, strike, "NO_OPTION_DATA"

    valid, reason = _validate_option_data(option)
    if not valid:
        return None, strike, reason

    return option, strike, ""


def _find_atm_index(strikes: list, spot: float) -> int:
    # Returns the index of the strike closest to spot.
    return min(range(len(strikes)), key=lambda i: abs(strikes[i] - spot))


def _apply_offset(atm_idx: int, strikes: list, moneyness: str, offset: int) -> int:
    # Shifts the ATM index toward the appropriate direction for OTM/ITM.
    # For OTM CE: higher strikes (index + 1 + offset)
    # For ITM CE: lower strikes (index - 1 - offset)
    # Note: caller passes the correct chain (CE or PE), so OTM direction is always "up".
    if moneyness == "ATM":
        idx = atm_idx + offset
    elif moneyness == "OTM":
        idx = atm_idx + 1 + offset
    elif moneyness == "ITM":
        idx = atm_idx - 1 - offset
    else:
        idx = atm_idx

    # Clamp to valid range; fall back to ATM on out-of-bounds
    if idx < 0 or idx >= len(strikes):
        idx = atm_idx
    return idx


# ---------------------------------------------------------------------------
# Option data validation
# ---------------------------------------------------------------------------

def _validate_option_data(option: dict) -> tuple:
    # Ensures the option has live LTP and a valid instrument key.
    ltp = option.get("ltpc", {}).get("ltp", 0.0)
    if ltp <= 0:
        return False, "OPTION_LTP_ZERO"
    if not option.get("instrument_key"):
        return False, "NO_INSTRUMENT_KEY"
    return True, ""


# ---------------------------------------------------------------------------
# Limit price helpers (fast fills on LIMIT orders)
# ---------------------------------------------------------------------------

def calculate_entry_limit_price(order_cfg: dict, option: dict) -> float:
    # Use ask price + slippage buffer -> fills nearly as fast as a market order.
    slippage_pct = order_cfg.get("entry_slippage_buffer_pct", 0.2)
    source       = order_cfg.get("entry_price_source", "ask")
    ltp          = option.get("ltpc", {}).get("ltp", 0.0)
    ask          = option.get("best_ask", {}).get("price", 0.0)
    bid          = option.get("best_bid", {}).get("price", 0.0)

    # No live orderbook (ask=0 AND bid=0 -> market closed / no tick data).
    # Use raw LTP so entry = exit, no artificial paper losses during testing.
    if order_cfg.get("disable_slippage_when_no_orderbook", True) and ask <= 0 and bid <= 0:
        return round(ltp, 2)

    if source == "ask" and ask > 0:
        return round(ask * (1 + slippage_pct / 100), 2)

    return round(ltp * (1 + slippage_pct / 100), 2)


def calculate_exit_limit_price(order_cfg: dict, option: dict) -> float:
    # Use bid price - small buffer -> competitive sell that fills almost immediately.
    slippage_pct = order_cfg.get("exit_slippage_buffer_pct", 0.1)
    source       = order_cfg.get("exit_price_source", "bid")
    ltp          = option.get("ltpc", {}).get("ltp", 0.0)
    ask          = option.get("best_ask", {}).get("price", 0.0)
    bid          = option.get("best_bid", {}).get("price", 0.0)

    # No live orderbook — use raw LTP so exit matches entry (no slippage penalty).
    if order_cfg.get("disable_slippage_when_no_orderbook", True) and ask <= 0 and bid <= 0:
        return round(ltp, 2)

    if source == "bid" and bid > 0:
        return round(bid * (1 - slippage_pct / 100), 2)

    return round(ltp, 2)
