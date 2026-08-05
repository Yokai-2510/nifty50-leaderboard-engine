"""
odc — Opening Drive Capture v2.

Market-open strategy only. The window is minutes wide, every symbol may be
entered at most once, and the whole point is to identify, inside the first
2-3 minutes, which of the 50 names is in a genuine one-directional drive that
will continue.

Why v2 differs from v1
----------------------
At 09:15 every level-based metric starts from the same place. Return-since-open
is zero for everyone, path efficiency is 1.0 for everyone, premium divergence is
zero for everyone. A cross-sectional z-score of a metric whose values are all
identical has zero dispersion and is not merely weak -- it is undefined.
Measured on 2026-08-05: efficiency across 49 symbols had std = 0.0000 at
09:15:05.

So v2 keys on RATES and TILTS rather than levels, and refuses any family whose
cross-sectional spread has not yet opened up. A family that has not
differentiated contributes None and drops out of the mean; it does not
contribute a zero that reads as a neutral observation.

Design rules
------------
  * No magnitude constants. Every gate is a cross-sectional percentile against
    the other symbols in the same scan, or a sign test.
  * Direction comes from the symbol's own behaviour, never from a gap, a
    settlement print or a leaderboard category. Measured 2026-08-05: the
    pre-open settlement read is identical to the open (corr 1.000) and its sign
    matched the subsequent move only 36% of the time -- worse than a coin flip.
  * Unknown is never false. mean_of_present throughout; coverage scales the
    final score so a symbol answering three questions cannot outrank one
    answering five.
  * One entry per symbol per session, enforced by the caller.
"""

from typing import Any, Dict, List, Optional, Tuple

# --------------------------------------------------------------------------
# small helpers (kept local so this module has no import-time dependencies)
# --------------------------------------------------------------------------


def _sign(v: Optional[float]) -> int:
    if v is None:
        return 0
    return 1 if v > 0 else (-1 if v < 0 else 0)


def _mean_of_present(vals: List[Optional[float]]) -> Optional[float]:
    got = [v for v in vals if v is not None]
    return (sum(got) / len(got)) if got else None


def _pct_rank(values: Dict[str, Optional[float]]) -> Tuple[Dict[str, Optional[float]], bool]:
    """Cross-sectional percentile mapped to [-1, +1], over PRESENT values only.

    Returns (ranks, differentiated). `differentiated` is False when fewer than
    three symbols have a value or when every value is identical -- in that case
    the family carries no information and every rank is None rather than 0.0.
    A zero would be indistinguishable from a genuine mid-pack reading.
    """
    present = {k: v for k, v in values.items() if v is not None}
    n = len(present)
    if n < 3:
        return {k: None for k in values}, False
    lo = min(present.values())
    hi = max(present.values())
    if hi - lo <= 0:
        return {k: None for k in values}, False
    order = sorted(present.items(), key=lambda kv: kv[1])
    out: Dict[str, Optional[float]] = {k: None for k in values}
    for i, (k, _) in enumerate(order):
        out[k] = 2.0 * (i / (n - 1)) - 1.0
    return out, True


def _quantile(sorted_vals: List[float], q: float) -> float:
    if not sorted_vals:
        return 0.0
    i = int(round(q * (len(sorted_vals) - 1)))
    return sorted_vals[max(0, min(i, len(sorted_vals) - 1))]


# --------------------------------------------------------------------------
# main scan
# --------------------------------------------------------------------------

def compute_scan(stocks: Dict[str, Dict[str, Any]],
                 flow: Dict[str, Dict[str, Any]],
                 prem_delta: Dict[str, Tuple[float, float]],
                 tracker: dict,
                 min_confirm_scans: int,
                 cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    """One observation scan over the universe.

    stocks     : {sym: {ltp, open, prev_close, volume}}
    flow       : {sym: {dv, nd, fr, ce_buy, ce_sell, pe_buy, pe_sell}}
                 per-side volumes are optional; the flow-tilt family simply
                 drops out when they are absent.
    prem_delta : {sym: (d_ce, d_pe)} premium change per side, summed over FRESH
                 legs only, each leg baselined at its own first post-open tick
                 (stale-print-proof, composition-safe -- built by the caller).
    tracker    : mutated. Holds per-symbol history for rate computation.
    cfg        : entry block; all keys optional, all percentiles.

    Returns {sym: row}; row["locked"] marks a fully qualified candidate.
    """
    cfg = cfg or {}
    entry_pctile = float(cfg.get("entry_pctile", 0.80))
    part_pctile = float(cfg.get("participation_pctile", 0.50))
    eff_pctile = float(cfg.get("efficiency_pctile", 0.40))
    min_agree = float(cfg.get("min_agree_frac", 0.66))
    fast_scans = int(cfg.get("fast_window_scans", 3))
    slow_scans = int(cfg.get("slow_window_scans", 10))
    require_multiscale = bool(cfg.get("require_multiscale", True))
    exhaust_pctile = float(cfg.get("exhaustion_pctile", 0.95))

    hist = tracker.setdefault("hist", {})        # sym -> [snapshot dicts]
    path = tracker.setdefault("path", {})
    prev_p = tracker.setdefault("prev_ltp", {})
    streak = tracker.setdefault("streak", {})

    raw: Dict[str, Dict[str, Any]] = {}

    for sym, sd in stocks.items():
        spot = float(sd.get("ltp", 0) or 0)
        opn = float(sd.get("open", 0) or 0) or spot
        if spot <= 0:
            continue

        # Path accumulates from the OPEN, not from the first observed tick, so
        # the open->first-tick leg is in the denominator. Without it efficiency
        # can exceed 1.0 and the first scan has no path at all.
        p = prev_p.get(sym)
        if p is None:
            p = opn
        path[sym] = path.get(sym, 0.0) + abs(spot - p)
        prev_p[sym] = spot

        net = spot - opn
        pl = path.get(sym, 0.0)
        eff = (abs(net) / pl) if pl > 0 else None
        ret = (net / opn * 100.0) if opn > 0 else 0.0

        fr_ = flow.get(sym) or {}
        d_ce, d_pe = prem_delta.get(sym, (0.0, 0.0))
        prem_div = d_ce - d_pe

        ceb = fr_.get("ce_buy")
        ces = fr_.get("ce_sell")
        peb = fr_.get("pe_buy")
        pes = fr_.get("pe_sell")
        flow_tilt = None
        if None not in (ceb, ces, peb, pes):
            tot = float(ceb) + float(ces) + float(peb) + float(pes)
            if tot > 0:
                flow_tilt = ((float(ceb) - float(ces)) - (float(peb) - float(pes))) / tot

        snap = {"ret": ret, "prem_div": prem_div, "vol": float(sd.get("volume", 0) or 0),
                "flow_tilt": flow_tilt, "spot": spot}
        h = hist.setdefault(sym, [])
        h.append(snap)
        if len(h) > slow_scans + 2:
            del h[0]

        def _delta(key: str, back: int) -> Optional[float]:
            if len(h) <= back:
                return None
            a, b = h[-1].get(key), h[-1 - back].get(key)
            if a is None or b is None:
                return None
            return a - b

        raw[sym] = {
            "spot": spot, "open": opn, "ret": ret, "eff": eff,
            "prem_div": prem_div, "dv": float(fr_.get("dv") or 0),
            "nd": fr_.get("nd"), "fr": fr_.get("fr"),
            "vol": snap["vol"], "flow_tilt": flow_tilt,
            "d_ce": d_ce, "d_pe": d_pe,
            # signed rate families
            "drive_fast": _delta("ret", fast_scans),
            "drive_slow": _delta("ret", slow_scans),
            "prem_vel": _delta("prem_div", fast_scans),
            "tilt_vel": _delta("flow_tilt", fast_scans),
            # unsigned quality families
            "vol_rate": _delta("vol", fast_scans),
        }

    if len(raw) < 3:
        return {}

    # ---- cross-sectional ranks; families that have not differentiated drop out
    r_drive, ok_drive = _pct_rank({s: raw[s]["drive_fast"] for s in raw})
    r_prem, ok_prem = _pct_rank({s: raw[s]["prem_vel"] for s in raw})
    r_tilt, ok_tilt = _pct_rank({s: raw[s]["flow_tilt"] for s in raw})
    r_tiltv, ok_tiltv = _pct_rank({s: raw[s]["tilt_vel"] for s in raw})
    r_part, ok_part = _pct_rank({s: raw[s]["vol_rate"] for s in raw})
    r_eff, ok_eff = _pct_rank({s: raw[s]["eff"] for s in raw})

    signed_fams = (("drive", r_drive), ("prem", r_prem),
                   ("tilt", r_tilt), ("tiltv", r_tiltv))
    n_signed = sum(1 for _, r in signed_fams if any(v is not None for v in r.values()))

    comps = {}
    for s in raw:
        comps[s] = _mean_of_present([r.get(s) for _, r in signed_fams])
    comp_vals = sorted(abs(v) for v in comps.values() if v is not None)
    entry_cut = _quantile(comp_vals, entry_pctile) if comp_vals else None

    part_vals = sorted(v for v in (r_part.get(s) for s in raw) if v is not None)
    part_cut = _quantile(part_vals, part_pctile) if part_vals else None
    eff_vals = sorted(v for v in (r_eff.get(s) for s in raw) if v is not None)
    eff_cut = _quantile(eff_vals, eff_pctile) if eff_vals else None

    out: Dict[str, Dict[str, Any]] = {}
    for sym, r in raw.items():
        comp = comps.get(sym)
        reasons: List[str] = []

        direction = 0
        agree = None
        if comp is None:
            reasons.append("no_signed_families")
        else:
            side = 1 if comp > 0 else (-1 if comp < 0 else 0)
            got = [rr.get(sym) for _, rr in signed_fams if rr.get(sym) is not None]
            if got:
                agree = sum(1 for v in got if _sign(v) == side) / len(got)
            if side == 0:
                reasons.append("flat_composite")
            elif agree is None or agree < min_agree:
                reasons.append("families_disagree")
            else:
                direction = side

        # price itself must not contradict the composite
        if direction and _sign(r["ret"]) and _sign(r["ret"]) != direction:
            reasons.append("price_disagrees")
            direction = 0

        # multi-scale: the fast and slow drive must point the same way
        if direction and require_multiscale:
            ds = r.get("drive_slow")
            if ds is not None and _sign(ds) and _sign(ds) != direction:
                reasons.append("timescales_disagree")
                direction = 0

        # both premiums richening is volatility repricing, not direction
        uncertainty = (r["d_ce"] > 0 and r["d_pe"] > 0)
        if direction and uncertainty:
            reasons.append("vol_repricing")
            direction = 0

        qualified = direction != 0
        if qualified and entry_cut is not None and abs(comp) < entry_cut:
            reasons.append("below_entry_pctile")
            qualified = False
        if qualified and ok_part and part_cut is not None:
            pv = r_part.get(sym)
            if pv is None or pv < part_cut:
                reasons.append("participation_low")
                qualified = False
        if qualified and ok_eff and eff_cut is not None:
            ev = r_eff.get(sym)
            if ev is None or ev < eff_cut:
                reasons.append("path_choppy")
                qualified = False

        prev_streak = streak.get(sym, 0)
        streak[sym] = prev_streak + 1 if qualified else 0
        locked = qualified and streak[sym] >= max(min_confirm_scans, 1)
        if qualified and not locked:
            reasons.append("awaiting_persistence")

        coverage = (len([1 for _, rr in signed_fams if rr.get(sym) is not None])
                    / max(n_signed, 1)) if n_signed else 0.0
        q_score = (abs(comp) * coverage * ((agree or 0.0))) if comp is not None else 0.0

        out[sym] = {
            "symbol": sym, "spot": r["spot"], "open": r["open"],
            "ret_pct": round(r["ret"], 3),
            "eff": round(r["eff"], 3) if r["eff"] is not None else None,
            "prem_div": round(r["prem_div"], 3),
            "dv": r["dv"], "nd": r["nd"], "fr": r["fr"], "vol": r["vol"],
            "flow_tilt": round(r["flow_tilt"], 4) if r["flow_tilt"] is not None else None,
            "drive_fast": r["drive_fast"], "drive_slow": r["drive_slow"],
            "prem_vel": r["prem_vel"], "vol_rate": r["vol_rate"],
            "rank_drive": r_drive.get(sym), "rank_prem": r_prem.get(sym),
            "rank_tilt": r_tilt.get(sym), "rank_part": r_part.get(sym),
            "rank_eff": r_eff.get(sym),
            "composite": round(comp, 4) if comp is not None else None,
            "agree": round(agree, 2) if agree is not None else None,
            "coverage": round(coverage, 2),
            "direction": direction,
            "uncertainty": uncertainty,
            "streak": streak[sym],
            "locked": locked,
            "reasons": reasons,
            "q_score": round(q_score, 4),
            # families admitted this scan, for telemetry
            "admitted": [n for n, ok in (("drive", ok_drive), ("prem", ok_prem),
                                         ("tilt", ok_tilt), ("tiltv", ok_tiltv),
                                         ("part", ok_part), ("eff", ok_eff)) if ok],
        }

    return out
