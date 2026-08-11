"""
odc — Opening Drive Capture v5.

Market-open strategy. Every symbol may be entered at most once. There is no
clock gate: a symbol fires the instant its own gates hold.

Version history
---------------
    v2  2026-08-05  cross-sectional percentile ranking of rate families
    v3  2026-08-06  ranking deleted; absolute per-symbol gates
    v4  2026-08-11  G0, the data-integrity gate on the opening print
    v5  2026-08-12  G4, the liquidity gate

What v5 adds, and what the search for more direction signal actually found
--------------------------------------------------------------------------
A full battery was run over four recorded sessions -- 08-06, 08-07, 08-10,
08-11 -- with per-strike option data on the last two. Scoring separated the two
decisions ODC makes, because a metric can be good at one and useless at the
other:

    MAGNITUDE  is this symbol worth trading?   AUC of |metric| on top movers
    DIRECTION  which side?                     AUC of metric on CE-better
                                               vs PE-better -- base-rate
                                               invariant, which matters because
                                               08-10 was 76-80% CE-better and
                                               08-11 was 34-42%

Exactly one thing survived on both option sessions:

    ATM option relative spread, INVERTED
        magnitude AUC   0.30 / 0.24 at +30s
                        0.33 / 0.30 at +45s

Tight spreads mark the symbols that move. That is also mechanically true rather
than merely fitted: the spread is a certain cost paid on entry, so a 3% spread
starts the trade 3% down, and it was already the cause of 7 of 8 signals being
rejected on 2026-08-07.

NOTHING survived for direction:

    O_prem_div      0.41 / 0.35 / 0.31   vs   0.65 / 0.68 / 0.82   FLIPS
    O_ret_tilt      flips
    O_iv_skew       flips
    S_accel         flips
    O_oi_tilt       scores 0.59-0.73 both days, but the OI CHANGE scores
                    0.55/0.46, 0.51/0.36 -- useless. The per-symbol tilt
                    correlates r=0.636 across sessions and keeps the same sign
                    on 78% of symbols, so the level is a STATIC structural bias,
                    not a read on today. Rejected.

Price drive itself, which is what this strategy keys direction on, held on
three sessions and inverted on the fourth:

    S_drive direction accuracy   08-06 52%   08-07 64%   08-10 40%   08-11 61%

08-10 was a reverting open and every metric inverted with it. No session-level
detector for that is proposed here, because four sessions cannot establish one
and a fitted regime flag is the most dangerous kind of overfit.

The conclusion drawn is therefore deliberately modest: direction cannot be
improved with the evidence available, so v5 improves SELECTION and COST, and
leaves the residual risk to the exit.
"""

from typing import Any, Dict, List, Optional, Tuple


def _sign(v: Optional[float]) -> int:
    if v is None:
        return 0
    return 1 if v > 0 else (-1 if v < 0 else 0)


def _epoch_seconds(ltt: Any) -> Optional[float]:
    """Feed last-trade-time -> epoch seconds.

    Upstox sends milliseconds and the state layer stores it as a string that is
    empty until the first tick. Anything unparseable is None, never 0: a zero
    would compare as 1970 and silently pass the staleness test.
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
    flow       : {sym: {dv, nd, fr, ce_buy, ce_sell, pe_buy, pe_sell,
                        ce_spread, pe_spread}}  spreads are RELATIVE, in %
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
    SPREAD_MAX = cfg.get("max_option_spread_pct", 2.0)
    SPREAD_MAX = float(SPREAD_MAX) if SPREAD_MAX is not None else None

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

        fr = flow.get(sym) or {}

        # ---- G0: has this symbol actually opened? -----------------------
        # Checked before anything is accumulated, and the accumulators are left
        # untouched while it fails: a symbol whose open is still the previous
        # close would otherwise poison its own path length and realised-vol
        # history with pre-open drift, and those persist after the real open.
        opened, open_reason = True, None
        if NEED_OPEN:
            lt = _epoch_seconds(sd.get("ltt"))
            pc = float(sd.get("prev_close", 0) or 0)
            if lt is not None and MO_EPOCH > 0:
                if lt < MO_EPOCH:
                    opened, open_reason = False, "no_opening_trade"
            elif pc > 0 and abs(opn - pc) < 1e-9:
                opened, open_reason = False, "open_equals_prev_close"

        if not opened:
            streak[sym] = 0
            out[sym] = {
                "symbol": sym, "spot": spot, "open": opn, "ret_pct": None,
                "eff": None, "drive_sigma": None, "surge": None,
                "opt_spread": None, "prem_div": 0.0,
                "dv": float(fr.get("dv") or 0), "nd": fr.get("nd"),
                "vol": float(sd.get("volume", 0) or 0), "uncertainty": False,
                "direction": 0, "streak": 0, "locked": False,
                "reasons": [open_reason], "q_score": 0.0, "opened": False,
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
        side = _sign(drive_pct)

        reasons: List[str] = []

        # ---- G1: drive in the symbol's OWN realised-vol units -----------
        # A 0.8% move is unremarkable for one name and extreme for another.
        # Dividing by the symbol's own realised volatility makes one cut fair
        # across all 50 without any cross-sectional rank.
        rr = [x for x in (rets.get(sym) or []) if x]
        drive_sigma = None
        if len(rr) >= MIN_SAMPLES:
            # NOT scaled by sqrt(n): an earlier version multiplied by
            # sqrt(len(rr)), so the denominator grew as the session went on and
            # the gate silently loosened toward the open.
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

        # ---- G4: the option we would buy has to be tradeable ------------
        # Relative spread on the side the drive points at. Both a selection
        # signal (tight spreads marked the movers on both recorded option
        # sessions, AUC 0.24-0.33 inverted) and a hard cost: this much is
        # given up the moment the position opens.
        opt_spread = fr.get("ce_spread") if side > 0 else fr.get("pe_spread")
        try:
            opt_spread = float(opt_spread) if opt_spread is not None else None
        except (TypeError, ValueError):
            opt_spread = None
        if SPREAD_MAX is not None and side != 0:
            if opt_spread is None:
                reasons.append("no_quote")
            elif opt_spread > SPREAD_MAX:
                reasons.append("spread_too_wide")

        # ---- veto: both premiums richening is vol repricing --------------
        # Kept as an uncertainty test, not a direction read. The SIGNED premium
        # divergence flips between sessions (AUC 0.31 vs 0.82) and is not used
        # anywhere in this strategy.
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

        direction = side if locked else 0

        # score orders locked candidates into the free slots; it gates nothing.
        # Tighter quotes break ties, since spread is the one measured selector.
        q = abs(drive_sigma) if drive_sigma is not None else 0.0
        if opt_spread is not None and opt_spread > 0:
            q = q / (1.0 + opt_spread)

        out[sym] = {
            "symbol": sym, "spot": spot, "open": opn,
            "ret_pct": round(drive_pct, 3),
            "eff": round(eff, 3) if eff is not None else None,
            "drive_sigma": round(drive_sigma, 3) if drive_sigma is not None else None,
            "surge": round(surge, 3) if surge is not None else None,
            "opt_spread": round(opt_spread, 3) if opt_spread is not None else None,
            "prem_div": round(d_ce - d_pe, 3),
            "dv": float(fr.get("dv") or 0),
            "nd": fr.get("nd"),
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
