"""
odc — Opening Drive Capture v4.

Market-open strategy. Every symbol may be entered at most once. There is no
clock gate: a symbol fires the instant its own gates hold, whether that is
eight seconds after the open or ninety.

What changed in v4, and why
---------------------------
v3 replaced v2's cross-sectional ranking with absolute per-symbol gates, and
that part stands. What v3 did not check is whether the numbers it was gating
on referred to today at all.

Every quantity in this strategy is built from (spot - open). When a symbol's
opening trade has not printed yet, the feed does not leave `open` empty -- it
leaves it sitting at the previous close. The value is present, plausible, and
wrong, and the strategy has no way to tell. Drive is then measured from
yesterday's close, so ordinary overnight drift reads as opening momentum.

Measured on the recorded tapes:

    2026-08-07    8 of 50 symbols never got an open distinct from prev_close
                  in the first 300 seconds
    2026-08-10   18 of 50 symbols

On 2026-08-10 that is 36% of the universe trading on a fabricated baseline,
and those symbols produced the session's worst entries:

    symbol       side  gap      fwd MFE   fwd MAE
    TMPV         PE    0.00%     +0.00%    -1.86%
    ASIANPAINT   PE    0.00%     +0.00%    -0.55%
    SUNPHARMA    PE    0.21%     +0.00%    -0.57%
    MAXHEALTH    PE   -0.05%     +0.00%    -0.69%

A forward excursion of exactly +0.00% is not a market outcome. It is what a
symbol that is barely ticking looks like, and it is also why the damage lands
almost entirely on the put side: with `open` pinned to the previous close,
any drift below that close reads as a down-drive.

Pooled across the three recorded sessions before this gate:

    CE   n=16   mean MFE +0.714%   mean MAE -0.134%   ratio 5.34
    PE   n=14   mean MFE +0.264%   mean MAE -0.592%   ratio 0.45

That asymmetry held in all three sessions, which is exactly how a signed rule
fitted to three days would look -- so it is NOT encoded as "prefer calls".
The mechanism above explains the asymmetry without assuming direction, and
G0 removes the cause rather than the symptom.

Gate order
----------
    G0  the symbol has actually opened          (v4)
    G1  drive in the symbol's own vol units
    G2  participation rising against its own earlier pace
    G3  clean path, not chop
    veto  both premiums richening = vol repricing

Calibration basis for G1-G3 is unchanged from v3: swept over the 2026-08-06
open, sigma>=8, eff>=0.45, surge>=1.5. Those numbers are fitted in-sample and
the honest out-of-sample expectation is lower. G0 is not fitted to anything --
it is a data-integrity precondition, and it would be correct even if it cost
performance.
"""

from typing import Any, Dict, List, Optional, Tuple


def _sign(v: Optional[float]) -> int:
    if v is None:
        return 0
    return 1 if v > 0 else (-1 if v < 0 else 0)


def _epoch_seconds(ltt: Any) -> Optional[float]:
    """Feed last-trade-time -> epoch seconds.

    Upstox sends milliseconds, and the state layer stores it as a string that
    is empty until the first tick. Anything unparseable is None, never 0: a
    zero would compare as 1970 and silently pass a staleness test.
    """
    try:
        v = float(ltt)
    except (TypeError, ValueError):
        return None
    if v <= 0:
        return None
    return v / 1000.0 if v > 1e11 else v


def compute_scan(stocks: Dict[str, Dict[str, Any]],
                 flow: Dict[str, Dict[str, Any]],
                 prem_delta: Dict[str, Tuple[float, float]],
                 tracker: dict,
                 min_confirm_scans: int,
                 cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    """One observation scan. row["locked"] marks a symbol that passes every gate.

    stocks     : {sym: {ltp, open, prev_close, volume, vwap, ltt}}
    flow       : {sym: {dv, nd, fr, ce_buy, ce_sell, pe_buy, pe_sell}}
    prem_delta : {sym: (d_ce, d_pe)} premium change per side, fresh legs only
    tracker    : mutated; holds per-symbol history
    cfg        : entry block; market_open_epoch is injected by the caller
    """
    cfg = cfg or {}
    K_SIGMA = float(cfg.get("drive_sigma_min", 8.0))
    EFF_MIN = float(cfg.get("efficiency_min", 0.45))
    SURGE_MIN = float(cfg.get("volume_surge_min", 1.5))
    VOL_LOOK = int(cfg.get("surge_lookback_scans", 10))
    MIN_SAMPLES = int(cfg.get("min_samples", 10))
    NEED_OPEN = bool(cfg.get("require_real_open", True))
    MO_EPOCH = float(cfg.get("market_open_epoch", 0.0) or 0.0)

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

        # ---- G0: has this symbol actually opened? -----------------------
        # Checked before anything is accumulated, and the accumulators are
        # left untouched while it fails: a symbol whose open is still the
        # previous close would otherwise poison its own path length and
        # realised-vol history with pre-open drift, and those persist after
        # the real open arrives.
        opened, open_reason = True, None
        if NEED_OPEN:
            lt = _epoch_seconds(sd.get("ltt"))
            pc = float(sd.get("prev_close", 0) or 0)
            if lt is not None and MO_EPOCH > 0:
                if lt < MO_EPOCH:
                    opened, open_reason = False, "no_opening_trade"
            elif pc > 0 and abs(opn - pc) < 1e-9:
                # no usable ltt: fall back to the weaker test rather than
                # trading blind. A genuine flat open is rejected too, which
                # costs one candidate and is the right side to err on.
                opened, open_reason = False, "open_equals_prev_close"

        if not opened:
            streak[sym] = 0
            out[sym] = {
                "symbol": sym, "spot": spot, "open": opn, "ret_pct": None,
                "eff": None, "drive_sigma": None, "surge": None,
                "prem_div": 0.0, "dv": float((flow.get(sym) or {}).get("dv") or 0),
                "nd": (flow.get(sym) or {}).get("nd"),
                "vol": float(sd.get("volume", 0) or 0),
                "uncertainty": False, "direction": 0, "streak": 0,
                "locked": False, "reasons": [open_reason], "q_score": 0.0,
                "opened": False,
            }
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
            "opened": True,
        }

    return out
