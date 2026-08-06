"""
odc — Opening Drive Capture v3.

Market-open strategy. Every symbol may be entered at most once. There is no
clock gate: a symbol fires the instant its own gates hold, whether that is
eight seconds after the open or ninety.

What changed from v2, and why
-----------------------------
v2 ranked four families cross-sectionally and took the top N. On its first live
open (2026-08-06) it filled all five slots between +3s and +5s, on symbols that
finished 21st, 32nd, 41st, 47th and 50th of 50 by end-of-window move. The three
biggest opportunities of the morning -- HINDALCO -1.53%, JIOFIN +1.53%,
TITAN +1.47%, each roughly 18% on an ATM option -- were never entered because
the slots were gone.

The fault was not the families. It was that a RANKING always has a top, even
when the field has not separated. At +3s every score is near-identical and the
ranking is noise wearing a number's clothes.

v3 replaces ranking with absolute pass/fail gates on quantities that are
scale-free per symbol, so a single cut is fair across all 50 names and the
gate itself decides when the field has separated.

Measured basis (2026-08-06 open, 50 symbols, 1s tape)
-----------------------------------------------------
A full battery -- 73 raw columns, derived velocities at three windows, ratios,
tilts, gap and prev-close context -- was scored by AUC and by captured forward
excursion across seven entry times. One thing was stable:

    |drive| weighted by participation:  0.52 0.50 0.50 0.40 0.45 0.48 0.42
                                        (+10s through +90s)

Everything that scored higher failed to hold across time marks. Net-delta
inversion peaked at +0.90 at +10s and fell to +0.28 by +20s; flow-agreement ran
0.14, 0.13, 0.17, 0.79, 0.93, 0.56. Those are reshuffles of which names got
picked, not mechanisms, and they are not used here.

Forward CLOSE is approximately zero at every entry time while forward EXCURSION
is +0.3 to +0.6%. The move is a spike, not a trend, so the exit must take the
excursion rather than hold for a level.

Gate calibration
----------------
Swept 30 combinations against the same open. Chosen: sigma>=8, eff>=0.45,
surge>=1.5 -- 7 entries, mean forward excursion +0.55% (~+7% on an ATM option),
catching 4 of the session's 10 biggest movers. v2 on the same tape produced
+0.33% on 5 entries and caught 2.

sigma>=10 scored marginally higher (+0.58%) on TWO entries and was rejected: a
two-trade optimum fitted to one session is not an optimum.

THESE GATES ARE FITTED IN-SAMPLE. They were selected by scoring against the very
session they are measured on, so +0.55% is an optimistic estimate. The honest
out-of-sample expectation is lower. The first genuine test is the next open,
which the 09:10 recorder captures without this strategy having seen it.
"""

from typing import Any, Dict, List, Optional, Tuple
import math


def _sign(v: Optional[float]) -> int:
    if v is None:
        return 0
    return 1 if v > 0 else (-1 if v < 0 else 0)


def compute_scan(stocks: Dict[str, Dict[str, Any]],
                 flow: Dict[str, Dict[str, Any]],
                 prem_delta: Dict[str, Tuple[float, float]],
                 tracker: dict,
                 min_confirm_scans: int,
                 cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    """One observation scan. row["locked"] marks a symbol that passes every gate.

    stocks     : {sym: {ltp, open, prev_close, volume}}
    flow       : {sym: {dv, nd, fr, ce_buy, ce_sell, pe_buy, pe_sell}}
    prem_delta : {sym: (d_ce, d_pe)} premium change per side, fresh legs only
    tracker    : mutated; holds per-symbol history
    cfg        : entry block
    """
    cfg = cfg or {}
    K_SIGMA = float(cfg.get("drive_sigma_min", 8.0))
    EFF_MIN = float(cfg.get("efficiency_min", 0.45))
    SURGE_MIN = float(cfg.get("volume_surge_min", 1.5))
    VOL_LOOK = int(cfg.get("surge_lookback_scans", 10))
    MIN_SAMPLES = int(cfg.get("min_samples", 10))

    hist = tracker.setdefault("hist", {})
    path = tracker.setdefault("path", {})
    prev_p = tracker.setdefault("prev_ltp", {})
    rets = tracker.setdefault("rets", {})
    streak = tracker.setdefault("streak", {})

    out: Dict[str, Dict[str, Any]] = {}

    for sym, sd in stocks.items():
        spot = float(sd.get("ltp", 0) or 0)
        opn = float(sd.get("open", 0) or 0) or spot
        if spot <= 0 or opn <= 0:
            continue

        # ---- path from the OPEN, so efficiency is bounded [0,1] ---------
        p = prev_p.get(sym)
        if p is None:
            p = opn
        step = abs(spot - p)
        path[sym] = path.get(sym, 0.0) + step
        if p:
            rr = rets.setdefault(sym, [])
            rr.append(step / p)
            if len(rr) > 120:
                del rr[0]
        prev_p[sym] = spot

        h = hist.setdefault(sym, [])
        h.append({"spot": spot, "vol": float(sd.get("volume", 0) or 0)})
        if len(h) > VOL_LOOK * 2 + 4:
            del h[0]

        net = spot - opn
        pl = path.get(sym, 0.0)
        drive_pct = net / opn * 100.0
        eff = (abs(net) / pl) if pl > 0 else None

        reasons: List[str] = []

        # ---- G1: drive in the symbol's OWN realised-vol units -----------
        # A 0.8% move is unremarkable for one name and extreme for another.
        # Dividing by the symbol's own realised volatility since the open
        # makes one cut fair across all 50 without any cross-sectional rank.
        rr = [x for x in (rets.get(sym) or []) if x]
        drive_sigma = None
        if len(rr) >= MIN_SAMPLES:
            # Per-tick volatility, NOT scaled by sample count. An earlier
            # version multiplied by sqrt(n), so the denominator grew as the
            # session went on and the gate silently loosened toward the open --
            # it fired at +13s for that reason alone. Mean absolute tick return
            # is a stable scale for the symbol regardless of how long we have
            # been watching.
            tick_vol = (sum(rr) / len(rr)) * 100.0
            if tick_vol > 0:
                drive_sigma = drive_pct / tick_vol
        if drive_sigma is None:
            reasons.append("warming_up")
        elif abs(drive_sigma) < K_SIGMA:
            reasons.append("drive_below_sigma")

        # ---- G2: participation rising against its OWN earlier pace ------
        surge = None
        if len(h) > VOL_LOOK * 2:
            v_now = h[-1]["vol"] - h[-1 - VOL_LOOK]["vol"]
            v_old = h[-1 - VOL_LOOK]["vol"] - h[-1 - 2 * VOL_LOOK]["vol"]
            if v_old > 0:
                surge = v_now / v_old
        if surge is not None and surge < SURGE_MIN:
            reasons.append("volume_not_surging")

        # ---- G3: clean path, not chop -----------------------------------
        if eff is None:
            reasons.append("no_path")
        elif eff < EFF_MIN:
            reasons.append("path_choppy")

        # ---- veto: both premiums richening is vol repricing --------------
        d_ce, d_pe = prem_delta.get(sym, (0.0, 0.0))
        uncertainty = (d_ce > 0 and d_pe > 0)
        if uncertainty:
            reasons.append("vol_repricing")

        passed = not reasons
        prev_streak = streak.get(sym, 0)
        streak[sym] = prev_streak + 1 if passed else 0
        locked = passed and streak[sym] >= max(min_confirm_scans, 1)
        if passed and not locked:
            reasons.append("awaiting_persistence")

        direction = _sign(drive_pct) if locked else 0

        # score is for display and slot ordering only; it gates nothing
        q = abs(drive_sigma) if drive_sigma is not None else 0.0

        out[sym] = {
            "symbol": sym, "spot": spot, "open": opn,
            "ret_pct": round(drive_pct, 3),
            "eff": round(eff, 3) if eff is not None else None,
            "drive_sigma": round(drive_sigma, 3) if drive_sigma is not None else None,
            "surge": round(surge, 3) if surge is not None else None,
            "prem_div": round(d_ce - d_pe, 3),
            "dv": float((flow.get(sym) or {}).get("dv") or 0),
            "nd": (flow.get(sym) or {}).get("nd"),
            "vol": float(sd.get("volume", 0) or 0),
            "uncertainty": uncertainty,
            "direction": direction,
            "streak": streak[sym],
            "locked": locked,
            "reasons": reasons,
            "q_score": round(q, 3),
        }

    return out
