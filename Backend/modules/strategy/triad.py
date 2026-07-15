"""
triad — Flow–Structure Alignment metrics (S5 "TRIAD").

Price decides direction; option FLOW confirms; option STRUCTURE vetoes.
Every signal is a SIGN (comparison of two market-generated numbers) or a
CROSS-SECTIONAL rank against the other stocks — no tunable constants.

Layers per stock (bullish form; bearish is the exact mirror):
  S1 session control   spot > VWAP                     (stock feed, session VWAP)
  S2 rel. strength     rank velocity > 0               (leaderboard, vs prev scan)
  S3 flow now          DV > 0                          (aggressor option flow)
  S4 flow building     DA > 0
  S5 floor forming     PE ΣOI rising while PE Σpremium falling  (puts WRITTEN)
  S6 no ceiling        NOT (CE ΣOI rising while CE Σpremium falling)

Regimes:
  CONFIRM_BULL / CONFIRM_BEAR — all six agree → trade with the move.
  TRAP_PE / TRAP_CE           — cumulative ND strongly one side (top of the
      |ND| cross-section) while price sits the OTHER side of VWAP with rank
      deteriorating: that crowd is losing and must exit. Armed → fires the
      tick DV crosses to the price side (the capitulation).
  NOISE                       — anything else, including the uncertainty veto
      (CE and PE premiums rising together = repricing, not direction).

compute_snapshot() is pure w.r.t. market data and shared by the signal
processor and the /screener/triad endpoint, so the screen always shows
exactly what the strategy sees.
"""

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


def compute_snapshot(state: dict, tracker: dict, trap_top_n: int) -> Dict[str, Dict[str, Any]]:
    """Per-symbol TRIAD state. Mutates tracker (prev rank / dv sign / chain sums).

    tracker keys used:
      prev_rank    {sym: int}     rank on the previous scan
      prev_dv_sign {sym: int}     DV sign on the previous scan (for TRAP trigger)
      prev_chain   {sym: sums}    chain sums on the previous scan (for walls)
    """
    with state["locks"]["market_data"]:
        stocks = {s: dict(d) for s, d in state["market_data"]["stocks"].items()}
        flow   = {s: dict(r) for s, r in
                  state["market_data"].get("option_flow", {}).get("rows", {}).items()}

    # Cross-sectional rank by change% (1 = top gainer).
    ranked = sorted(
        (s for s in stocks if stocks[s].get("change_pct") is not None),
        key=lambda s: float(stocks[s].get("change_pct", 0) or 0), reverse=True)
    rank_of = {s: i + 1 for i, s in enumerate(ranked)}

    # TRAP arming threshold: top-N of the |ND| cross-section (capacity-derived).
    nd_sorted = sorted(flow.items(), key=lambda kv: abs(float(kv[1].get("nd", 0) or 0)), reverse=True)
    trap_pool = {s for s, _ in nd_sorted[:max(trap_top_n, 0)]}

    prev_rank  = tracker.setdefault("prev_rank", {})
    prev_dv    = tracker.setdefault("prev_dv_sign", {})
    prev_chain = tracker.setdefault("prev_chain", {})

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
        dv_s = _sign(float(dv)) if dv is not None else 0
        da_s = _sign(float(da)) if da is not None else 0

        rank  = rank_of.get(sym, 0)
        p_rnk = prev_rank.get(sym)
        rank_vel = (p_rnk - rank) if (p_rnk is not None and rank) else 0  # + = climbing

        with state["locks"]["market_data"]:
            sums = _chain_sums(state, sym)
        p = prev_chain.get(sym)
        ce_doi = sums["ce_oi"]   - p["ce_oi"]   if p else 0.0
        ce_dpr = sums["ce_prem"] - p["ce_prem"] if p else 0.0
        pe_doi = sums["pe_oi"]   - p["pe_oi"]   if p else 0.0
        pe_dpr = sums["pe_prem"] - p["pe_prem"] if p else 0.0

        floor_forming   = pe_doi > 0 and pe_dpr < 0   # puts being written below
        ceiling_forming = ce_doi > 0 and ce_dpr < 0   # calls being written above
        uncertainty     = ce_dpr > 0 and pe_dpr > 0   # both premiums repricing up

        s1 = _sign(spot - vwap) if vwap > 0 else 0
        # Rank velocity saturates at the boundary: the #1 stock cannot climb
        # further, so HOLDING rank 1 counts as bullish (mirror for last place).
        n_ranked = len(ranked)
        s2_bull = rank_vel > 0 or (rank_vel == 0 and rank == 1)
        s2_bear = rank_vel < 0 or (rank_vel == 0 and rank == n_ranked and n_ranked > 1)

        bull = [s1 > 0, s2_bull, dv_s > 0, da_s > 0, floor_forming, not ceiling_forming]
        bear = [s1 < 0, s2_bear, dv_s < 0, da_s < 0, ceiling_forming, not floor_forming]

        regime = "NOISE"
        if not uncertainty:
            if all(bull):
                regime = "CONFIRM_BULL"
            elif all(bear):
                regime = "CONFIRM_BEAR"
            elif sym in trap_pool:
                # Crowd committed one way, price going the other, rank breaking.
                if nd > 0 and s1 < 0 and rank_vel <= 0:
                    # Trapped call buyers. Fires when DV cracks to negative.
                    regime = "TRAP_PE_FIRE" if (prev_dv.get(sym, 0) >= 0 and dv_s < 0) else "TRAP_PE_ARMED"
                elif nd < 0 and s1 > 0 and rank_vel >= 0:
                    regime = "TRAP_CE_FIRE" if (prev_dv.get(sym, 0) <= 0 and dv_s > 0) else "TRAP_CE_ARMED"

        out[sym] = {
            "symbol": sym, "spot": spot, "vwap": vwap,
            "change_pct": sd.get("change_pct"), "rank": rank, "rank_vel": rank_vel,
            "nd": nd, "dv": dv, "da": da,
            "floor": floor_forming, "ceiling": ceiling_forming,
            "uncertainty": uncertainty,
            "bull_signs": sum(1 for b in bull if b),
            "bear_signs": sum(1 for b in bear if b),
            "regime": regime,
        }

        prev_rank[sym]  = rank
        prev_dv[sym]    = dv_s
        prev_chain[sym] = sums

    return out
