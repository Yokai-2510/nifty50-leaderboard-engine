"""
triad — Flow–Structure Alignment metrics (S5 "TRIAD", v2 continuation).

Price decides direction; option FLOW confirms; option STRUCTURE vetoes.
Signals are signs and cross-sectional ranks — no fixed thresholds on market
quantities. v2 moves every measurement to the timescale of sustained moves:

  * Flow/VWAP signs must be ESTABLISHED — held since their last flip for a
    persistence window — before they count. An instantaneous DV wobble is
    not a signal and not an exit. (v1 keyed on 1-second signs: median hold
    was 2s and friction ate the edge — 2026-07-16.)
  * STRUCTURE is anchored to the session, not the previous scan: a floor is
    put OI built SINCE OPEN with put premium falling SINCE OPEN — commitment
    that accumulated over hours, which is the actual evidence of continuation.
  * Regimes are consumed as EVENTS: CONFIRM fires only when unanimity forms;
    a TRAP episode fires once and re-arms only after the episode fully ends.

Layers per stock (bullish form; bearish is the exact mirror):
  S1 session control   spot > VWAP, side ESTABLISHED
  S2 rel. strength     rank velocity > 0 (boundary-saturated: #1 holding = +)
  S3 flow now          DV > 0, sign ESTABLISHED
  S4 flow building     DA > 0
  S5 floor forming     PE OI up since open while PE premium down since open
  S6 no ceiling        NOT (CE OI up since open while CE premium down since open)

compute_snapshot() is shared by the signal processor and /screener/triad, so
the screen always shows exactly what the strategy sees.
"""

import time
from typing import Any, Dict, Optional


def _sign(v: Optional[float]) -> int:
    if v is None:
        return 0
    return 1 if v > 0 else (-1 if v < 0 else 0)


def _chain_sums(state: dict, symbol: str) -> Dict[str, float]:
    # Aggregate live OI and premium over every subscribed strike, per side.
    chains = state["market_data"]["options"].get(symbol, {})
    out = {"ce_oi": 0.0, "ce_prem": 0.0, "pe_oi": 0.0, "pe_prem": 0.0, "legs": 0}
    for side_key, oi_key, prem_key in (("CE", "ce_oi", "ce_prem"), ("PE", "pe_oi", "pe_prem")):
        for leg in chains.get(side_key, {}).values():
            oi  = float(leg.get("oi", 0) or 0)
            ltp = float(leg.get("ltpc", {}).get("ltp", 0) or 0)
            if ltp <= 0:
                continue
            out[oi_key]   += oi
            out[prem_key] += ltp
            out["legs"]   += 1
    return out


def _established(store: Dict[str, Any], key: str, sign: int, now: float,
                 persist: float) -> int:
    """Track a sign's age since its last flip; return the sign once it has
    been held for `persist` seconds, else 0 (not yet trustworthy)."""
    rec = store.get(key)
    if rec is None or rec["sign"] != sign:
        store[key] = {"sign": sign, "since": now}
        return 0
    if sign != 0 and (now - rec["since"]) >= persist:
        return sign
    return 0


def compute_snapshot(state: dict, tracker: dict, trap_top_n: int,
                     persist_seconds: float = 120.0,
                     now: Optional[float] = None) -> Dict[str, Dict[str, Any]]:
    """Per-symbol TRIAD state. Mutates tracker (sign ages, session baselines,
    prev rank, episode state)."""
    now = time.time() if now is None else now

    with state["locks"]["market_data"]:
        stocks = {s: dict(d) for s, d in state["market_data"]["stocks"].items()}
        flow   = {s: dict(r) for s, r in
                  state["market_data"].get("option_flow", {}).get("rows", {}).items()}

    # Cross-sectional rank by change% (1 = top gainer).
    ranked = sorted(
        (s for s in stocks if stocks[s].get("change_pct") is not None),
        key=lambda s: float(stocks[s].get("change_pct", 0) or 0), reverse=True)
    rank_of = {s: i + 1 for i, s in enumerate(ranked)}
    n_ranked = len(ranked)

    # TRAP arming pool: top-N of the |ND| cross-section (capacity-derived).
    nd_sorted = sorted(flow.items(), key=lambda kv: abs(float(kv[1].get("nd", 0) or 0)), reverse=True)
    trap_pool = {s for s, _ in nd_sorted[:max(trap_top_n, 0)]}

    prev_rank  = tracker.setdefault("prev_rank", {})
    signs      = tracker.setdefault("signs", {})        # per-sym sign-age store
    base_chain = tracker.setdefault("base_chain", {})   # session-anchored sums
    prev_dv_e  = tracker.setdefault("prev_dv_est", {})  # last ESTABLISHED dv sign

    out: Dict[str, Dict[str, Any]] = {}
    for sym, sd in stocks.items():
        spot = float(sd.get("ltp", 0) or 0)
        vwap = float(sd.get("vwap", 0) or 0)
        if spot <= 0:
            continue
        fr   = flow.get(sym, {})
        nd   = float(fr.get("nd", 0) or 0)
        dv   = fr.get("dv")
        da   = fr.get("da")
        da_s = _sign(float(da)) if da is not None else 0

        rank  = rank_of.get(sym, 0)
        p_rnk = prev_rank.get(sym)
        rank_vel = (p_rnk - rank) if (p_rnk is not None and rank) else 0  # + = climbing

        # Session-anchored chain baseline: first sane reading of the day.
        with state["locks"]["market_data"]:
            sums = _chain_sums(state, sym)
        base = base_chain.get(sym)
        if base is None and sums["legs"] > 0:
            base_chain[sym] = dict(sums)
            base = base_chain[sym]
        ce_doi = sums["ce_oi"]   - base["ce_oi"]   if base else 0.0
        ce_dpr = sums["ce_prem"] - base["ce_prem"] if base else 0.0
        pe_doi = sums["pe_oi"]   - base["pe_oi"]   if base else 0.0
        pe_dpr = sums["pe_prem"] - base["pe_prem"] if base else 0.0

        floor_forming   = pe_doi > 0 and pe_dpr < 0   # puts written since open
        ceiling_forming = ce_doi > 0 and ce_dpr < 0   # calls written since open
        uncertainty     = ce_dpr > 0 and pe_dpr > 0   # both sides repriced up

        # Established signs — a flip only counts once it has HELD.
        ss = signs.setdefault(sym, {})
        vwap_raw = _sign(spot - vwap) if vwap > 0 else 0
        dv_raw   = _sign(float(dv)) if dv is not None else 0
        s1_est   = _established(ss, "vwap", vwap_raw, now, persist_seconds)
        dv_est   = _established(ss, "dv", dv_raw, now, persist_seconds)

        # Rank velocity saturates at the boundary: #1 holding counts bullish.
        s2_bull = rank_vel > 0 or (rank_vel == 0 and rank == 1)
        s2_bear = rank_vel < 0 or (rank_vel == 0 and rank == n_ranked and n_ranked > 1)

        bull = [s1_est > 0, s2_bull, dv_est > 0, da_s > 0, floor_forming, not ceiling_forming]
        bear = [s1_est < 0, s2_bear, dv_est < 0, da_s < 0, ceiling_forming, not floor_forming]

        regime = "NOISE"
        if not uncertainty:
            if all(bull):
                regime = "CONFIRM_BULL"
            elif all(bear):
                regime = "CONFIRM_BEAR"
            elif sym in trap_pool:
                # Crowd committed one way, price ESTABLISHED the other way,
                # rank breaking. Fires when the crowd's flow flips — and with
                # established signs, a "crack" means it has held, i.e. genuine
                # capitulation rather than a one-second wobble.
                p_dv = prev_dv_e.get(sym, 0)
                if nd > 0 and s1_est < 0 and rank_vel <= 0:
                    regime = "TRAP_PE_FIRE" if (p_dv >= 0 and dv_est < 0) else "TRAP_PE_ARMED"
                elif nd < 0 and s1_est > 0 and rank_vel >= 0:
                    regime = "TRAP_CE_FIRE" if (p_dv <= 0 and dv_est > 0) else "TRAP_CE_ARMED"

        out[sym] = {
            "symbol": sym, "spot": spot, "vwap": vwap,
            "change_pct": sd.get("change_pct"), "rank": rank, "rank_vel": rank_vel,
            "nd": nd, "dv": dv, "da": da,
            "dv_est": dv_est, "vwap_est": s1_est,
            "floor": floor_forming, "ceiling": ceiling_forming,
            "uncertainty": uncertainty,
            "bull_signs": sum(1 for b in bull if b),
            "bear_signs": sum(1 for b in bear if b),
            "regime": regime,
        }

        prev_rank[sym] = rank
        prev_dv_e[sym] = dv_est
    return out
