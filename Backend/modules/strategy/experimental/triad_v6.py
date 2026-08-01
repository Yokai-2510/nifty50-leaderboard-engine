"""
triad — Pullback Continuation (S5).

Buys options on a stock already in an established directional leg, at the
moment that leg RESUMES after a healthy pause.

Rationale: an ATM option returns ~10% for a 1% underlying move, so a stock
travelling 3% offers several sufficient entries. Entering late with
confirmation therefore beats entering early on prediction — the leverage
already supplies the return from the remaining move, while precision is what
protects against the ~2.5% round-trip cost.

Selection is a PERCENTILE RANK of a composite score over four independent
signal families (see scoring.py), never a chain of mandatory conditions:
each additional AND multiplies the surviving population down and selects
whoever satisfied every gate at once, which is close to uncorrelated with the
size of the subsequent move.

    NEUTRAL --score high, sustained--> TRENDING
    TRENDING --retrace 0.2-0.6 of leg ON DECLINING VOLUME--> PULLBACK
    PULLBACK --price resumes + volume returns--> RESUMPTION --> ENTER
    any --invalidated--> NEUTRAL

The declining-volume condition is the heart of the entry: a retracement on
falling volume is profit-taking into thin opposition, whereas one on rising
volume is genuine opposing supply and frequently marks a reversal rather than
a pause. It is measured as MEDIANS over the pullback versus over the leg, not
point-in-time rates, because a single large print can otherwise flip it.

score_universe() is pure over plain dicts so the whole selection and state
layer is unit-testable without a running engine.
"""

import time
from collections import deque
from typing import Any, Dict, List, Optional

try:
    from strategy import scoring as sc
except ImportError:                      # direct/unit-test import
    import scoring as sc                 # noqa: F401  (see experimental/README)


NEUTRAL, TRENDING, PULLBACK, RESUMPTION = "NEUTRAL", "TRENDING", "PULLBACK", "RESUMPTION"

# History depth: 15-minute ATR needs 900 one-second samples; keep a little more.
_MAX_HIST = 960


# ------------------------------------------------------------------ defaults

DEFAULTS = {
    "window_scans":            60,     # W - rolling window for all metrics
    "trend_score_pct":         0.80,   # score percentile to qualify TRENDING
    "trend_sustain_scans":     3,      # scans the score must hold that level
    "entry_score_pct":         0.75,   # absolute score floor at entry
    "top_k":                   3,      # cross-sectional rank required
    "retrace_min":             0.20,   # fraction of leg - shallower is noise
    "retrace_max":             0.60,   # deeper means the leg is broken
    "pullback_vol_ratio":      0.80,   # median(pb vol) < this x median(leg vol)
    "resume_part_min":         1.00,   # participation must return on resumption
    "pullback_max_scans":      300,    # a pause that never resumes is not a pause
    "trend_stall_scans":       180,    # no new extreme and no pullback = fizzled
    "episode_release_pct":     0.50,   # score below this releases the episode
    "episode_release_scans":   3,
    "veto_pct":                0.10,   # option families this low actively oppose
    "book_max_spread_pct":     5.0,    # beyond this the quoted book is noise
    # cost gate / target move
    "cost_multiple":           3.0,
    "charges_pct":             0.40,
    "slippage_pct":            0.10,
    "atr_multiple":            2.0,
    "leg_fraction":            0.50,
    "target_floor_pct":        0.50,
    "strike_max_spread_pct":   5.0,
    # breakout concession
    "breakout_enabled":        True,
    "breakout_top_k":          2,
    # A leg that "never pulls back" must mean minutes of sustained
    # leadership, not seconds. At 5 (a ~1s cadence) the breakout armed
    # before any pullback could form and pre-empted every resumption.
    "breakout_scans":          120,
    "breakout_min_eff":        0.70,
}


def cfg_get(cfg: dict, key: str):
    v = (cfg or {}).get(key)
    return DEFAULTS[key] if v is None else v


# ------------------------------------------------------------- per-symbol hist

def _hist(tracker: dict, sym: str) -> dict:
    h = tracker.setdefault("hist", {})
    if sym not in h:
        h[sym] = {
            "spots": deque(maxlen=_MAX_HIST),
            "vols":  deque(maxlen=_MAX_HIST),
            "ts":    deque(maxlen=_MAX_HIST),
            "atr_fast": [],      # |1-min returns|
            "atr_leg":  [],      # |15-min returns|
            "last_atr_sample": 0.0,
        }
    return h[sym]


def _sm(tracker: dict, sym: str) -> dict:
    s = tracker.setdefault("sm", {})
    if sym not in s:
        s[sym] = {
            "state": NEUTRAL, "dir": 0,
            "leg_origin": None, "leg_extreme": None,
            "pb_extreme": None,
            "leg_vol": [], "pb_vol": [],
            "sustain": 0, "release": 0,
            "episode": False, "trend_scans": 0,
        }
    return s[sym]


def _push_history(h: dict, ts: float, spot: float, vol: Optional[float]) -> None:
    h["spots"].append(spot)
    h["vols"].append(float(vol) if vol is not None else 0.0)
    h["ts"].append(ts)
    # Sample ATR inputs once per ~60s so the medians are over independent
    # observations rather than 60 overlapping ones.
    if ts - h["last_atr_sample"] >= 60.0:
        h["last_atr_sample"] = ts
        sp = h["spots"]
        if len(sp) > 60 and sp[-61] > 0:
            h["atr_fast"].append(abs(sp[-1] / sp[-61] - 1.0) * 100.0)
            if len(h["atr_fast"]) > 400:
                del h["atr_fast"][0]
        if len(sp) > 900 and sp[-901] > 0:
            h["atr_leg"].append(abs(sp[-1] / sp[-901] - 1.0) * 100.0)
            if len(h["atr_leg"]) > 400:
                del h["atr_leg"][0]


_MIN_ATR_SAMPLES = 5


def _atrs(h: dict) -> Dict[str, Optional[float]]:
    """ATR as a PERCENT of price. None when not yet estimable.

    Requires several independent samples before reporting anything. A "median"
    over one or two observations is not a volatility estimate, it IS the recent
    return — so normalising a move by it yields ~1 for every stock and destroys
    the cross-sectional ranking it was meant to make fair. Until then callers
    fall back to scoring.realized_vol_pct, which is a genuine dispersion
    measure from the third tick onward.
    """
    fast = (sc.median(h["atr_fast"])
            if len(h["atr_fast"]) >= _MIN_ATR_SAMPLES else None)
    leg = (sc.median(h["atr_leg"])
           if len(h["atr_leg"]) >= _MIN_ATR_SAMPLES else None)
    if leg is None and fast is not None:
        # 15-min vol scales roughly with sqrt(time) from 1-min vol
        leg = fast * (15.0 ** 0.5)
    return {"fast": fast, "leg": leg}


# --------------------------------------------------------------- state machine

def update_state(smx: dict, spot: float, score_pct: Optional[float],
                 part: Optional[float], dir_now: int, cfg: dict) -> dict:
    """Advance one symbol's state machine. Pure: mutates and returns `smx`.

    `score_pct` is the symbol's cross-sectional percentile this scan.
    `part` is participation (volume rate / own session median).
    """
    W_trend = int(cfg_get(cfg, "trend_sustain_scans"))
    hi_pct = float(cfg_get(cfg, "trend_score_pct"))
    lo_pct = float(cfg_get(cfg, "episode_release_pct"))
    rel_n = int(cfg_get(cfg, "episode_release_scans"))
    r_min = float(cfg_get(cfg, "retrace_min"))
    r_max = float(cfg_get(cfg, "retrace_max"))
    vol_ratio = float(cfg_get(cfg, "pullback_vol_ratio"))
    resume_part = float(cfg_get(cfg, "resume_part_min"))
    pb_max = int(cfg_get(cfg, "pullback_max_scans"))
    stall = int(cfg_get(cfg, "trend_stall_scans"))

    smx["entry_ready"] = False
    smx["breakout_ready"] = False
    sp = score_pct if score_pct is not None else 0.0

    # ---- episode release (hysteresis): a symbol that has traded cannot
    # re-fire until its score has genuinely cooled. Without this a ranked
    # system re-enters the same move repeatedly, compounding one wrong read.
    if smx["episode"]:
        smx["release"] = smx["release"] + 1 if sp < lo_pct else 0
        if smx["release"] >= rel_n:
            smx["episode"] = False
            smx["release"] = 0
            smx["state"] = NEUTRAL
        return smx

    st = smx["state"]

    # ---- NEUTRAL -> TRENDING
    if st == NEUTRAL:
        if sp >= hi_pct and dir_now != 0:
            if smx["dir"] == dir_now:
                smx["sustain"] += 1
            else:
                smx["dir"] = dir_now
                smx["sustain"] = 1
            if smx["sustain"] >= W_trend:
                smx["state"] = TRENDING
                smx["leg_origin"] = spot
                smx["leg_extreme"] = spot
                smx["leg_vol"] = []
                smx["trend_scans"] = 0
        else:
            smx["sustain"] = 0
        return smx

    d = smx["dir"] or 1

    # A state can be entered with its anchors unset: an engine restart, a
    # config reload, or a tracker reset mid-session. Adopt the current price
    # instead of raising — an exception here aborts the scan for all 50
    # symbols, not just this one.
    if smx.get("leg_origin") is None:
        smx["leg_origin"] = spot
    if smx.get("leg_extreme") is None:
        smx["leg_extreme"] = spot
    if smx.get("pb_extreme") is None:
        smx["pb_extreme"] = spot
    smx.setdefault("leg_vol", [])
    smx.setdefault("pb_vol", [])
    smx.setdefault("trend_scans", 0)

    # ---- TRENDING: extend the leg, collect its volume profile
    if st == TRENDING:
        smx["trend_scans"] += 1
        if (spot - smx["leg_extreme"]) * d > 0:
            smx["leg_extreme"] = spot
            smx["since_extreme"] = 0
        else:
            smx["since_extreme"] = smx.get("since_extreme", 0) + 1
        if part is not None:
            smx["leg_vol"].append(part)
            if len(smx["leg_vol"]) > 600:
                del smx["leg_vol"][0]

        leg = (smx["leg_extreme"] - smx["leg_origin"]) * d
        if leg > 0:
            retr = (smx["leg_extreme"] - spot) * d / leg
            if retr > r_max:
                smx["state"] = NEUTRAL          # leg broken
                smx["sustain"] = 0
                return smx
            # A leg that neither extends nor retraces enough to be a pullback
            # has fizzled. Judged on GEOMETRY and time, never on the score.
            #
            # A score floor here does not work, and the failure is total rather
            # than partial: a leg entering a pullback always passes through this
            # zone, and its score is ALREADY depressed on the very first scan of
            # the retrace (the trailing-window return flips negative before the
            # retrace is anywhere near retrace_min). So the guard fired on scan
            # one of every pullback, sent the leader to NEUTRAL, and the
            # PULLBACK state — and with it the entire resumption entry — was
            # unreachable. Measured: 0 RESUME entries in a 200-scan run.
            if retr >= r_min:
                smx["state"] = PULLBACK
                smx["pb_extreme"] = spot
                smx["pb_vol"] = []
                smx["pb_scans"] = 0
                return smx
            if stall > 0 and smx.get("since_extreme", 0) > stall:
                smx["state"] = NEUTRAL
                smx["sustain"] = 0
                return smx

        # Breakout concession: a leg that never pulls back but keeps leading.
        if (cfg_get(cfg, "breakout_enabled")
                and smx["trend_scans"] >= int(cfg_get(cfg, "breakout_scans"))):
            smx["breakout_ready"] = True
        return smx

    # ---- PULLBACK: track its extreme and volume, wait for resumption
    if st == PULLBACK:
        if part is not None:
            smx["pb_vol"].append(part)
            if len(smx["pb_vol"]) > 600:
                del smx["pb_vol"][0]
        if (spot - smx["pb_extreme"]) * d < 0:
            smx["pb_extreme"] = spot

        leg = (smx["leg_extreme"] - smx["leg_origin"]) * d
        if leg <= 0:
            smx["state"] = NEUTRAL
            return smx
        retr = (smx["leg_extreme"] - spot) * d / leg
        # Geometry only — see the note in TRENDING. A score floor here is
        # self-defeating: the score is depressed precisely because the stock is
        # pulling back, which is the state's entire premise.
        if retr > r_max:
            smx["state"] = NEUTRAL              # pullback became a reversal
            smx["sustain"] = 0
            return smx
        # A pause that never resumes is not a pause. Bound the wait so a symbol
        # cannot occupy PULLBACK for the rest of the session.
        smx["pb_scans"] = smx.get("pb_scans", 0) + 1
        if pb_max > 0 and smx["pb_scans"] > pb_max:
            smx["state"] = NEUTRAL
            smx["sustain"] = 0
            return smx

        # Resumption: price turning back up AND participation returning AND the
        # pullback happened on genuinely lighter volume than the leg.
        med_leg = sc.median(smx["leg_vol"])
        med_pb = sc.median(smx["pb_vol"])
        vol_ok = (med_leg is not None and med_pb is not None
                  and med_pb < vol_ratio * med_leg)
        smx["pb_vol_ok"] = vol_ok
        resumed = (spot - smx["pb_extreme"]) * d > 0
        part_ok = part is not None and part >= resume_part
        if resumed and part_ok and vol_ok:
            smx["state"] = RESUMPTION
            smx["entry_ready"] = True
        return smx

    # ---- RESUMPTION: one shot. Consumed by the processor, then the leg is
    # tracked again. No score test here either — the score is still recovering
    # from the pullback on the scan immediately after a resumption, so a floor
    # would discard the leg right after confirming it. TRENDING's geometry
    # handles invalidation from here.
    if st == RESUMPTION:
        smx["state"] = TRENDING
        smx["since_extreme"] = 0
        return smx

    return smx


def leg_strength(smx: dict, spot: float, vol_norm: Optional[float]) -> Optional[float]:
    """Volatility-normalised size of the CURRENT leg, origin -> extreme.

    Deliberately independent of where price sits WITHIN the leg. This is what
    F1's "leg size" has to be for a pullback strategy: the trailing-window
    return turns negative during a healthy pullback, so ranking on it collapsed
    the leader's rank at exactly the moment it became a candidate. Measured
    end-to-end, using the trailing return here cut resumption entries from 3 to
    1 with the breakout path off, and from 2 to 0 with it on.

    Returns None when there is no leg or no volatility estimate yet — unknown,
    not zero.
    """
    lo, le = smx.get("leg_origin"), smx.get("leg_extreme")
    if not lo or not le or not spot or spot <= 0 or not vol_norm:
        return None
    return abs(float(le) - float(lo)) / spot * 100.0 / vol_norm


def direction_veto(F3: Optional[float], F4: Optional[float], cfg: dict) -> str:
    """Block a trade only when the option market ACTIVELY contradicts it.

    Neutral or missing option data is permitted. The previous design required
    unanimity, which treated absence of information as disagreement and made
    roughly half the universe untradeable — the single largest cause of missed
    coverage. Here a family only vetoes when it is present AND in the bottom
    decile of the field, i.e. when it is making a statement rather than
    failing to make one.
    """
    lim = float(cfg_get(cfg, "veto_pct"))
    if F3 is not None and F3 <= lim:
        return "BOOK_CONTRADICTS"
    if F4 is not None and F4 <= lim:
        return "OPTIONS_CONTRADICT"
    return ""


def target_move(row: dict, cfg: dict) -> Optional[float]:
    """Absolute underlying move the trade is sized against.

    See scoring.target_move_abs for why this must be the LEG the strategy
    intends to capture and not one unit of short-horizon ATR.
    """
    spot = float(row.get("spot") or 0)
    leg_pct = None
    lo, le = row.get("leg_origin"), row.get("leg_extreme")
    if spot > 0 and lo and le:
        leg_pct = abs(float(le) - float(lo)) / spot * 100.0
    return sc.target_move_abs(spot, row.get("atr_leg"), leg_pct,
                              float(cfg_get(cfg, "atr_multiple")),
                              float(cfg_get(cfg, "leg_fraction")),
                              float(cfg_get(cfg, "target_floor_pct")))


def cost_ok(row: dict, cfg: dict) -> tuple:
    """Cost gate on the best available strike. (ok, reason, strike_row).

    A trade must be able to pay its own round trip. This is the only thing
    standing between the strategy and a day of technically-correct signals
    that each lose the spread.
    """
    move = target_move(row, cfg)
    if not move:
        return False, "NO_TARGET_MOVE", None
    d = row.get("dir") or 0
    if d == 0:
        return False, "NO_DIRECTION", None
    legs = row.get("ce") if d > 0 else row.get("pe")
    spot = float(row.get("spot") or 0)
    side = "CE" if (row.get("dir") or 0) > 0 else "PE"
    cands = []
    for l in (legs or []):
        prem = float(l.get("ltp") or 0)
        if prem <= 0:
            continue
        c = dict(l)
        c["premium"] = prem
        # The feed's delta when present; a moneyness estimate otherwise. Without
        # the fallback, a feed that omits greeks makes every strike unselectable
        # and the strategy trades nothing all session with no error anywhere.
        if not c.get("delta"):
            c["delta"] = sc.estimate_delta(spot, c.get("strike"), side)
            c["delta_estimated"] = True
        if c.get("gamma") is None:
            c["gamma"] = 0.0
        cands.append(c)
    if not cands:
        return False, "NO_STRIKES", None
    best = sc.select_strike(cands, move,
                            float(cfg_get(cfg, "charges_pct")),
                            float(cfg_get(cfg, "slippage_pct")),
                            float(cfg_get(cfg, "strike_max_spread_pct")),
                            None, 0)
    if best is None:
        return False, "NO_LIQUID_STRIKE", None
    ok, why = sc.cost_gate(best["expected_return_pct"], best["rt_cost_pct"],
                           float(cfg_get(cfg, "cost_multiple")))
    return ok, why, best


# ------------------------------------------------------------------- scoring

def score_universe(stocks: Dict[str, Dict[str, Any]],
                   chains: Dict[str, Dict[str, List[Dict[str, Any]]]],
                   flow: Dict[str, Dict[str, Any]],
                   tracker: dict, cfg: dict,
                   now: Optional[float] = None) -> Dict[str, Dict[str, Any]]:
    """Score and advance every symbol. Pure over plain dicts.

    stocks : {sym: {ltp, open, volume, vwap}}
    chains : {sym: {"CE": [leg,...], "PE": [leg,...]}} legs carry
             strike, ltp, bid_price, ask_price, bid_qty, ask_qty,
             delta, gamma, iv, oi
    flow   : {sym: {nd}}   tertiary only - confidence, never eligibility
    """
    now = time.time() if now is None else now
    W = int(cfg_get(cfg, "window_scans"))
    book_spread = float(cfg_get(cfg, "book_max_spread_pct"))

    raw: Dict[str, Dict[str, Any]] = {}
    prem_ref = tracker.setdefault("prem_ref", {})

    for sym, sd in stocks.items():
        spot = float(sd.get("ltp") or 0)
        if spot <= 0:
            continue
        h = _hist(tracker, sym)
        _push_history(h, now, spot, sd.get("volume"))
        atr = _atrs(h)

        spots = list(h["spots"])
        win = spots[-(W + 1):] if len(spots) > 1 else spots
        vols = list(h["vols"])[-(W + 1):]
        secs = max(len(win) - 1, 1) * 1.0

        eff = sc.rolling_efficiency(win)
        ret_w = (win[-1] / win[0] - 1.0) * 100.0 if len(win) > 1 and win[0] > 0 else None

        # Normalise by the stock's OWN volatility before any cross-stock use.
        # The 1-minute ATR needs 60 samples to exist, and for a thin symbol may
        # never become estimable, so fall back to the window's realised vol -
        # otherwise ret_norm stays None, direction stays 0, and the option
        # families F3/F4 are dropped for that symbol permanently.
        vol_norm = atr["fast"] or sc.realized_vol_pct(win)
        ret_norm = sc.safe_div(ret_w, vol_norm) if ret_w is not None else None

        vr = sc.volume_rate(vols, secs)
        vr_hist = tracker.setdefault("vr_hist", {}).setdefault(sym, [])
        if vr is not None:
            vr_hist.append(vr)
            if len(vr_hist) > 600:
                del vr_hist[0]
        vr_med = sc.median(vr_hist)
        part = sc.safe_div(vr, vr_med) if (vr is not None and vr_med) else None

        # price moved per unit of volume: LOW is favourable (real absorption
        # rather than a thin spike that reverses)
        impact = None
        if ret_w is not None and vol_norm and vr:
            impact = abs(ret_w) / vol_norm / vr

        ce = (chains.get(sym) or {}).get("CE") or []
        pe = (chains.get(sym) or {}).get("PE") or []
        obi_ce = sc.book_imbalance(ce, book_spread)
        obi_pe = sc.book_imbalance(pe, book_spread)

        def _mean_prem(legs):
            xs = [float(l.get("ltp") or 0) for l in legs if float(l.get("ltp") or 0) > 0]
            return (sum(xs) / len(xs)) if xs else None

        ce_p, pe_p = _mean_prem(ce), _mean_prem(pe)
        ref = prem_ref.setdefault(sym, deque(maxlen=_MAX_HIST))
        ref.append((ce_p, pe_p))
        # Exactly W scans back. Indexing ref[0] instead would compare against
        # the oldest sample ever recorded, so the reference would drift further
        # away all session and every premium change would read as enormous.
        old = ref[-(W + 1)] if len(ref) > W else (None, None)
        plead = sc.premium_leadership(ce_p, old[0], pe_p, old[1])

        def _mean_iv(legs):
            xs = [float(l.get("iv") or 0) for l in legs if float(l.get("iv") or 0) > 0]
            return (sum(xs) / len(xs)) if xs else None

        raw[sym] = {
            "spot": spot, "atr_fast": atr["fast"], "atr_leg": atr["leg"],
            "vol_norm": vol_norm, "ret_w": ret_w,
            "eff": eff, "ret_norm": ret_norm, "part": part, "impact": impact,
            "obi_ce": obi_ce, "obi_pe": obi_pe, "plead": plead,
            "iv_ce": _mean_iv(ce), "iv_pe": _mean_iv(pe),
            "nd": float((flow.get(sym) or {}).get("nd") or 0),
            "ce": ce, "pe": pe,
        }

    if not raw:
        return {}

    # ---- direction from the tape, then cross-sectional percentiles ---------
    dirs = {}
    leg_norm = {}
    for sym, r in raw.items():
        smx = _sm(tracker, sym)
        # Leg strength: the displacement of the CURRENT leg, normalised by the
        # stock's own volatility.
        #
        # This is what F1's "leg size" has to be for a pullback strategy. Using
        # the trailing-window return instead is self-defeating: during a healthy
        # pullback that return turns NEGATIVE, so the leader's rank collapsed at
        # exactly the moment it became a candidate and the resumption could
        # never clear the rank cap. The leg is stable across the pause, which is
        # the point.
        ls = leg_strength(smx, r["spot"], r["vol_norm"])
        if ls is not None:
            leg_norm[sym] = ls
        r["leg_strength"] = ls
        if smx["state"] in (TRENDING, PULLBACK, RESUMPTION) and smx["dir"]:
            dirs[sym] = smx["dir"]
        else:
            # Sign of the raw window return: volatility normalisation cannot
            # change a sign, so direction must not depend on the normaliser
            # being available.
            rw = r["ret_w"] or 0.0
            dirs[sym] = 1 if rw > 0 else (-1 if rw < 0 else 0)

    med_ret = sc.median([abs(r["ret_norm"]) for r in raw.values()
                         if r["ret_norm"] is not None]) or 0.0

    def _rank(field, sign=False, invert=False):
        vals = {}
        for sym, r in raw.items():
            v = r.get(field)
            if v is None:
                continue
            if sign:
                v = v * dirs.get(sym, 0)
            if invert:
                v = -v
            vals[sym] = v
        return sc.pct_rank(vals)

    # F1 leg size: the tracked leg where one exists, otherwise the window's own
    # directional displacement. Both are non-negative and in the same units
    # (volatility-normalised percent), so they rank against each other honestly.
    leg_vals = {}
    for sym, r in raw.items():
        if sym in leg_norm:
            leg_vals[sym] = leg_norm[sym]
        elif r["ret_norm"] is not None:
            leg_vals[sym] = abs(r["ret_norm"])
    r_leg = sc.pct_rank(leg_vals)
    r_eff = _rank("eff")
    r_part = _rank("part")
    r_imp = _rank("impact", invert=True)
    r_pl = _rank("plead", sign=True)

    # relative strength: own move minus the field's typical move
    rs_vals = {}
    for sym, r in raw.items():
        if r["ret_norm"] is None:
            continue
        rs_vals[sym] = (abs(r["ret_norm"]) - med_ret) * 1.0
    r_rs = sc.pct_rank(rs_vals)

    obi_vals = {}
    for sym, r in raw.items():
        d = dirs.get(sym, 0)
        if d == 0:
            continue
        own = r["obi_ce"] if d > 0 else r["obi_pe"]
        opp = r["obi_pe"] if d > 0 else r["obi_ce"]
        if own is None and opp is None:
            continue
        obi_vals[sym] = (own or 0.0) - (opp or 0.0)
    r_obi = sc.pct_rank(obi_vals)

    iv_vals = {}
    for sym, r in raw.items():
        d = dirs.get(sym, 0)
        if d == 0 or r["iv_ce"] is None or r["iv_pe"] is None:
            continue
        iv_vals[sym] = (r["iv_ce"] - r["iv_pe"]) * d
    r_iv = sc.pct_rank(iv_vals)

    out: Dict[str, Dict[str, Any]] = {}
    scores = {}
    for sym, r in raw.items():
        F1 = sc.mean_of_present([r_leg.get(sym), r_eff.get(sym), r_rs.get(sym)])
        F2 = sc.mean_of_present([r_part.get(sym), r_imp.get(sym)])
        F3 = r_obi.get(sym)
        F4 = sc.mean_of_present([r_pl.get(sym), r_iv.get(sym)])
        score = sc.mean_of_present([F1, F2, F3, F4])
        scores[sym] = score if score is not None else 0.0
        r.update({"F1": F1, "F2": F2, "F3": F3, "F4": F4, "score": score})

    score_pct = sc.pct_rank(scores)
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    rank_of = {s: i + 1 for i, (s, _) in enumerate(ranked)}

    top_k = int(cfg_get(cfg, "top_k"))
    bo_k = int(cfg_get(cfg, "breakout_top_k"))
    floor = float(cfg_get(cfg, "entry_score_pct"))
    bo_eff = float(cfg_get(cfg, "breakout_min_eff"))

    for sym, r in raw.items():
        smx = _sm(tracker, sym)
        d = dirs.get(sym, 0)
        update_state(smx, r["spot"], score_pct.get(sym), r["part"], d, cfg)

        veto = direction_veto(r["F3"], r["F4"], cfg)
        rk = rank_of.get(sym, 999)
        sp = score_pct.get(sym) or 0.0
        entry = bool(smx.get("entry_ready") and rk <= top_k and sp >= floor and not veto)
        breakout = bool(smx.get("breakout_ready") and rk <= bo_k
                        and sp >= floor and not veto
                        and (r["eff"] or 0) >= bo_eff)

        # Every reason an entry was withheld, recorded on the row. "No trades
        # today" and "no opportunities today" are indistinguishable without
        # this, and telling them apart has repeatedly been the difference
        # between a tuning problem and a dead code path.
        reasons = []
        if not (smx.get("entry_ready") or smx.get("breakout_ready")):
            reasons.append("STATE_" + str(smx["state"]))
        if smx.get("episode"):
            reasons.append("EPISODE_HELD")
        if rk > max(top_k, bo_k):
            reasons.append("RANK")
        if sp < floor:
            reasons.append("SCORE")
        if veto:
            reasons.append(veto)

        # The cost gate runs only for candidates that already passed
        # everything else: strike selection is the most expensive step here and
        # there is no reason to price 50 symbols every scan.
        pick = None
        if entry or breakout:
            ok, why, pick = cost_ok(dict(r, dir=d,
                                         leg_origin=smx.get("leg_origin"),
                                         leg_extreme=smx.get("leg_extreme")),
                                    cfg)
            if not ok:
                reasons.append(why)
                entry = breakout = False

        out[sym] = {
            "reject": ",".join(reasons), "strike_pick": pick,
            "symbol": sym, "spot": r["spot"], "dir": d,
            "state": smx["state"], "score": r["score"], "score_pct": sp,
            "rank": rk,
            "F1": r["F1"], "F2": r["F2"], "F3": r["F3"], "F4": r["F4"],
            "eff": r["eff"], "part": r["part"], "impact": r["impact"],
            "ret_norm": r["ret_norm"], "plead": r["plead"],
            "leg_strength": r.get("leg_strength"),
            "atr_fast": r["atr_fast"], "atr_leg": r["atr_leg"],
            "leg_origin": smx.get("leg_origin"),
            "leg_extreme": smx.get("leg_extreme"),
            "pb_extreme": smx.get("pb_extreme"),
            "pb_vol_ok": smx.get("pb_vol_ok"),
            "episode": smx.get("episode"),
            "nd": r["nd"], "veto": veto,
            "entry_ready": entry, "breakout_ready": breakout,
            "ce": r["ce"], "pe": r["pe"],
        }
    return out


def confidence(row: dict, nd_top: float) -> float:
    """Size multiplier. Never affects eligibility."""
    c = 1.0
    nd = row.get("nd") or 0.0
    d = row.get("dir") or 0
    if nd_top > 0 and abs(nd) >= nd_top and d != 0:
        c *= 1.25 if (nd > 0) == (d > 0) else 0.70
    return c


def mark_episode(tracker: dict, sym: str) -> None:
    """Called by the processor once an entry is actually emitted."""
    smx = _sm(tracker, sym)
    smx["episode"] = True
    smx["release"] = 0
    smx["entry_ready"] = False
    smx["breakout_ready"] = False


def compute_snapshot(state: dict, tracker: dict, cfg: dict,
                     now: Optional[float] = None) -> Dict[str, Dict[str, Any]]:
    """Platform-facing wrapper: extract dicts under lock, then score purely."""
    with state["locks"]["market_data"]:
        md = state["market_data"]
        stocks = {s: {"ltp": d.get("ltp"), "open": d.get("open"),
                      "volume": d.get("volume"), "vwap": d.get("vwap")}
                  for s, d in md["stocks"].items()}
        flow = {s: {"nd": r.get("nd")} for s, r in
                (md.get("option_flow", {}).get("rows", {}) or {}).items()}
        chains: Dict[str, Dict[str, List[Dict[str, Any]]]] = {}
        for sym, sides in (md.get("options") or {}).items():
            # ATM +/- 2: strike selection needs a real choice to pick the best
            # reward per unit of cost from, not just the ATM.
            chains[sym] = _nearest_strikes(sides, stocks.get(sym, {}).get("ltp"), 2)
    return score_universe(stocks, chains, flow, tracker, cfg, now)


def _nearest_strikes(sides: dict, spot, n: int) -> Dict[str, List[Dict[str, Any]]]:
    """ATM +/- n strikes per side, flattened into leg dicts."""
    out = {"CE": [], "PE": []}
    try:
        spot = float(spot or 0)
    except (TypeError, ValueError):
        return out
    if spot <= 0:
        return out
    for side in ("CE", "PE"):
        legs = []
        for strike, leg in (sides.get(side) or {}).items():
            try:
                k = float(strike)
            except (TypeError, ValueError):
                continue
            legs.append((abs(k - spot), k, leg, strike))
        legs.sort(key=lambda t: t[0])
        for _, k, leg, key in legs[:max(1, 2 * n + 1)]:
            ltpc = leg.get("ltpc", {}) or {}
            bb = leg.get("best_bid", {}) or {}
            ba = leg.get("best_ask", {}) or {}
            gk = leg.get("greeks", {}) or {}
            out[side].append({
                "strike": k,
                # The ORIGINAL chain key, preserved verbatim. The processor
                # forces this exact strike downstream, and the chain is keyed
                # by whatever type the feed produced — comparing a float
                # against a string key silently misses.
                "strike_key": key,
                "ltp": ltpc.get("ltp"),
                "bid_price": bb.get("price"), "bid_qty": bb.get("quantity"),
                "ask_price": ba.get("price"), "ask_qty": ba.get("quantity"),
                # The feed nests greeks under "greeks"; iv is top-level.
                # Reading leg["delta"] returned None for every strike, which made
                # every strike unselectable and halted the strategy silently.
                "delta": gk.get("delta", leg.get("delta")),
                "gamma": gk.get("gamma", leg.get("gamma")),
                "iv": leg.get("iv", gk.get("iv")), "oi": leg.get("oi"),
            })
    return out
