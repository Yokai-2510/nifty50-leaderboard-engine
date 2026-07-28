"""
triad — Flow–Structure Alignment (S5, v3 "Qualified Ignition").

Price decides direction; flow confirms; structure vetoes — evaluated on the
CURRENT tick (v1 speed). v2's persistence windows are gone: observation-lag
is not assurance. Continuation is instead demanded from MECHANISMS that
force follow-through, all readable now, all event- or session-anchored:

  M1  Thin opposition — impact efficiency: |price progress since open| per
      unit of cumulative net aggressive flow, z-scored across the universe.
      High = a vacuum ahead (continuation). Its inverse is the ABSORPTION
      veto: top-tier flow with bottom-tier progress = someone big is selling
      into the move.
  M2  Forced counterparty — walls are state-aware: heavy call writing ABOVE
      spot is a ceiling (veto); the same wall just BREACHED turns its
      writers into forced buyers (the strongest entry event there is).
  M3  Fresh commitment — OI building on the winning side since open
      (initiation) vs collapsing (a covering move that dies).
  M4  Frontier — continuation lives at new session extremes. A stock making
      a new high THIS scan is in price discovery; mid-range turns are
      bounces, not momentum.

Signals per stock (bullish form; bearish mirrors):
  CORE  (unanimous):  spot>VWAP · rank velocity (boundary-saturated) ·
                      DV>0 · DA>0 · floor since open · no ACTIVE ceiling
  QUALIFIERS:         eff_z > 0 · no absorption · and
                      (wall breach) OR (frontier + commitment + RS z rising)

Regimes: CONFIRM_BULL/BEAR (core+qualifiers) · TRAP_*_ARMED/FIRE (crowd
capitulation, absorption-vetoed) · NOISE. Entries are consumed as EVENTS by
the processor (formation / episode logic lives there).

No time constants. Anchors: session open, strike levels, session extremes,
sign flips. Magnitudes: cross-sectional z / decile ranks.
"""

import time
from typing import Any, Dict, List, Optional, Tuple


def _sign(v: Optional[float]) -> int:
    if v is None:
        return 0
    return 1 if v > 0 else (-1 if v < 0 else 0)


def _chain_stats(state: dict, symbol: str) -> Dict[str, Any]:
    """Aggregate OI/premium per side + the max-OI strike per side (the wall)."""
    chains = state["market_data"]["options"].get(symbol, {})
    out = {"ce_oi": 0.0, "ce_prem": 0.0, "pe_oi": 0.0, "pe_prem": 0.0,
           "ce_wall": 0.0, "pe_wall": 0.0, "legs": 0}
    best = {"CE": (0.0, 0.0), "PE": (0.0, 0.0)}   # (max_oi, strike)
    for side in ("CE", "PE"):
        for strike, leg in chains.get(side, {}).items():
            oi  = float(leg.get("oi", 0) or 0)
            ltp = float(leg.get("ltpc", {}).get("ltp", 0) or 0)
            if ltp <= 0:
                continue
            k = "ce" if side == "CE" else "pe"
            out[k + "_oi"]   += oi
            out[k + "_prem"] += ltp
            out["legs"]      += 1
            try:
                ks = float(strike)
            except (TypeError, ValueError):
                continue
            if oi > best[side][0]:
                best[side] = (oi, ks)
    out["ce_wall"] = best["CE"][1]   # heaviest call writing → ceiling level
    out["pe_wall"] = best["PE"][1]   # heaviest put writing  → floor level
    return out


def _zs(values: Dict[str, float]) -> Dict[str, float]:
    vs = list(values.values())
    n = len(vs)
    if n < 3:
        return {k: 0.0 for k in values}
    mean = sum(vs) / n
    var = sum((v - mean) ** 2 for v in vs) / n
    sd = var ** 0.5
    if sd <= 0:
        return {k: 0.0 for k in values}
    return {k: (v - mean) / sd for k, v in values.items()}


def compute_snapshot(state: dict, tracker: dict, trap_top_n: int,
                     now: Optional[float] = None) -> Dict[str, Dict[str, Any]]:
    """Per-symbol TRIAD v3 state. Mutates tracker (session baselines,
    extremes, prev spot/z/dv-sign)."""
    now = time.time() if now is None else now

    with state["locks"]["market_data"]:
        stocks = {s: dict(d) for s, d in state["market_data"]["stocks"].items()}
        flow   = {s: dict(r) for s, r in
                  state["market_data"].get("option_flow", {}).get("rows", {}).items()}

    ranked = sorted(
        (s for s in stocks if stocks[s].get("change_pct") is not None),
        key=lambda s: float(stocks[s].get("change_pct", 0) or 0), reverse=True)
    rank_of = {s: i + 1 for i, s in enumerate(ranked)}
    n_ranked = len(ranked)

    nd_sorted = sorted(flow.items(), key=lambda kv: abs(float(kv[1].get("nd", 0) or 0)), reverse=True)
    trap_pool = {s for s, _ in nd_sorted[:max(trap_top_n, 0)]}

    prev_rank  = tracker.setdefault("prev_rank", {})
    base_chain = tracker.setdefault("base_chain", {})
    sess_hi    = tracker.setdefault("sess_hi", {})
    sess_lo    = tracker.setdefault("sess_lo", {})
    prev_spot  = tracker.setdefault("prev_spot", {})
    prev_z     = tracker.setdefault("prev_z", {})
    prev_dv    = tracker.setdefault("prev_dv_sign", {})

    # ---- pass 1: raw per-symbol reads + cross-sectional inputs -----------
    raw: Dict[str, Dict[str, Any]] = {}
    eff_in: Dict[str, float] = {}
    ret_in: Dict[str, float] = {}
    absdv: Dict[str, float] = {}
    for sym, sd in stocks.items():
        spot = float(sd.get("ltp", 0) or 0)
        if spot <= 0:
            continue
        open_px = float(sd.get("open", 0) or 0) or spot
        fr = flow.get(sym, {})
        nd = float(fr.get("nd", 0) or 0)
        dv = fr.get("dv")
        da = fr.get("da")
        ret = spot / open_px - 1.0 if open_px > 0 else 0.0
        # M1: progress per unit of net aggressive flow (session-anchored).
        eff = abs(ret) / max(abs(nd), 1.0)
        raw[sym] = {"spot": spot, "open": open_px, "nd": nd, "dv": dv, "da": da,
                    "ret": ret, "sd": sd, "fr": fr}
        eff_in[sym] = eff
        ret_in[sym] = float(sd.get("change_pct", 0) or 0)
        absdv[sym] = abs(float(dv)) if dv is not None else 0.0

    eff_z = _zs(eff_in)
    cs_z  = _zs(ret_in)   # cross-sectional strength z (for the z-slope)

    # decile boundaries for the absorption test (self-scaling with universe)
    n_u = len(raw)
    top_k = max(n_u // 10, 1)
    dv_rank_desc: List[Tuple[str, float]] = sorted(absdv.items(), key=lambda kv: -kv[1])
    top_dv = {s for s, v in dv_rank_desc[:top_k] if v > 0}
    eff_rank_asc: List[Tuple[str, float]] = sorted(eff_z.items(), key=lambda kv: kv[1])
    low_eff = {s for s, _ in eff_rank_asc[:top_k]}
    # LIGHT direction tightening: flow behind a signal must carry real SIZE,
    # not merely the right sign. v3 read DV as a bare sign, so a whisper
    # (RELIANCE dv=497) fired identically to a scream (ITC dv=55750) - that
    # produced the counter-trend TRAP entries of 2026-07-27. The bar is the
    # field MEDIAN |DV|: cross-sectional, no constant, and it removes only the
    # bottom half of flow rather than filtering hard.
    _dvs = sorted(v for v in absdv.values() if v > 0)
    dv_med = _dvs[len(_dvs) // 2] if _dvs else 0.0

    # ---- pass 2: signs, walls, qualifiers, regime ------------------------
    out: Dict[str, Dict[str, Any]] = {}
    for sym, r in raw.items():
        sd, fr = r["sd"], r["fr"]
        spot, nd = r["spot"], r["nd"]
        vwap = float(sd.get("vwap", 0) or 0)
        dv_s = _sign(float(r["dv"])) if r["dv"] is not None else 0
        da_s = _sign(float(r["da"])) if r["da"] is not None else 0

        rank  = rank_of.get(sym, 0)
        p_rnk = prev_rank.get(sym)
        rank_vel = (p_rnk - rank) if (p_rnk is not None and rank) else 0

        with state["locks"]["market_data"]:
            sums = _chain_stats(state, sym)
        base = base_chain.get(sym)
        if base is None and sums["legs"] > 0:
            base_chain[sym] = dict(sums)
            base = base_chain[sym]
        ce_doi = sums["ce_oi"]   - base["ce_oi"]   if base else 0.0
        ce_dpr = sums["ce_prem"] - base["ce_prem"] if base else 0.0
        pe_doi = sums["pe_oi"]   - base["pe_oi"]   if base else 0.0
        pe_dpr = sums["pe_prem"] - base["pe_prem"] if base else 0.0

        floor_w   = pe_doi > 0 and pe_dpr < 0     # puts written since open
        ceiling_w = ce_doi > 0 and ce_dpr < 0     # calls written since open
        uncertainty = ce_dpr > 0 and pe_dpr > 0

        # M2: wall state + breach events. The wall level is the max-OI strike.
        ce_wall, pe_wall = sums["ce_wall"], sums["pe_wall"]
        p_spot = prev_spot.get(sym, spot)
        above_ceiling = ce_wall > 0 and spot > ce_wall
        below_floor   = pe_wall > 0 and spot < pe_wall
        breach_bull = ceiling_w and ce_wall > 0 and p_spot <= ce_wall < spot
        breach_bear = floor_w   and pe_wall > 0 and p_spot >= pe_wall > spot
        ceiling_active = ceiling_w and not above_ceiling   # wall still ahead
        floor_active   = floor_w   and not below_floor

        # M4: frontier — new session extreme this scan (vs tracked extremes).
        hi = sess_hi.get(sym)
        lo = sess_lo.get(sym)
        frontier_bull = hi is None or spot >= hi
        frontier_bear = lo is None or spot <= lo
        sess_hi[sym] = spot if hi is None or spot > hi else hi
        sess_lo[sym] = spot if lo is None or spot < lo else lo

        # M3: fresh commitment on the winning side.
        commit_bull = ce_doi > 0
        commit_bear = pe_doi > 0

        # M1 inverse: absorption — heavy current flow, bottom-tier progress.
        absorption = sym in top_dv and sym in low_eff

        # Q5: still pulling away from the field.
        z_now = cs_z.get(sym, 0.0)
        z_slope = z_now - prev_z.get(sym, z_now)

        s1 = _sign(spot - vwap) if vwap > 0 else 0
        s2_bull = rank_vel > 0 or (rank_vel == 0 and rank == 1)
        s2_bear = rank_vel < 0 or (rank_vel == 0 and rank == n_ranked and n_ranked > 1)

        # Flow must be meaningfully sized, not just correctly signed.
        flow_big = absdv.get(sym, 0.0) >= dv_med

        core_bull = [s1 > 0, s2_bull, dv_s > 0, da_s > 0, floor_w, not ceiling_active]
        core_bear = [s1 < 0, s2_bear, dv_s < 0, da_s < 0, ceiling_w, not floor_active]

        e_z = eff_z.get(sym, 0.0)
        # flow_big is deliberately NOT applied here. CONFIRM is already a
        # long conjunction (6/6 core signs + efficiency + no absorption + a
        # continuation mechanism); adding a median-flow gate on top took it
        # from 12 entries on 07-20 to 0. It stays on TRAP below, which is the
        # short condition chain it was aimed at - the tiny-DV counter-trend
        # fires of 07-27 (RELIANCE dv=497 firing like ITC dv=55750).
        qual_bull = e_z > 0 and not absorption and (
            breach_bull or (frontier_bull and commit_bull and z_slope > 0))
        qual_bear = e_z > 0 and not absorption and (
            breach_bear or (frontier_bear and commit_bear and z_slope < 0))

        regime = "NOISE"
        if not uncertainty:
            if all(core_bull) and qual_bull:
                regime = "CONFIRM_BULL"
            elif all(core_bear) and qual_bear:
                regime = "CONFIRM_BEAR"
            elif sym in trap_pool and not absorption and flow_big:
                p_dv = prev_dv.get(sym, 0)
                if nd > 0 and s1 < 0 and rank_vel <= 0:
                    regime = "TRAP_PE_FIRE" if (p_dv >= 0 and dv_s < 0) else "TRAP_PE_ARMED"
                elif nd < 0 and s1 > 0 and rank_vel >= 0:
                    regime = "TRAP_CE_FIRE" if (p_dv <= 0 and dv_s > 0) else "TRAP_CE_ARMED"

        # selection score: efficiency first, mechanism bonuses on top
        q_score = e_z + (2.0 if (breach_bull or breach_bear) else 0.0) \
                      + (1.0 if (frontier_bull or frontier_bear) else 0.0) \
                      + abs(z_slope)

        out[sym] = {
            "symbol": sym, "spot": spot, "vwap": vwap,
            "change_pct": sd.get("change_pct"), "rank": rank, "rank_vel": rank_vel,
            "nd": nd, "dv": r["dv"], "da": r["da"],
            "eff_z": round(e_z, 3), "z_slope": round(z_slope, 3),
            "frontier_bull": frontier_bull, "frontier_bear": frontier_bear,
            "commit_bull": commit_bull, "commit_bear": commit_bear,
            "breach_bull": breach_bull, "breach_bear": breach_bear,
            "absorption": absorption,
            "ce_wall": ce_wall, "pe_wall": pe_wall,
            "floor": floor_w, "ceiling": ceiling_w,
            "uncertainty": uncertainty,
            "flow_big": flow_big, "dv_median": round(dv_med, 1),
            "bull_signs": sum(1 for b in core_bull if b),
            "bear_signs": sum(1 for b in core_bear if b),
            "q_score": round(q_score, 3),
            "regime": regime,
        }

        prev_rank[sym] = rank
        prev_spot[sym] = spot
        prev_z[sym]    = z_now
        prev_dv[sym]   = dv_s
    return out
