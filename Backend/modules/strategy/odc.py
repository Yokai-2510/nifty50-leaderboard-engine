"""
odc — Opening Drive Capture (S6, "the new bootstrap"), v2 "Leader Lock".

Rides the opening auction's unfinished business: an unbalanced open leaves
residual pressure that must transact in the first seconds of continuous
trading. ODC observes ALL 50 stocks live inside the entry window
(09:15:00 → +window) and enters only the few that lock EVERYTHING below.
v2 raises every bar from "above the field" to "IS the field's leader" —
market open produces violent option repricings, and only the leaders of
that repricing pay for their own costs.

  MOMENTUM (cross-sectional leadership, no fixed thresholds):
    * trend efficiency  = |net move since open| / path length — z ≥ 0 vs
      the field (ties allowed: the early field is uniformly monotonic).
    * displacement      TOP DECILE of the field by |return since open| —
      the stock must BE a leader, not merely above average.
    * flow intensity    TOP DECILE by |DV| with real flow — same bar.
    * volume commitment TOP THIRD by traded volume (skipped gracefully
      when the feed carries no volume).

  DIRECTION (three live votes, all must agree — never the gap alone):
    V1 spot drive       = sign(spot − open)
    V2 premium diverg.  = sign(ΔCE premium − ΔPE premium since open)
    V3 aggressor flow   = sign(DV)
    veto: CE and PE premiums both rising (uncertainty repricing).
    Gap alignment is REPORTED, never a veto: openings that dip and then
    rip against the gap are among the strongest drives of the day, and
    the three live votes already demand the rip be real before a lock.

  PERSISTENCE: the locked state must hold for min_confirm_scans
  consecutive scans (a tick-count, not a clock), and the premium
  divergence must not have DECAYED across the streak (ties allowed —
  options print sparsely at 1s cadence).

Entry is event-driven: a candidate fires the scan it locks; strong opens
confirm in ~3-5s, weak ones never do. If nothing qualifies by window end,
ODC trades nothing that day — assurance over activity.

compute_scan() is pure w.r.t. its inputs (plain dicts) so the lock logic
is unit-testable without platform state.
"""

from typing import Any, Dict, Optional, Tuple


def _sign(v: Optional[float]) -> int:
    if v is None:
        return 0
    return 1 if v > 0 else (-1 if v < 0 else 0)


def _zs(values: Dict[str, float]) -> Dict[str, float]:
    vs = list(values.values())
    n = len(vs)
    if n < 3:
        return {k: 0.0 for k in values}
    mean = sum(vs) / n
    sd = (sum((v - mean) ** 2 for v in vs) / n) ** 0.5
    if sd <= 0:
        return {k: 0.0 for k in values}
    return {k: (v - mean) / sd for k, v in values.items()}


def compute_scan(stocks: Dict[str, Dict[str, Any]],
                 flow: Dict[str, Dict[str, Any]],
                 prem_delta: Dict[str, Tuple[float, float]],
                 tracker: dict,
                 min_confirm_scans: int) -> Dict[str, Dict[str, Any]]:
    """One observation scan over the universe.

    stocks     : {sym: {ltp, open[, prev_close, volume]}}   (live stock feed)
    flow       : {sym: {dv}}                                (aggressor flow)
    prem_delta : {sym: (d_ce, d_pe)}   premium change per side summed over
                 FRESH legs only, each leg baselined at its own first
                 post-open tick (stale-print-proof, composition-safe —
                 built by the processor). (0, 0) until a side has a leg.
    tracker    : mutated — prev ltp / path length / streaks / premium
                 state at streak start.

    Returns {sym: row} where row.locked marks a fully qualified candidate
    this scan (leadership gates + direction unanimity + vetoes + streak
    persistence with non-decaying premium).
    """
    path   = tracker.setdefault("path", {})       # path length accumulator
    prev_p = tracker.setdefault("prev_ltp", {})
    streak = tracker.setdefault("streak", {})     # consecutive qualified scans
    prem0  = tracker.setdefault("prem0", {})      # prem divergence at streak start

    eff_in: Dict[str, float] = {}
    ret_in: Dict[str, float] = {}
    dv_in:  Dict[str, float] = {}
    vol_in: Dict[str, float] = {}
    raw: Dict[str, Dict[str, Any]] = {}

    for sym, sd in stocks.items():
        spot = float(sd.get("ltp", 0) or 0)
        opn  = float(sd.get("open", 0) or 0) or spot
        if spot <= 0:
            continue
        # Path starts at the OPEN price, not at the first observed tick:
        # net displacement is measured from the open, so the open->first-tick
        # leg must be in the denominator too. Otherwise efficiency can exceed
        # 1.0 (and the first scan has no path at all, delaying every lock).
        # With this, path >= |net| always, so efficiency is bounded [0, 1].
        p = prev_p.get(sym)
        if p is None:
            p = opn
        path[sym] = path.get(sym, 0.0) + abs(spot - p)
        prev_p[sym] = spot

        net = spot - opn
        pl  = path.get(sym, 0.0)
        eff = (abs(net) / pl) if pl > 0 else 0.0
        ret = (net / opn) if opn > 0 else 0.0
        dv  = float((flow.get(sym) or {}).get("dv") or 0)
        pc  = float(sd.get("prev_close", 0) or 0)
        vol = float(sd.get("volume", 0) or 0)

        d_ce, d_pe = prem_delta.get(sym, (0.0, 0.0))

        raw[sym] = {"spot": spot, "open": opn, "net": net, "ret": ret,
                    "eff": eff, "dv": dv, "d_ce": d_ce, "d_pe": d_pe,
                    "pc": pc, "vol": vol}
        eff_in[sym] = eff
        ret_in[sym] = abs(ret)
        dv_in[sym]  = abs(dv)
        vol_in[sym] = vol

    eff_z = _zs(eff_in)
    ret_z = _zs(ret_in)
    dv_z  = _zs(dv_in)

    # Leadership sets — the lock must be the FIELD LEADER, not merely above
    # the field. Undefined below 3 names (no cross-section => no locks).
    n = len(raw)
    top_k = max(n // 10, 1)
    elig_ret: set = set()
    elig_dv:  set = set()
    elig_vol: set = set()
    vol_gate_on = False
    if n >= 3:
        elig_ret = {s for s, v in
                    sorted(ret_in.items(), key=lambda kv: -kv[1])[:top_k] if v > 0}
        elig_dv = {s for s, v in
                   sorted(dv_in.items(), key=lambda kv: -kv[1])[:top_k] if v > 0}
        # volume commitment: top third by traded volume — only when the feed
        # carries volume at all (degrades gracefully when absent).
        vol_gate_on = any(v > 0 for v in vol_in.values())
        if vol_gate_on:
            k3 = max((n + 2) // 3, 1)
            elig_vol = {s for s, v in
                        sorted(vol_in.items(), key=lambda kv: -kv[1])[:k3] if v > 0}

    out: Dict[str, Dict[str, Any]] = {}
    for sym, r in raw.items():
        # Direction: three votes, all agreeing, else no direction.
        v1 = _sign(r["net"])
        v2 = _sign(r["d_ce"] - r["d_pe"])
        v3 = _sign(r["dv"])
        direction = v1 if (v1 != 0 and v1 == v2 == v3) else 0
        uncertainty = r["d_ce"] > 0 and r["d_pe"] > 0

        # Gap alignment — INFORMATIONAL ONLY, never a veto. Dip-then-rip
        # openings (drive against the gap) are among the strongest moves of
        # the session; the three live votes already require the rip to be
        # real. Unknown prev_close (pc <= 0) reports as no-gap.
        gap = (r["open"] - r["pc"]) if r["pc"] > 0 else 0.0
        gap_fade = direction != 0 and gap != 0 and _sign(gap) == -direction

        ez, rz, dz = eff_z.get(sym, 0.0), ret_z.get(sym, 0.0), dv_z.get(sym, 0.0)
        # Efficiency keeps >= 0 (in the first scans almost every stock is
        # still monotonic, so eff ties near 1.0 and its z collapses to 0 for
        # the whole field — a strict > 0 there would block every early lock).
        # Displacement/flow/volume use LEADERSHIP sets, not z signs: v2's
        # whole point is that only the field's leaders qualify.
        momentum_ok = (ez >= 0 and sym in elig_ret and sym in elig_dv
                       and (not vol_gate_on or sym in elig_vol))

        qualified = (direction != 0 and momentum_ok and not uncertainty)
        prev_streak = streak.get(sym, 0)
        streak[sym] = prev_streak + 1 if qualified else 0
        prem_div = r["d_ce"] - r["d_pe"]
        if qualified and prev_streak == 0:
            prem0[sym] = prem_div          # premium state when the streak began
        # Premium slope over the streak: the divergence must not have DECAYED
        # in the trade direction (ties allowed — options print sparsely).
        p0 = prem0.get(sym, prem_div)
        prem_ok = direction == 0 or (prem_div - p0) * direction >= 0
        locked = (qualified and prem_ok
                  and streak[sym] >= max(min_confirm_scans, 1))

        out[sym] = {
            "symbol": sym, "spot": r["spot"], "open": r["open"],
            "ret_pct": round(r["ret"] * 100, 3), "eff": round(r["eff"], 3),
            "eff_z": round(ez, 3), "ret_z": round(rz, 3), "dv_z": round(dz, 3),
            "dv": r["dv"], "prem_div": round(prem_div, 3),
            "gap": round(gap, 2), "gap_fade": gap_fade,
            "vol": r["vol"],
            "leader_ret": sym in elig_ret, "leader_dv": sym in elig_dv,
            "leader_vol": (sym in elig_vol) if vol_gate_on else None,
            "votes": (v1, v2, v3), "direction": direction,
            "uncertainty": uncertainty, "streak": streak[sym],
            "locked": locked,
            "q_score": round(ez + rz + dz, 3),
        }
    return out
