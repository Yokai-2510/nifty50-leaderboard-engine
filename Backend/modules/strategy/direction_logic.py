"""
direction_logic — unified, per-strategy direction resolution (CE vs PE).

Every strategy resolves direction through resolve_direction with ITS OWN
direction config block (strategy_registry.direction_cfg_for). All modes are
available to all strategies.

Modes:
  basic                — GAINER → CE, LOSER → PE. Pure category mapping.
  post_settlement_bias — CE vs PE premium sums vs the 09:09/09:10 snapshot
                         (delegates to direction_prediction, unchanged math).
  strike_imbalance     — Aggregate best-bid vs best-ask depth imbalance across
                         every subscribed strike: call demand minus put demand.
  opening_flow         — Sign of Net Delta (ceΔ−peΔ) from aggressor-classified
                         option flow (option_flow module).
  gap_direction        — Open gap: LTP vs prev_close beyond a threshold %.
  flow_confirm         — Category direction, but only when Net Delta agrees;
                         disagreement → NEUTRAL.
  nd_direction         — Trade the Net Delta sign regardless of category.
  velocity_confirm     — Category direction, but only when Delta Velocity (DV)
                         agrees (fresh flow in that direction).
  fr_side              — Flow Ratio side: FR > 1+gap → CE, FR < 1−gap → PE.
  momentum_confirmed   — fr_side, additionally requiring DV and DA to agree.
  composite            — Majority vote of FR side, ND sign, and DV sign.

NEUTRAL handling matches the legacy engine: fall back to the category mapping
(GAINER→CE / LOSER→PE) unless the strategy's direction config sets
reject_on_neutral, in which case the caller rejects the entry.

Functions:
  resolve_direction — (option_type, direction, details); option_type "" means
                      NEUTRAL + reject_on_neutral (caller must reject).
"""

from typing import Any, Dict, Tuple

from loguru import logger as _logger

_log = _logger.bind(module="DIRECTION")


def resolve_direction(
    state:    dict,
    symbol:   str,
    category: str,
    dir_cfg:  Dict[str, Any],
    quiet:    bool = False,
) -> Tuple[str, str, Dict[str, Any]]:
    mode = str(dir_cfg.get("mode", "basic"))
    details: Dict[str, Any] = {"mode": mode}

    try:
        if mode == "post_settlement_bias":
            from strategy.direction_prediction import _post_settlement_bias
            direction, calc = _post_settlement_bias(
                state, symbol, dir_cfg.get("post_settlement_bias", {}), quiet=quiet)
            details.update(calc)
        elif mode == "strike_imbalance":
            direction, calc = _strike_imbalance(state, symbol, dir_cfg.get("strike_imbalance", {}))
            details.update(calc)
        elif mode in ("opening_flow", "nd_direction"):
            direction, calc = _nd_direction(state, symbol, dir_cfg.get(mode, {}))
            details.update(calc)
        elif mode == "gap_direction":
            direction, calc = _gap_direction(state, symbol, dir_cfg.get("gap_direction", {}))
            details.update(calc)
        elif mode == "flow_confirm":
            direction, calc = _flow_confirm(state, symbol, category, dir_cfg.get("flow_confirm", {}))
            details.update(calc)
        elif mode == "velocity_confirm":
            direction, calc = _velocity_confirm(state, symbol, category, dir_cfg.get("velocity_confirm", {}))
            details.update(calc)
        elif mode == "fr_side":
            direction, calc = _fr_side(state, symbol, dir_cfg.get("fr_side", {}))
            details.update(calc)
        elif mode == "momentum_confirmed":
            direction, calc = _momentum_confirmed(state, symbol, dir_cfg.get("momentum_confirmed", {}))
            details.update(calc)
        elif mode == "composite":
            direction, calc = _composite(state, symbol, dir_cfg.get("composite", {}))
            details.update(calc)
        else:  # "basic" and anything unknown
            direction = "BULLISH" if category == "GAINER" else "BEARISH"
    except Exception as e:
        # A direction-mode bug must never take the pipeline down — degrade to
        # the category mapping and record why.
        _log.warning(f"direction mode '{mode}' failed for {symbol}: {e} — using basic")
        direction = "BULLISH" if category == "GAINER" else "BEARISH"
        details["error"] = str(e)

    details["direction_raw"] = direction

    # Direction ALWAYS resolves to a side — it never discards a signal. When a
    # method reads NEUTRAL we fall back to the category default (GAINER→CE /
    # LOSER→PE). Whether to actually enter is decided separately by the
    # strategy's Entry Filters, not here.
    if direction == "BULLISH":
        option_type = "CE"
    elif direction == "BEARISH":
        option_type = "PE"
    else:  # NEUTRAL → category fallback
        option_type = "CE" if category == "GAINER" else "PE"
        if not quiet and mode not in ("basic", "gap_direction"):
            _log.debug(f"direction NEUTRAL ({mode}) — category fallback: {category} -> {option_type}")

    details["option_type"] = option_type
    return option_type, direction, details


# ---------------------------------------------------------------------------
# Flow-metric helpers (option_flow rows under market_data lock)
# ---------------------------------------------------------------------------

def _flow_row(state: dict, symbol: str) -> Dict[str, Any]:
    with state["locks"]["market_data"]:
        return dict(state["market_data"].get("option_flow", {}).get("rows", {}).get(symbol, {}))


# ---------------------------------------------------------------------------
# Modes
# ---------------------------------------------------------------------------

def _strike_imbalance(state: dict, symbol: str, cfg: Dict[str, Any]) -> tuple:
    # Net best-bid/best-ask depth pressure per side, aggregated over every
    # subscribed strike. Call demand − put demand beyond ±threshold decides.
    threshold = float(cfg.get("threshold", 0.15))

    with state["locks"]["market_data"]:
        chains = state["market_data"]["options"].get(symbol, {})
        ce = [(o.get("best_bid", {}).get("quantity", 0), o.get("best_ask", {}).get("quantity", 0))
              for o in chains.get("CE", {}).values()]
        pe = [(o.get("best_bid", {}).get("quantity", 0), o.get("best_ask", {}).get("quantity", 0))
              for o in chains.get("PE", {}).values()]

    def _pressure(rows) -> float:
        bid = sum(b for b, _ in rows)
        ask = sum(a for _, a in rows)
        total = bid + ask
        return (bid - ask) / total if total > 0 else 0.0

    ce_p, pe_p = _pressure(ce), _pressure(pe)
    score = ce_p - pe_p
    calc = {"ce_pressure": round(ce_p, 4), "pe_pressure": round(pe_p, 4),
            "score": round(score, 4), "threshold": threshold,
            "ce_strikes": len(ce), "pe_strikes": len(pe)}
    if not ce or not pe:
        calc["reason"] = "empty_chains"
        return "NEUTRAL", calc
    if score >= threshold:
        return "BULLISH", calc
    if -score >= threshold:
        return "BEARISH", calc
    return "NEUTRAL", calc


def _nd_direction(state: dict, symbol: str, cfg: Dict[str, Any]) -> tuple:
    row = _flow_row(state, symbol)
    nd = float(row.get("nd", 0) or 0)
    min_abs = float(cfg.get("min_abs_nd", 0) or 0)
    calc = {"nd": nd, "min_abs_nd": min_abs}
    if not row:
        calc["reason"] = "no_flow_data"
        return "NEUTRAL", calc
    if abs(nd) < min_abs or nd == 0:
        return "NEUTRAL", calc
    return ("BULLISH" if nd > 0 else "BEARISH"), calc


def _gap_direction(state: dict, symbol: str, cfg: Dict[str, Any]) -> tuple:
    threshold_pct = float(cfg.get("threshold_pct", 0.0) or 0.0)
    with state["locks"]["market_data"]:
        stock = state["market_data"]["stocks"].get(symbol, {})
        ltp = stock.get("ltp", 0.0)
        prev_close = stock.get("prev_close", 0.0)
    calc = {"ltp": ltp, "prev_close": prev_close, "threshold_pct": threshold_pct}
    if ltp <= 0 or prev_close <= 0:
        calc["reason"] = "no_prices"
        return "NEUTRAL", calc
    gap_pct = (ltp - prev_close) / prev_close * 100
    calc["gap_pct"] = round(gap_pct, 4)
    if gap_pct >= threshold_pct and gap_pct > 0:
        return "BULLISH", calc
    if -gap_pct >= threshold_pct and gap_pct < 0:
        return "BEARISH", calc
    return "NEUTRAL", calc


def _flow_confirm(state: dict, symbol: str, category: str, cfg: Dict[str, Any]) -> tuple:
    # Category direction gated on Net Delta agreement.
    base = "BULLISH" if category == "GAINER" else "BEARISH"
    row = _flow_row(state, symbol)
    nd = float(row.get("nd", 0) or 0)
    min_abs = float(cfg.get("min_abs_nd", 0) or 0)
    calc = {"base": base, "nd": nd, "min_abs_nd": min_abs}
    if not row:
        calc["reason"] = "no_flow_data"
        return "NEUTRAL", calc
    agrees = (nd > 0) if base == "BULLISH" else (nd < 0)
    if agrees and abs(nd) >= min_abs:
        return base, calc
    calc["reason"] = "nd_disagrees"
    return "NEUTRAL", calc


def _velocity_confirm(state: dict, symbol: str, category: str, cfg: Dict[str, Any]) -> tuple:
    # Category direction gated on Delta Velocity agreement (fresh flow).
    base = "BULLISH" if category == "GAINER" else "BEARISH"
    row = _flow_row(state, symbol)
    dv = float(row.get("dv", 0) or 0)
    min_abs = float(cfg.get("min_abs_dv", 0.0) or 0.0)
    calc = {"base": base, "dv": dv, "min_abs_dv": min_abs}
    if not row:
        calc["reason"] = "no_flow_data"
        return "NEUTRAL", calc
    agrees = (dv > 0) if base == "BULLISH" else (dv < 0)
    if agrees and abs(dv) >= min_abs:
        return base, calc
    calc["reason"] = "dv_disagrees"
    return "NEUTRAL", calc


def _fr_side(state: dict, symbol: str, cfg: Dict[str, Any]) -> tuple:
    # Whichever side has more aggressive flow: FR > 1 means bullish flow leads.
    gap = float(cfg.get("min_fr_gap", 0.0) or 0.0)
    row = _flow_row(state, symbol)
    fr = float(row.get("fr", 1.0) or 1.0)
    calc = {"fr": fr, "min_fr_gap": gap}
    if not row:
        calc["reason"] = "no_flow_data"
        return "NEUTRAL", calc
    if fr >= 1.0 + gap:
        return "BULLISH", calc
    if fr <= 1.0 - gap if gap > 0 else fr < 1.0:
        return "BEARISH", calc
    return "NEUTRAL", calc


def _momentum_confirmed(state: dict, symbol: str, cfg: Dict[str, Any]) -> tuple:
    # FR side, additionally requiring DV and DA to point the same way.
    direction, calc = _fr_side(state, symbol, cfg)
    if direction == "NEUTRAL":
        return direction, calc
    row = _flow_row(state, symbol)
    dv = float(row.get("dv", 0) or 0)
    da = float(row.get("da", 0) or 0)
    calc.update({"dv": dv, "da": da})
    want_positive = direction == "BULLISH"
    if (dv > 0) == want_positive and (da > 0) == want_positive and dv != 0 and da != 0:
        return direction, calc
    calc["reason"] = "momentum_disagrees"
    return "NEUTRAL", calc


def _composite(state: dict, symbol: str, cfg: Dict[str, Any]) -> tuple:
    # Majority vote: FR side, ND sign, DV sign.
    min_votes = int(cfg.get("min_votes", 2))
    row = _flow_row(state, symbol)
    if not row:
        return "NEUTRAL", {"reason": "no_flow_data", "min_votes": min_votes}
    fr = float(row.get("fr", 1.0) or 1.0)
    nd = float(row.get("nd", 0) or 0)
    dv = float(row.get("dv", 0) or 0)
    bull = sum([fr > 1.0, nd > 0, dv > 0])
    bear = sum([fr < 1.0, nd < 0, dv < 0])
    calc = {"fr": fr, "nd": nd, "dv": dv, "bull_votes": bull,
            "bear_votes": bear, "min_votes": min_votes}
    if bull >= min_votes and bull > bear:
        return "BULLISH", calc
    if bear >= min_votes and bear > bull:
        return "BEARISH", calc
    return "NEUTRAL", calc
