"""
instrument_selection — picks the option strike to trade after direction is determined.

Flow:
  1. select_instrument: reads instrument_selection config → custom or dynamic mode.
  2. custom mode: resolves moneyness (ATM/OTM/ITM) + strike_offset → nearest valid strike.
  3. dynamic mode: scores all candidate strikes using option ring buffer momentum data;
     returns the strike with the highest momentum score, falling back to ATM.

Functions:
  select_instrument        — main entry; returns (option_dict, strike, reject_reason).
  _select_custom           — ATM/OTM/ITM + numeric offset; pure position in strike list.
  _select_dynamic          — scores candidates by premium velocity + bid imbalance + volume.
  _score_strike            — computes momentum score for one strike from ring buffer data.
  _validate_option_data    — checks LTP > 0 and instrument_key present.
  _find_atm_strike         — finds closest strike to spot price.
  _apply_offset            — shifts ATM index by offset within the sorted strike list.

Notes:
  - custom strike_offset: 0 = exact ATM/OTM/ITM, 1 = one strike further out, etc.
  - OTM for CE = higher strikes; OTM for PE = lower strikes (caller passes correct chain).
  - dynamic mode falls back to custom(ATM, 0) when ring buffer is too thin.
  - option_ring_buffers keyed by instrument_key; each entry is a SmartSnapshot dict with metrics.
  - All pricing reads come from state["market_data"]["options"] under market_data lock.

Order placement guidance (via config instrument_selection.order_placement):
  - entry: use ask price + slippage_buffer_pct to get nearly-instant fills on LIMIT orders.
  - exit:  use bid price - slippage_buffer_pct to ensure quick fills on exit.
"""

from typing import Optional


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def select_instrument(
    state:               dict,
    symbol:              str,
    option_type:         str,
    ltp:                 float,
    option_ring_buffers: dict,
) -> tuple:
    # Returns (option_dict, strike, reject_reason).
    # option_dict is None on failure; reject_reason is "" on success.
    cfg  = state["config"]["strategy"]["instrument_selection"]
    mode = cfg.get("mode", "custom")

    with state["locks"]["market_data"]:
        option_chain = state["market_data"]["options"].get(symbol, {}).get(option_type, {})

    if not option_chain:
        return None, 0, "NO_OPTION_CHAIN"

    if mode == "dynamic":
        return _select_dynamic(option_chain, ltp, option_ring_buffers, cfg)
    else:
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
# Dynamic selection — momentum scoring across candidate strikes
# ---------------------------------------------------------------------------

def _select_dynamic(
    option_chain:        dict,
    spot:                float,
    option_ring_buffers: dict,
    cfg:                 dict
) -> tuple:
    # Scores all candidate strikes in ATM ± candidate_range and returns the best.
    # Falls back to ATM (custom mode) if ring buffers are too thin.
    dynamic_cfg     = cfg.get("dynamic", {})
    candidate_range = dynamic_cfg.get("candidate_range", 5)

    strikes = sorted(option_chain.keys())
    if not strikes:
        return None, 0, "NO_STRIKES"

    atm_idx     = _find_atm_index(strikes, spot)
    lo          = max(0, atm_idx - candidate_range)
    hi          = min(len(strikes) - 1, atm_idx + candidate_range)
    candidates  = strikes[lo:hi + 1]

    best_strike = None
    best_score  = float("-inf")
    any_scored  = False

    for strike in candidates:
        option = option_chain.get(strike)
        if option is None:
            continue

        ikey  = option.get("instrument_key", "")
        score = _score_strike(ikey, option, option_ring_buffers, dynamic_cfg)

        if score is None:
            continue

        any_scored = True
        if score > best_score:
            best_score  = score
            best_strike = strike

    if not any_scored or best_strike is None:
        # Fallback to plain ATM if ring buffers too thin
        return _select_custom(option_chain, spot, "ATM", 0)

    option = option_chain[best_strike]
    valid, reason = _validate_option_data(option)
    if not valid:
        return _select_custom(option_chain, spot, "ATM", 0)

    return option, best_strike, ""


def _score_strike(
    instrument_key:      str,
    option:              dict,
    option_ring_buffers: dict,
    dynamic_cfg:         dict
) -> Optional[float]:
    # Computes a composite momentum score from pre-computed smart snapshot metrics.
    # Returns None if snapshot is not yet valid.
    vel_weight   = dynamic_cfg.get("velocity_weight", 0.5)
    imbal_weight = dynamic_cfg.get("imbalance_weight", 0.3)
    vol_weight   = dynamic_cfg.get("volume_weight", 0.2)

    snap = option_ring_buffers.get(instrument_key)
    if snap is None:
        return None

    metrics = snap.get("metrics", {})
    if not metrics.get("valid"):
        return None

    velocity         = metrics.get("velocity_pct", 0.0)
    latest_imbalance = metrics.get("depth_pressure", 0.0)
    oi_signal        = 1.0 if option.get("oi", 0) > 0 else 0.0

    return (velocity * vel_weight) + (latest_imbalance * imbal_weight) + (oi_signal * vol_weight)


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
    # Use ask price + slippage buffer → fills nearly as fast as a market order.
    slippage_pct = order_cfg.get("entry_slippage_buffer_pct", 0.2)
    source       = order_cfg.get("entry_price_source", "ask")
    ltp          = option.get("ltpc", {}).get("ltp", 0.0)
    ask          = option.get("best_ask", {}).get("price", 0.0)
    bid          = option.get("best_bid", {}).get("price", 0.0)

    # No live orderbook (ask=0 AND bid=0 → market closed / no tick data).
    # Use raw LTP so entry = exit, no artificial paper losses during testing.
    if order_cfg.get("disable_slippage_when_no_orderbook", True) and ask <= 0 and bid <= 0:
        return round(ltp, 2)

    if source == "ask" and ask > 0:
        return round(ask * (1 + slippage_pct / 100), 2)

    return round(ltp * (1 + slippage_pct / 100), 2)


def calculate_exit_limit_price(order_cfg: dict, option: dict) -> float:
    # Use bid price - small buffer → competitive sell that fills almost immediately.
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
