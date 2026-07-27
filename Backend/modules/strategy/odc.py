"""
odc — Opening Drive Capture (S6, "the new bootstrap").

Rides the opening auction's unfinished business: an unbalanced open leaves
residual pressure that must transact in the first seconds of continuous
trading. Instead of blindly trading the #1 gainer/loser (old bootstrap),
ODC observes ALL 50 stocks live inside the entry window (09:15:00 →
09:15:00+window) and enters only the few that lock BOTH:

  MOMENTUM (cross-sectional, no fixed thresholds):
    * trend efficiency  = |net move since open| / path length  (straight
      drive ≈ 1, scribble ≈ 0) — z > 0 vs the field
    * displacement      = |return since open| z > 0 (an actual leader)
    * flow intensity    = |DV| z > 0 (aggressive option flow behind it)

  DIRECTION (three live votes, all must agree — never the gap alone):
    V1 spot drive       = sign(spot − open)
    V2 premium diverg.  = sign(ΔCE premium − ΔPE premium since open)
    V3 aggressor flow   = sign(DV)
    veto: CE and PE premiums both rising (uncertainty repricing).

  PERSISTENCE: the locked state must hold for min_confirm_scans
  consecutive scans (a tick-count, not a clock) — no one-tick flickers.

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
                 min_confirm_scans: int,
                 min_eff: float = 0.0,
                 progress_scans: int = 0) -> Dict[str, Dict[str, Any]]:
    """One observation scan over the universe.

    stocks     : {sym: {ltp, open}}            (live stock feed)
    flow       : {sym: {dv}}                   (aggressor flow rows)
    prem_delta : {sym: (d_ce, d_pe)}           premium change per side summed
                 over FRESH legs only, each leg baselined at its own first
                 post-open tick (stale-print-proof, composition-safe — built
                 by the processor). (0, 0) until a side has a fresh leg.
    tracker    : mutated — prev ltp / path length / streaks.

    Returns {sym: row} where row.locked marks a fully qualified candidate
    this scan (direction unanimity + momentum gates + persistence).
    """
    path   = tracker.setdefault("path", {})       # path length accumulator
    prev_p = tracker.setdefault("prev_ltp", {})
    streak = tracker.setdefault("streak", {})     # consecutive qualified scans
    prem0  = tracker.setdefault("prem0", {})
    hist   = tracker.setdefault("spot_hist", {})   # recent spots (stall check)      # prem divergence at streak start

    eff_in: Dict[str, float] = {}
    ret_in: Dict[str, float] = {}
    dv_in:  Dict[str, float] = {}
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
        _h = hist.setdefault(sym, [])
        _h.append(spot)
        if len(_h) > 32:
            del _h[0]

        net = spot - opn
        pl  = path.get(sym, 0.0)
        eff = (abs(net) / pl) if pl > 0 else 0.0
        ret = (net / opn) if opn > 0 else 0.0
        dv  = float((flow.get(sym) or {}).get("dv") or 0)

        d_ce, d_pe = prem_delta.get(sym, (0.0, 0.0))

        raw[sym] = {"spot": spot, "open": opn, "net": net, "ret": ret,
                    "eff": eff, "dv": dv, "d_ce": d_ce, "d_pe": d_pe}
        eff_in[sym] = eff
        ret_in[sym] = abs(ret)
        dv_in[sym]  = abs(dv)

    eff_z = _zs(eff_in)
    ret_z = _zs(ret_in)
    dv_z  = _zs(dv_in)

    out: Dict[str, Dict[str, Any]] = {}
    for sym, r in raw.items():
        # Direction: three votes, all agreeing, else no direction.
        v1 = _sign(r["net"])
        v2 = _sign(r["d_ce"] - r["d_pe"])
        v3 = _sign(r["dv"])
        direction = v1 if (v1 != 0 and v1 == v2 == v3) else 0
        uncertainty = r["d_ce"] > 0 and r["d_pe"] > 0

        ez, rz, dz = eff_z.get(sym, 0.0), ret_z.get(sym, 0.0), dv_z.get(sym, 0.0)
        # Efficiency uses >= 0, displacement and flow use > 0. Reason: in the
        # first scans almost every stock is still monotonic (too few ticks to
        # zigzag), so efficiency ties near 1.0 and its z collapses to 0 for the
        # whole field. A strict > 0 there would read "carries no information
        # yet" as "disqualified" and block every early lock — the exact trades
        # ODC exists for. Efficiency's job is to REJECT names moving less
        # cleanly than the field once paths diverge; displacement and flow
        # (always variant across 50 names) do the actual selecting.
        # UNIDIRECTIONALITY FLOOR (the continuation logic): efficiency is
        # |net move| / path travelled. At 1.0 every tick went the SAME way -
        # not one pullback - which means no seller stepped in to supply the
        # move. Thin opposing supply ahead is the mechanical reason a drive
        # continues; a scribble at the same displacement means two-sided
        # trading and no such implication. v1 only asked ez >= 0 ("at least
        # average vs the field"), so on a choppy morning the LEAST choppy of
        # a choppy field qualified. An ABSOLUTE floor demands the drive be
        # genuinely one-directional, not merely relatively so.
        eff_ok = r["eff"] >= min_eff
        # STALL GATE (continuation, not history): path efficiency measures how
        # cleanly the move got here, but it does NOT decay when the move stops.
        # If price freezes, net and path both freeze and eff stays pinned at
        # its old value, so a stock that ripped in the first seconds and then
        # went flat looked identical to one still rising - and locked.
        # Continuation means STILL ADVANCING: require net progress in the trade
        # direction over the last progress_scans scans, not merely since open.
        # 0 disables. (A DECAYING drive is already caught by eff itself, which
        # falls as path grows while net shrinks; only the flat case needs this.)
        h = hist.get(sym, [])
        if progress_scans > 0 and len(h) > progress_scans:
            progress_ok = (h[-1] - h[-1 - progress_scans]) * v1 > 0
        else:
            progress_ok = True     # not enough history yet - unknown, not false
        momentum_ok = ez >= 0 and rz > 0 and dz > 0 and eff_ok and progress_ok

        qualified = direction != 0 and momentum_ok and not uncertainty
        prev_streak = streak.get(sym, 0)
        streak[sym] = prev_streak + 1 if qualified else 0
        # LIGHT momentum-confirmation touch (not a hard filter): the premium
        # divergence that fired the direction must still be BUILDING at lock,
        # not fading — measured from the value when the streak began. Ties are
        # allowed (options print sparsely at 1s), so this only rejects a lock
        # whose option premium is actively rolling over against the trade.
        prem_div = r["d_ce"] - r["d_pe"]
        if qualified and prev_streak == 0:
            prem0[sym] = prem_div
        p0 = prem0.get(sym, prem_div)
        prem_ok = direction == 0 or (prem_div - p0) * direction >= 0
        locked = qualified and prem_ok and streak[sym] >= max(min_confirm_scans, 1)

        out[sym] = {
            "symbol": sym, "spot": r["spot"], "open": r["open"],
            "ret_pct": round(r["ret"] * 100, 3), "eff": round(r["eff"], 3),
            "eff_z": round(ez, 3), "ret_z": round(rz, 3), "dv_z": round(dz, 3),
            "dv": r["dv"], "prem_div": round(r["d_ce"] - r["d_pe"], 3),
            "votes": (v1, v2, v3), "direction": direction,
            "eff_ok": eff_ok, "progress_ok": progress_ok,
            "uncertainty": uncertainty, "streak": streak[sym],
            "prem_ok": prem_ok, "locked": locked,
            "q_score": round(ez + rz + dz, 3),
        }
    return out
