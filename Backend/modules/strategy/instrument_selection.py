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
  - moneyness/direction is read from config key `strike_reference` (ATM/OTM/ITM);
    `moneyness` is accepted as a legacy alias.
  - Offset direction is resolved per option_type: CE OTM = higher strikes, PE OTM =
    lower strikes (and vice-versa for ITM), so the same offset is symmetric for CE/PE.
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
    cfg:         dict = None,
) -> tuple:
    # Returns (option_dict, strike, reject_reason).
    # option_dict is None on failure; reject_reason is "" on success.
    # cfg: per-strategy instrument_selection block; None → global section
    # (identical behavior for callers that don't pass one).
    if cfg is None:
        cfg = state["config"]["strategy"]["instrument_selection"]

    with state["locks"]["market_data"]:
        option_chain = state["market_data"]["options"].get(symbol, {}).get(option_type, {})

    if not option_chain:
        return None, 0, "NO_OPTION_CHAIN"

    moneyness = cfg.get("strike_reference", cfg.get("moneyness", "ATM"))
    offset    = cfg.get("strike_offset", 0)
    return _select_custom(option_chain, ltp, moneyness, offset, option_type)


# ---------------------------------------------------------------------------
# Custom selection — ATM / OTM / ITM + numeric offset
# ---------------------------------------------------------------------------

def _select_custom(
    option_chain: dict,
    spot:         float,
    moneyness:    str,
    offset:       int,
    option_type:  str,
) -> tuple:
    # Finds the right strike based on moneyness bucket and numeric offset.
    strikes = sorted(option_chain.keys())
    if not strikes:
        return None, 0, "NO_STRIKES"

    atm_idx    = _find_atm_index(strikes, spot)
    target_idx = _apply_offset(atm_idx, strikes, moneyness, offset, option_type)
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


def _apply_offset(atm_idx: int, strikes: list, moneyness: str, offset: int, option_type: str) -> int:
    # Shifts the ATM index toward the correct moneyness direction for CE vs PE.
    #
    # Strikes are sorted ascending, so a higher index = higher strike.
    #   CE: OTM = higher strikes (above spot), ITM = lower strikes (below spot)
    #   PE: OTM = lower strikes  (below spot), ITM = higher strikes (above spot)
    # We capture this with a direction multiplier so the same offset produces a
    # symmetric, correct result for both option types.
    #
    #   strike_offset semantics: 0 = the ATM strike (for ATM bucket) or the
    #   first ITM/OTM strike (for ITM/OTM buckets); N = N strikes further in
    #   that direction.
    otm_dir = 1 if str(option_type).upper() == "CE" else -1

    m = str(moneyness).upper()
    if m == "OTM":
        idx = atm_idx + otm_dir * (1 + offset)
    elif m == "ITM":
        idx = atm_idx - otm_dir * (1 + offset)
    else:  # ATM (default): offset moves outward (toward OTM) by `offset` strikes
        idx = atm_idx + otm_dir * offset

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

def fair_value(option: dict) -> float:
    # The honest mark: mid when both sides are quoted, LTP otherwise. Same
    # definition the position monitor marks P&L against, so an order priced
    # against this is priced against what the position is actually worth.
    bid = float(option.get("best_bid", {}).get("price", 0.0) or 0.0)
    ask = float(option.get("best_ask", {}).get("price", 0.0) or 0.0)
    if bid > 0 and ask > 0 and ask >= bid:
        return (bid + ask) / 2.0
    return float(option.get("ltpc", {}).get("ltp", 0.0) or 0.0)


def _clamp_to_fair_value(price: float, option: dict, order_cfg: dict,
                         side: str) -> float:
    # Refuses to price an order absurdly far from fair value.
    #
    # The top of book is normally within a fraction of a percent of mid and
    # this never binds. It exists for the case where one side is junk: a bid
    # of 49.88 against a mid of 117.50 is not a price, it is the absence of
    # one, and crossing to it hands away 58% of the position. Measured on
    # 2026-07-30 (ULTRACEMCO, booked -63.67% on a -13.55% move) and 07-28
    # (BEL, Rs -25,123).
    #
    # 0 disables, matching how every other percentage cutoff here treats 0.
    limit_pct = float(order_cfg.get("max_limit_deviation_pct", 10.0) or 0)
    if limit_pct <= 0:
        return price
    fv = fair_value(option)
    if fv <= 0:
        return price
    if side == "SELL":
        floor = fv * (1 - limit_pct / 100.0)
        return round(max(price, floor), 2)
    ceiling = fv * (1 + limit_pct / 100.0)
    return round(min(price, ceiling), 2)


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
        return _clamp_to_fair_value(round(ask * (1 + slippage_pct / 100), 2),
                                    option, order_cfg, "BUY")

    return _clamp_to_fair_value(round(ltp * (1 + slippage_pct / 100), 2),
                                option, order_cfg, "BUY")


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
        return _clamp_to_fair_value(round(bid * (1 - slippage_pct / 100), 2),
                                    option, order_cfg, "SELL")

    return round(ltp, 2)
