"""
direction_prediction — determines CE or PE from three configurable modes.

Flow:
  1. predict_direction: reads config mode → dispatches to the right predictor.
  2. Returns option_type ("CE" | "PE") and raw direction ("BULLISH" | "BEARISH" | "NEUTRAL").
  3. Caller (entry_filters) uses option_type for instrument selection and direction for
     conflict checks (GAINER must not see BEARISH; LOSER must not see BULLISH).

Modes:
  basic              — GAINER → CE, LOSER → PE. No analysis, pure category mapping.
  post_settlement_bias — Sums CE and PE option premiums across strike_count strikes around
                         ATM (or across OTM/ITM bucket strikes), compares current total vs
                         the 09:10 pre-market settlement snapshot total.
                         If CE sum rose more than PE sum → BULLISH bias.
  ring_buffer_bias   — Sums pre-computed velocity_pct across strike_count CE and PE strikes
                       in the configured bucket (ATM, OTM, or ITM).
                       CE velocity sum > PE velocity sum → BULLISH.
                       Falls back to basic if snapshot metrics are not yet valid.

Multi-strike summation:
  For ATM: only the single ATM strike is used (strike_count=1 in effect).
  For OTM: strike_count OTM strikes going outward from ATM.
  For ITM: strike_count ITM strikes going inward from ATM.
  This gives a more robust comparison than comparing one single CE vs one PE strike.

Functions:
  predict_direction            — main entry; returns (option_type, direction).
  _basic_direction             — pure category mapping; no market data needed.
  _post_settlement_bias        — reads state["market_data"]["pre_settlement_option_premiums"].
  _ring_buffer_bias            — reads option_snapshots["metrics"]["velocity_pct"].
  _get_velocity                — helper; reads velocity from a smart option snapshot.
  _collect_strikes_for_bucket  — resolves bucket + strike_count to a list of (strike, opt) tuples.
  _find_atm_strike_index       — locates ATM strike index in sorted chain.
  _resolve_to_option_type      — maps direction + category → CE/PE; handles conflict gate.
  _apply_smoothing             — majority-vote smoothing over recent bias history.
  update_direction_metrics     — called each signal-gen cycle to keep per-symbol bias current.
"""

import time
from typing import Optional, List, Tuple
from loguru import logger as _logger
_log = _logger.bind(module="DIRECTION")


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def predict_direction(
    state:               dict,
    symbol:              str,
    category:            str,
    option_ring_buffers: dict,
) -> tuple:
    # Returns (option_type, direction) e.g. ("CE", "BULLISH").
    # direction_prediction config lives at state["config"]["strategy"]["direction_prediction"].
    cfg = state["config"]["strategy"]["direction_prediction"]
    mode = cfg.get("mode", "basic")

    with state["locks"]["strategy"]:
        metrics = state["strategy"]["market_metrics"]["symbol_metrics"].get(symbol, {})
        history = metrics.get("bias_history", [])

    if mode == "post_settlement_bias":
        direction = _post_settlement_bias(state, symbol, cfg.get("post_settlement_bias", {}))
    elif mode == "ring_buffer_bias":
        direction = _ring_buffer_bias(state, symbol, option_ring_buffers, cfg.get("ring_buffer_bias", {}))
    else:
        direction = _basic_direction(category)

    direction = _apply_smoothing(direction, history, cfg)
    option_type = _resolve_to_option_type(direction, category, cfg)

    return option_type, direction


# ---------------------------------------------------------------------------
# Mode 1 — Basic
# ---------------------------------------------------------------------------

def _basic_direction(category: str) -> str:
    return "BULLISH" if category == "GAINER" else "BEARISH"


# ---------------------------------------------------------------------------
# Mode 2 — Post-settlement option premium bias (multi-strike summation)
# ---------------------------------------------------------------------------

def _post_settlement_bias(state: dict, symbol: str, bias_cfg: dict) -> str:
    """
    Compare the sum of CE premiums vs PE premiums across multiple strikes.

    For bucket="ATM": single ATM strike only.
    For bucket="OTM": strike_count OTM strikes going outward from ATM.
    For bucket="ITM": strike_count ITM strikes going inward from ATM.

    Compares the % change from the 09:10 snapshot for CE sum vs PE sum.
    If CE total rose more than PE total → BULLISH. PE rose more → BEARISH.
    """
    with state["locks"]["market_data"]:
        snapshot = state["market_data"].get("pre_settlement_option_premiums", {}).get(symbol)
        if not snapshot:
            _log.warning(f"post_settlement_bias: no 09:10 snapshot for {symbol} — falling back to NEUTRAL (basic direction)")
            return "NEUTRAL"

        options = state["market_data"]["options"].get(symbol, {})
        ltp = state["market_data"]["stocks"].get(symbol, {}).get("ltp", 0.0)

    if ltp <= 0:
        return "NEUTRAL"

    bucket        = bias_cfg.get("bucket", "ATM")
    strike_count  = bias_cfg.get("strike_count", 3) if bucket != "ATM" else 1
    threshold_pct = bias_cfg.get("threshold_pct", 0.5)

    ce_chain = options.get("CE", {})
    pe_chain = options.get("PE", {})

    ce_strikes = _collect_strikes_for_bucket(ce_chain, ltp, bucket, strike_count, "CE")
    pe_strikes = _collect_strikes_for_bucket(pe_chain, ltp, bucket, strike_count, "PE")

    if not ce_strikes or not pe_strikes:
        return "NEUTRAL"

    snap_ce_dict = snapshot.get("CE", {})
    snap_pe_dict = snapshot.get("PE", {})

    curr_ce_sum = sum(opt.get("ltpc", {}).get("ltp", 0.0) for _, opt in ce_strikes)
    curr_pe_sum = sum(opt.get("ltpc", {}).get("ltp", 0.0) for _, opt in pe_strikes)
    snap_ce_sum = sum(snap_ce_dict.get(strike, 0.0) for strike, _ in ce_strikes)
    snap_pe_sum = sum(snap_pe_dict.get(strike, 0.0) for strike, _ in pe_strikes)

    if snap_ce_sum <= 0 or snap_pe_sum <= 0 or curr_ce_sum <= 0 or curr_pe_sum <= 0:
        return "NEUTRAL"

    ce_change_pct = ((curr_ce_sum - snap_ce_sum) / snap_ce_sum) * 100
    pe_change_pct = ((curr_pe_sum - snap_pe_sum) / snap_pe_sum) * 100

    if ce_change_pct - pe_change_pct >= threshold_pct:
        return "BULLISH"
    if pe_change_pct - ce_change_pct >= threshold_pct:
        return "BEARISH"
    return "NEUTRAL"


# ---------------------------------------------------------------------------
# Mode 3 — Ring buffer option premium velocity bias (multi-strike summation)
# ---------------------------------------------------------------------------

def _ring_buffer_bias(
    state:               dict,
    symbol:              str,
    option_ring_buffers: dict,
    bias_cfg:            dict
) -> str:
    """
    Sum pre-computed velocity_pct across strike_count CE and PE strikes.

    For bucket="ATM": single ATM strike only.
    For bucket="OTM": strike_count OTM strikes going outward from ATM.
    For bucket="ITM": strike_count ITM strikes going inward from ATM.

    CE velocity sum > PE velocity sum → BULLISH. PE sum > CE sum → BEARISH.
    """
    threshold_pct = bias_cfg.get("threshold_pct", 0.5)
    bucket        = bias_cfg.get("bucket", "ATM")
    strike_count  = bias_cfg.get("strike_count", 3) if bucket != "ATM" else 1

    with state["locks"]["market_data"]:
        options = state["market_data"]["options"].get(symbol, {})
        ltp     = state["market_data"]["stocks"].get(symbol, {}).get("ltp", 0.0)

    if ltp <= 0:
        return "NEUTRAL"

    ce_chain = options.get("CE", {})
    pe_chain = options.get("PE", {})

    ce_strikes = _collect_strikes_for_bucket(ce_chain, ltp, bucket, strike_count, "CE")
    pe_strikes = _collect_strikes_for_bucket(pe_chain, ltp, bucket, strike_count, "PE")

    if not ce_strikes or not pe_strikes:
        return "NEUTRAL"

    ce_vels = [v for _, opt in ce_strikes
               for v in [_get_velocity(opt.get("instrument_key", ""), option_ring_buffers)]
               if v is not None]
    pe_vels = [v for _, opt in pe_strikes
               for v in [_get_velocity(opt.get("instrument_key", ""), option_ring_buffers)]
               if v is not None]

    if not ce_vels or not pe_vels:
        return "NEUTRAL"

    if sum(ce_vels) - sum(pe_vels) >= threshold_pct:
        return "BULLISH"
    if sum(pe_vels) - sum(ce_vels) >= threshold_pct:
        return "BEARISH"
    return "NEUTRAL"


def _get_velocity(instrument_key: str, option_snapshots: dict) -> Optional[float]:
    snap = option_snapshots.get(instrument_key)
    if snap is None:
        return None
    metrics = snap.get("metrics", {})
    if not metrics.get("valid"):
        return None
    return metrics.get("velocity_pct")


# ---------------------------------------------------------------------------
# Strike collection helpers
# ---------------------------------------------------------------------------

def _find_atm_strike_index(strikes: list, spot: float) -> int:
    """Return the index of the ATM (nearest-to-spot) strike in a sorted list."""
    return min(range(len(strikes)), key=lambda i: abs(strikes[i] - spot))


def _collect_strikes_for_bucket(
    option_chain: dict,
    spot: float,
    bucket: str,
    strike_count: int,
    option_type: str,
) -> List[Tuple]:
    """
    Collect (strike, option_dict) tuples for the given bucket and count.

    bucket="ATM": returns [(atm_strike, atm_option)] — only ATM.
    bucket="OTM": for CE = higher strikes (call OTM), for PE = lower strikes (put OTM).
    bucket="ITM": for CE = lower strikes (call ITM), for PE = higher strikes (put ITM).

    strike_count: number of strikes to include for OTM and ITM buckets.
    """
    if not option_chain:
        return []

    strikes = sorted(option_chain.keys())
    if not strikes:
        return []

    atm_idx = _find_atm_strike_index(strikes, spot)

    if bucket == "ATM":
        opt = option_chain.get(strikes[atm_idx])
        return [(strikes[atm_idx], opt)] if opt is not None else []

    result = []
    if bucket == "OTM":
        # CE OTM = higher strikes; PE OTM = lower strikes
        if option_type == "CE":
            for i in range(atm_idx + 1, min(atm_idx + 1 + strike_count, len(strikes))):
                opt = option_chain.get(strikes[i])
                if opt is not None:
                    result.append((strikes[i], opt))
        else:  # PE
            for i in range(atm_idx - 1, max(atm_idx - 1 - strike_count, -1), -1):
                opt = option_chain.get(strikes[i])
                if opt is not None:
                    result.append((strikes[i], opt))

    elif bucket == "ITM":
        # CE ITM = lower strikes; PE ITM = higher strikes
        if option_type == "CE":
            for i in range(atm_idx - 1, max(atm_idx - 1 - strike_count, -1), -1):
                opt = option_chain.get(strikes[i])
                if opt is not None:
                    result.append((strikes[i], opt))
        else:  # PE
            for i in range(atm_idx + 1, min(atm_idx + 1 + strike_count, len(strikes))):
                opt = option_chain.get(strikes[i])
                if opt is not None:
                    result.append((strikes[i], opt))

    return result


def _find_strike_for_bucket(
    option_chain: dict,
    spot:         float,
    bucket:       str,
    offset:       int
) -> Optional[tuple]:
    """Legacy single-strike resolver. Returns (strike, option_dict) or None."""
    if not option_chain:
        return None
    strikes = sorted(option_chain.keys())
    if not strikes:
        return None
    atm_idx = _find_atm_strike_index(strikes, spot)
    if bucket == "ATM":
        target_idx = atm_idx + offset
    elif bucket == "OTM":
        target_idx = atm_idx + 1 + offset
    elif bucket == "ITM":
        target_idx = atm_idx - 1 - offset
    else:
        target_idx = atm_idx
    if target_idx < 0 or target_idx >= len(strikes):
        target_idx = atm_idx
    strike = strikes[target_idx]
    option = option_chain.get(strike)
    return (strike, option) if option is not None else None


# ---------------------------------------------------------------------------
# Direction → option_type mapping + conflict gate
# ---------------------------------------------------------------------------

def _resolve_to_option_type(direction: str, category: str, cfg: dict) -> str:
    if direction == "BULLISH":
        return "CE"
    if direction == "BEARISH":
        return "PE"
    return "CE" if category == "GAINER" else "PE"


# ---------------------------------------------------------------------------
# Optional smoothing over recent bias history
# ---------------------------------------------------------------------------

def _apply_smoothing(current: str, history: list, cfg: dict) -> str:
    if not cfg.get("smoothing_enabled", False):
        return current
    periods = cfg.get("smoothing_periods", 3)
    recent  = [h["bias"] for h in history[-periods:]] if len(history) >= periods else []
    if not recent:
        return current
    bull = recent.count("BULLISH")
    bear = recent.count("BEARISH")
    if bull > bear:
        return "BULLISH"
    if bear > bull:
        return "BEARISH"
    return "NEUTRAL"


# ---------------------------------------------------------------------------
# Continuous direction metric updates (called from signal_generator loop)
# ---------------------------------------------------------------------------

def update_direction_metrics(state: dict, option_ring_buffers: dict) -> None:
    cfg = state["config"]["strategy"]["direction_prediction"]
    with state["locks"]["market_data"]:
        stocks = dict(state["market_data"]["stocks"])
    with state["locks"]["strategy"]:
        symbol_metrics = state["strategy"]["market_metrics"]["symbol_metrics"]
        current_time   = time.time()
        for symbol, stock_data in stocks.items():
            ltp = stock_data.get("ltp", 0.0)
            if ltp <= 0:
                continue
            try:
                history   = symbol_metrics.get(symbol, {}).get("bias_history", [])
                option_type, direction = predict_direction(
                    state, symbol, "GAINER", option_ring_buffers
                )
                if symbol not in symbol_metrics:
                    symbol_metrics[symbol] = {"bias_history": [], "last_updated": 0.0}
                symbol_metrics[symbol]["bias"]         = direction
                symbol_metrics[symbol]["last_updated"] = current_time
                symbol_metrics[symbol]["bias_history"].append({
                    "timestamp": current_time,
                    "bias":      direction
                })
                max_history = cfg.get("smoothing_periods", 3) * 2
                if len(symbol_metrics[symbol]["bias_history"]) > max_history:
                    symbol_metrics[symbol]["bias_history"] =                         symbol_metrics[symbol]["bias_history"][-max_history:]
            except Exception:
                continue
