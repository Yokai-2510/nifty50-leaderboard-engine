"""
triad — Flow–Structure Alignment (S5, v4 "Conviction Ignition").

Price decides direction; flow confirms; structure vetoes — evaluated on the
CURRENT tick (v1 speed). v4 keeps v1's six-sign core and stacks a CONVICTION
layer on top: the stock must not merely agree with itself, it must be the
FIELD'S leader with visible, replenishing institutional flow. Rationale: a
genuine overnight repricing is executed by algos slicing a parent order over
tens of minutes — it CANNOT complete instantly, so its continuation is
mechanically assured while the residue keeps arriving. The conviction gates
are the observable signature of exactly that; retail bursts and stop-runs
fail them within a few scans.

  CORE (v1, unanimous):  spot>VWAP · rank velocity (boundary-saturated) ·
                         DV>0 · DA>0 · floor forming · no ACTIVE ceiling.
                         OI-derived signs are treated as UNKNOWN — not
                         false — until the first OI refresh arrives (the
                         exchange disseminates OI ~1/min; requiring OI
                         motion before that silently disabled the strategy
                         for the first minute of the session).

  CONVICTION (all required; cross-sectional / tick-count, no clocks):
    dominance      |ND| in the field's top QUINTILE, signed with the trade —
                   a whisper and a scream no longer score the same.
    leadership     top quintile of the field by SIGNED displacement on the
                   trade's side — a leader of the move, without confining
                   entries to a fixed top-N of the leaderboard (rank
                   velocity already lives in the core's S2).
    duty-cycle     ≥80% of the last ≤10 non-zero flow readings on the
                   trade's side (min 3) — replenishment, not one spike.
    premium front  the side's summed premium at its session high — the
                   options market agreeing with the move, not fading it.

  IGNITION (any one; armed STATES, not single-scan knife-edges — v3's
  frontier/breach were tested on the exact tick they occurred and read
  0/50 all session):
    wall hold      spot holding beyond the max-OI strike whose writers are
                   trapped — forced covering pressure while it holds.
    cascade        DA one-sided for ≥3 consecutive scans — the accelerating
                   signature of forced covering / stop runs.
    extreme zone   spot in the outer 10% of its own session range (price
                   discovery), once a real range exists.

  VETOES: absorption (top-decile flow, bottom-decile progress — someone
  large is selling into it) · uncertainty (both premium sums rising).

Regimes: CONFIRM_BULL/BEAR (core+conviction+ignition) · TRAP_*_ARMED/FIRE
(crowd capitulation, magnitude-gated, unchanged from v3) · NOISE. Entries
are consumed as EVENTS by the processor, which additionally demands TWO
consecutive qualified scans with net flow still increasing between them.

No time constants. Anchors: session open, strike levels, session extremes,
sign flips. Magnitudes: cross-sectional z / decile ranks / tick counts.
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
    """Per-symbol TRIAD v4 state. Mutates tracker (session baselines,
    extremes, flow history, premium highs, DA streaks, prev spot/z/dv)."""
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
    dv_hist    = tracker.setdefault("dv_hist", {})    # last ≤10 flow signs/sym
    prem_hi    = tracker.setdefault("prem_hi", {})    # side premium session highs
    da_pos     = tracker.setdefault("da_pos", {})     # consecutive DA>0 scans
    da_neg     = tracker.setdefault("da_neg", {})     # consecutive DA<0 scans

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

    # decile boundaries (self-scaling with universe size)
    n_u = len(raw)
    top_k = max(n_u // 10, 1)
    dv_rank_desc: List[Tuple[str, float]] = sorted(absdv.items(), key=lambda kv: -kv[1])
    top_dv = {s for s, v in dv_rank_desc[:top_k] if v > 0}
    eff_rank_asc: List[Tuple[str, float]] = sorted(eff_z.items(), key=lambda kv: kv[1])
    low_eff = {s for s, _ in eff_rank_asc[:top_k]}
    # conviction pools are QUINTILES: wide enough for a ~20-trade day, still
    # cross-sectional leadership rather than above-average.
    k5 = max(n_u // 5, 1)
    # dominance pool: top quintile by ACCUMULATED net flow magnitude
    nd_rank_desc = sorted(((s, abs(r["nd"])) for s, r in raw.items()),
                          key=lambda kv: -kv[1])
    top_nd = {s for s, v in nd_rank_desc[:k5] if v > 0}
    # displacement leadership per side: top quintile by SIGNED change_pct
    cp_sorted = sorted(ret_in.items(), key=lambda kv: -kv[1])
    lead_bull = {s for s, v in cp_sorted[:k5] if v > 0}
    lead_bear = {s for s, v in cp_sorted[-k5:] if v < 0}

    # ---- pass 2: signs, structure, conviction, ignition, regime ----------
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
        # OI disseminates ~1/min: until the first refresh moves it, OI-derived
        # signs are UNKNOWN, not false. Requiring them before that silently
        # disabled every entry for the first minute of the session.
        oi_live = base is not None and (abs(ce_doi) > 0 or abs(pe_doi) > 0)

        # M2: wall state. Breach events kept for the screener display.
        ce_wall, pe_wall = sums["ce_wall"], sums["pe_wall"]
        p_spot = prev_spot.get(sym, spot)
        above_ceiling = ce_wall > 0 and spot > ce_wall
        below_floor   = pe_wall > 0 and spot < pe_wall
        breach_bull = ceiling_w and ce_wall > 0 and p_spot <= ce_wall < spot
        breach_bear = floor_w   and pe_wall > 0 and p_spot >= pe_wall > spot
        ceiling_active = ceiling_w and not above_ceiling   # wall still ahead
        floor_active   = floor_w   and not below_floor

        # Session extremes (update first: the current tick is part of the range).
        hi = sess_hi.get(sym)
        lo = sess_lo.get(sym)
        frontier_bull = hi is None or spot >= hi   # display only in v4
        frontier_bear = lo is None or spot <= lo
        sess_hi[sym] = spot if hi is None or spot > hi else hi
        sess_lo[sym] = spot if lo is None or spot < lo else lo

        # M3: fresh commitment (display; wall-hold ignition subsumes its role).
        commit_bull = ce_doi > 0
        commit_bear = pe_doi > 0

        # M1 inverse: absorption — heavy current flow, bottom-tier progress.
        absorption = sym in top_dv and sym in low_eff

        z_now = cs_z.get(sym, 0.0)
        z_slope = z_now - prev_z.get(sym, z_now)

        s1 = _sign(spot - vwap) if vwap > 0 else 0
        s2_bull = rank_vel > 0 or (rank_vel == 0 and rank == 1)
        s2_bear = rank_vel < 0 or (rank_vel == 0 and rank == n_ranked and n_ranked > 1)

        core_bull = [s1 > 0, s2_bull, dv_s > 0, da_s > 0,
                     (floor_w if oi_live else True),
                     not (ceiling_active if oi_live else False)]
        core_bear = [s1 < 0, s2_bear, dv_s < 0, da_s < 0,
                     (ceiling_w if oi_live else True),
                     not (floor_active if oi_live else False)]

        # ---- CONVICTION (v4) -------------------------------------------
        # duty-cycle: last ≤10 flow readings; zeros kept but not counted.
        h = dv_hist.setdefault(sym, [])
        h.append(dv_s)
        if len(h) > 10:
            del h[0]
        nz = [s for s in h if s]
        duty_frac_bull = (sum(1 for s in nz if s > 0) / len(nz)) if nz else 0.0
        duty_bull = len(nz) >= 3 and duty_frac_bull >= 0.8
        duty_bear = len(nz) >= 3 and (1.0 - duty_frac_bull) >= 0.8

        # premium frontier: the side's summed premium at its session high.
        ph = prem_hi.setdefault(sym, {"ce": 0.0, "pe": 0.0})
        prem_front_bull = sums["ce_prem"] > 0 and sums["ce_prem"] >= ph["ce"]
        prem_front_bear = sums["pe_prem"] > 0 and sums["pe_prem"] >= ph["pe"]
        if sums["ce_prem"] > ph["ce"]:
            ph["ce"] = sums["ce_prem"]
        if sums["pe_prem"] > ph["pe"]:
            ph["pe"] = sums["pe_prem"]

        dominance_bull = sym in top_nd and nd > 0
        dominance_bear = sym in top_nd and nd < 0
        # Leadership is the displacement quintile on the trade's side — NOT a
        # fixed top-N of the leaderboard (rank velocity already lives in S2).
        leadership_bull = sym in lead_bull
        leadership_bear = sym in lead_bear

        conviction_bull = (dominance_bull and leadership_bull and
                           duty_bull and prem_front_bull)
        conviction_bear = (dominance_bear and leadership_bear and
                           duty_bear and prem_front_bear)

        # ---- IGNITION (armed states) -----------------------------------
        da_pos[sym] = da_pos.get(sym, 0) + 1 if da_s > 0 else 0
        da_neg[sym] = da_neg.get(sym, 0) + 1 if da_s < 0 else 0
        cascade_bull = da_pos[sym] >= 3
        cascade_bear = da_neg[sym] >= 3

        hi2, lo2 = sess_hi[sym], sess_lo[sym]
        rng = hi2 - lo2
        range_pos = (spot - lo2) / rng if rng > 0 else None
        zone_bull = range_pos is not None and range_pos >= 0.9
        zone_bear = range_pos is not None and range_pos <= 0.1

        wall_hold_bull = ceiling_w and above_ceiling   # trapped call writers
        wall_hold_bear = floor_w and below_floor       # trapped put writers

        ignition_bull = wall_hold_bull or cascade_bull or zone_bull
        ignition_bear = wall_hold_bear or cascade_bear or zone_bear

        e_z = eff_z.get(sym, 0.0)
        qual_bull = e_z > 0 and not absorption and conviction_bull and ignition_bull
        qual_bear = e_z > 0 and not absorption and conviction_bear and ignition_bear

        regime = "NOISE"
        if not uncertainty:
            if all(core_bull) and qual_bull:
                regime = "CONFIRM_BULL"
            elif all(core_bear) and qual_bear:
                regime = "CONFIRM_BEAR"
            elif sym in trap_pool and not absorption:
                p_dv = prev_dv.get(sym, 0)
                if nd > 0 and s1 < 0 and rank_vel <= 0:
                    regime = "TRAP_PE_FIRE" if (p_dv >= 0 and dv_s < 0) else "TRAP_PE_ARMED"
                elif nd < 0 and s1 > 0 and rank_vel >= 0:
                    regime = "TRAP_CE_FIRE" if (p_dv <= 0 and dv_s > 0) else "TRAP_CE_ARMED"

        # selection score: efficiency first, mechanism bonuses on top
        q_score = e_z + abs(z_slope) \
            + (2.0 if (wall_hold_bull or wall_hold_bear) else 0.0) \
            + (1.0 if (cascade_bull or cascade_bear) else 0.0) \
            + (1.0 if (zone_bull or zone_bear) else 0.0)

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
            "oi_live": oi_live,
            "dominance": 1 if dominance_bull else (-1 if dominance_bear else 0),
            "leadership": 1 if leadership_bull else (-1 if leadership_bear else 0),
            "duty": round(duty_frac_bull, 2) if nz else None,
            "prem_frontier_bull": prem_front_bull,
            "prem_frontier_bear": prem_front_bear,
            "wall_hold_bull": wall_hold_bull, "wall_hold_bear": wall_hold_bear,
            "cascade_bull": cascade_bull, "cascade_bear": cascade_bear,
            "range_pos": round(range_pos, 3) if range_pos is not None else None,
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
