"""
odc — Opening Drive Capture v6.

Market-open strategy on NSE single-stock options. Every symbol may be entered
at most once. There is no clock gate: a symbol fires the instant its gates
hold.

Version history
---------------
    v2  2026-08-05  cross-sectional percentile ranking of rate families
    v3  2026-08-06  ranking deleted; absolute per-symbol gates
    v4  2026-08-11  G0, the data-integrity gate on the opening print
    v5  2026-08-12  G4, the liquidity gate
    v6  2026-08-13  direction and selection move to the OPTION premiums

What changed, and why it had to
-------------------------------
v3-v5 selected on the stock: drive normalised by the symbol's own tick
volatility, path efficiency of the spot, and a volume surge. Measured over
three sessions of per-strike option data (150 symbol-days), none of it works:

    metric        correlation with the ATM option's forward move
    drive_sigma   r = +0.083     <- v3-v5's primary gate
    eff           r = +0.036     <- v3-v5's G3
    abs_drive     r = +0.161

drive_sigma >= 8 passed 134 of 150 symbol-days and produced exactly the
baseline hit rate: it was not a filter. Its deciles are flat above the bottom
bucket. Worse, the efficiency gate actively excluded the winners -- of the 12
biggest option movers on 2026-08-10, eleven had spot efficiency below 0.45 and
would have been rejected.

Direction was worse than useless. sign(drive) at +60s picked the better side on
25 of 50 symbols -- 50%, against a session where simply always buying calls
scored 80%. AUC 0.476.

Meanwhile the option premiums were saying something the spot was not:

    DRREDDY   spot -0.02%   CE +9.7%   PE -16.0%   ->  +12.3%
    KOTAKBANK spot -0.40%   CE -19.0%  PE +24.7%   ->  +10.1%
    APOLLOHOSP spot -0.47%  CE -17.4%  PE +26.4%   ->  +28.5%

A flat stock whose calls are being bid up while its puts bleed is the setup
worth buying, and no stock-side metric can see it. v6 therefore takes both
decisions from the premium paths:

    DIRECTION   the leg being bid up. Not sign(drive).
    SELECTION   how CLEANLY the two legs are diverging.

Cleanliness is path efficiency computed on the PREMIUM series -- |net| divided
by the distance travelled. 1.0 is a straight line; 0.2 is chop that happened to
end somewhere.

Honest calibration status
-------------------------
The pattern is real and visible. Its thresholds are NOT well established.
Swept across observation windows on the same three sessions:

    window  clean>=0.50    n    WR    medRet   >=10%
    +60s                   8   38%     -0.5%     25%
    +90s                   6   83%    +10.1%     50%
    +120s                  8   88%     +5.7%      0%
    +180s                  9   67%     +0.9%      0%
    +240s                  7   57%     +0.0%      0%

WR swinging 38 -> 83 -> 88 -> 67 -> 57 across adjacent windows on the same
setups is noise, not signal. Returns also decay as the window lengthens, which
says the move is largely over by the time the divergence is clean enough to
measure. The shipped cut is +90s / clean >= 0.40 (n=15, WR 67%, mean +5.9%,
33% reaching +10%, present on all three sessions) because it is the best cell
with a usable sample, NOT because 0.40 is a measured optimum.

This ships as a hypothesis with a live test attached, and the numbers above are
the yardstick to judge it against. Three sessions of option tape is the binding
constraint on everything here.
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


def _path_shape(series: List[Tuple[float, float]]) -> Optional[Dict[str, float]]:
    """net %, path efficiency and slope of one premium series.

    efficiency = |last - first| / total distance travelled. A straight climb
    scores 1.0; the same endpoints reached by thrashing score near 0. This is
    the whole point of v6 -- it is computed on the OPTION, where a stock that
    grinds sideways can still have its calls bid up in a straight line.
    """
    pts = [(t, p) for t, p in series if p and p > 0]
    if len(pts) < 6:
        return None
    first, last = pts[0][1], pts[-1][1]
    if first <= 0:
        return None
    dist, prev = 0.0, first
    for _, p in pts:
        dist += abs(p - prev)
        prev = p
    net = last - first
    span = pts[-1][0] - pts[0][0]
    return {
        "net_pct": net / first * 100.0,
        "eff": (abs(net) / dist) if dist > 0 else 0.0,
        "slope": ((net / first * 100.0) / (span / 60.0)) if span > 0 else 0.0,
    }


def compute_scan(stocks: Dict[str, Dict[str, Any]],
                 flow: Dict[str, Dict[str, Any]],
                 prem_delta: Dict[str, Tuple[float, float]],
                 tracker: dict,
                 min_confirm_scans: int,
                 cfg: Optional[Dict[str, Any]] = None) -> Dict[str, Dict[str, Any]]:
    """One observation scan. row["locked"] marks a symbol that passes every gate.

    stocks : {sym: {ltp, open, prev_close, volume, vwap, ltt}}
    flow   : {sym: {..., ce_ltp, pe_ltp, ce_spread, pe_spread}}
             ce_ltp / pe_ltp are the ATM premiums; the strategy accumulates
             their paths itself, because the SHAPE is the signal and a caller
             passing only a delta throws that away.
    cfg    : entry block; market_open_epoch is injected by the caller
    """
    cfg = cfg or {}
    NEED_OPEN = bool(cfg.get("require_real_open", True))
    MO_EPOCH = float(cfg.get("market_open_epoch", 0.0) or 0.0)
    SPREAD_MAX = cfg.get("max_option_spread_pct", 2.0)
    SPREAD_MAX = float(SPREAD_MAX) if SPREAD_MAX is not None else None
    CLEAN_MIN = float(cfg.get("clean_min", 0.40))
    DIVERGE_MIN = float(cfg.get("divergence_min_pct", 8.0))
    SLOPE_MIN = float(cfg.get("lead_slope_min_pct_min", 3.0))
    OBS_MIN = float(cfg.get("observation_seconds", 90.0))
    MIN_PTS = int(cfg.get("min_premium_points", 6))
    PREM_MIN = float(cfg.get("min_premium", 5.0))

    path = tracker.setdefault("path", {})
    prev_p = tracker.setdefault("prev_ltp", {})
    streak = tracker.setdefault("streak", {})
    prem_hist = tracker.setdefault("prem_hist", {})
    t_now = float(cfg.get("now_epoch", 0.0) or 0.0)

    out: Dict[str, Dict[str, Any]] = {}

    for sym, sd in stocks.items():
        spot = float(sd.get("ltp", 0) or 0)
        opn = float(sd.get("open", 0) or 0) or spot
        if spot <= 0 or opn <= 0:
            continue

        fr = flow.get(sym) or {}

        # ---- G0: has this symbol actually opened? -----------------------
        # Checked before anything is accumulated. A symbol whose open is still
        # the previous close would otherwise poison its own premium history
        # with pre-open quotes, and that history persists.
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
                "ce_net": None, "pe_net": None, "clean": None, "lead_slope": None,
                "divergence": None, "opt_spread": None, "opposed": False,
                "direction": 0, "streak": 0, "locked": False,
                "reasons": [open_reason], "q_score": 0.0, "opened": False,
            }
            continue

        # ---- accumulate the premium paths -------------------------------
        ce_ltp, pe_ltp = fr.get("ce_ltp"), fr.get("pe_ltp")
        try:
            ce_ltp = float(ce_ltp) if ce_ltp else None
            pe_ltp = float(pe_ltp) if pe_ltp else None
        except (TypeError, ValueError):
            ce_ltp = pe_ltp = None
        hist = prem_hist.setdefault(sym, [])
        if ce_ltp and pe_ltp:
            hist.append((t_now, ce_ltp, pe_ltp))
            if len(hist) > 1200:
                del hist[0]

        # spot drive is still reported -- it is useful context on the screener
        # and it is what the exit uses -- but v6 gates on none of it.
        p = prev_p.get(sym)
        if p is None:
            p = opn
        path[sym] = path.get(sym, 0.0) + abs(spot - p)
        prev_p[sym] = spot
        drive_pct = (spot - opn) / opn * 100.0

        reasons: List[str] = []
        ce_sh = _path_shape([(t, c) for t, c, _ in hist])
        pe_sh = _path_shape([(t, p_) for t, _, p_ in hist])

        span = (hist[-1][0] - hist[0][0]) if len(hist) >= 2 else 0.0
        if len(hist) < MIN_PTS or span < OBS_MIN:
            reasons.append("warming_up")
            ce_sh = pe_sh = None

        clean = lead_slope = divergence = None
        side = 0
        if ce_sh and pe_sh:
            # ---- G1: the two legs must be OPPOSED ----------------------
            # Both rising is volatility repricing and both falling is theta.
            # Neither is direction, and both are common enough to matter.
            opposed = (ce_sh["net_pct"] > 0) != (pe_sh["net_pct"] > 0)
            if not opposed:
                reasons.append("not_opposed")
            side = 1 if ce_sh["net_pct"] >= pe_sh["net_pct"] else -1
            lead = ce_sh if side > 0 else pe_sh

            # ---- G2: both legs must be moving CLEANLY ------------------
            clean = min(ce_sh["eff"], pe_sh["eff"])
            if clean < CLEAN_MIN:
                reasons.append("not_clean")

            # ---- G3: the divergence has to be big enough to matter -----
            divergence = ce_sh["net_pct"] - pe_sh["net_pct"]
            if abs(divergence) < DIVERGE_MIN:
                reasons.append("divergence_small")

            # ---- G4: the leg being bought must be moving ---------------
            lead_slope = lead["slope"]
            if abs(lead_slope) < SLOPE_MIN:
                reasons.append("too_slow")
        else:
            opposed = False
            if "warming_up" not in reasons:
                reasons.append("no_premium_path")

        # ---- G5: the option we would buy has to be tradeable ------------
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

        # ---- G6: never buy a near-worthless option ----------------------
        # A 2.74 premium was bought live on 2026-08-12; one 0.05 tick is 1.8%
        # of it, so the position is quantised into noise before it starts.
        lead_px = ce_ltp if side > 0 else pe_ltp
        if PREM_MIN > 0 and side != 0:
            if not lead_px:
                reasons.append("no_premium")
            elif lead_px < PREM_MIN:
                reasons.append("premium_too_small")

        passed = not reasons
        prev_streak = streak.get(sym, 0)
        streak[sym] = prev_streak + 1 if passed else 0
        locked = passed and streak[sym] >= max(min_confirm_scans, 1)
        if passed and not locked:
            reasons.append("awaiting_persistence")

        direction = side if locked else 0

        # ordering only; gates nothing. Cleanliness x divergence is the shape
        # being bought, discounted by what the quote costs to cross.
        q = 0.0
        if clean is not None and divergence is not None:
            q = clean * abs(divergence)
            if opt_spread:
                q = q / (1.0 + opt_spread)

        out[sym] = {
            "symbol": sym, "spot": spot, "open": opn,
            "ret_pct": round(drive_pct, 3),
            "ce_net": round(ce_sh["net_pct"], 2) if ce_sh else None,
            "pe_net": round(pe_sh["net_pct"], 2) if pe_sh else None,
            "ce_eff": round(ce_sh["eff"], 3) if ce_sh else None,
            "pe_eff": round(pe_sh["eff"], 3) if pe_sh else None,
            "clean": round(clean, 3) if clean is not None else None,
            "divergence": round(divergence, 2) if divergence is not None else None,
            "lead_slope": round(lead_slope, 2) if lead_slope is not None else None,
            "opposed": opposed,
            "opt_spread": round(opt_spread, 3) if opt_spread is not None else None,
            "prem": round(lead_px, 2) if lead_px else None,
            "obs_seconds": round(span, 1),
            "dv": float(fr.get("dv") or 0),
            "vol": float(sd.get("volume", 0) or 0),
            "direction": direction,
            "streak": streak[sym],
            "locked": locked,
            "reasons": reasons,
            "q_score": round(q, 3),
            "opened": True,
        }

    return out
