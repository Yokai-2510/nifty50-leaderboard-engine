"""
odc — Opening Drive Capture (S6).

Buys options on the few stocks whose opening move is a genuine, participated,
one-directional break out of the opening range.

The opening auction leaves unfinished business: an unbalanced open leaves
residual demand that must transact in the first minutes of continuous trading,
and that transaction is what this strategy trades.

Why it is separate from TRIAD rather than a config of it: session VWAP, session
ATR and per-stock volume baselines are not statistically meaningful in the
first minutes — there are too few observations to define them, so anything
anchored to them is measuring noise before ~09:30. ODC substitutes references
that ARE valid at the open and hands the session over at the window's end.
There is also no established directional leg yet, so a pullback-continuation
structure cannot apply; ODC trades the initial impulse instead.

Opening substitutes for the references TRIAD uses:

    session VWAP          -> opening range (high/low of the first ~75s)
    session ATR           -> opening-range width, as a percent of spot
    per-stock vol baseline-> that stock's OWN volume rate during the opening
                             range (see participation below)
    rolling window        -> 20 scans; the open moves faster than the session

The window is a DEADLINE, not a delay: a stock that qualifies at +20s is
entered at +20s. Nothing waits for the window to elapse.

score_universe() is pure over plain dicts so the whole selection layer is
unit-testable without a running engine.
"""

import time
from collections import deque
from typing import Any, Dict, List, Optional

try:
    from strategy import scoring as sc
except ImportError:                      # direct/unit-test import
    import scoring as sc                 # noqa: F401  (see experimental/README)


_MAX_HIST = 1200


DEFAULTS = {
    # ---- window structure
    "or_seconds":              75.0,   # opening-range formation period
    "entry_window_seconds":    900.0,  # 09:15 -> 09:30; entries only
    "window_scans":            20,     # rolling window for all metrics
    # ---- selection
    "top_k":                   2,      # the open is noisy: demand a leader
    "entry_score_pct":         0.90,
    "min_participation":       1.20,   # vs the stock's own opening-range rate
    "min_eff_pct":             0.65,   # efficiency percentile of the field
    "break_buffer_pct":        0.05,   # spot must clear the OR edge by this %
    "veto_pct":                0.10,
    "book_max_spread_pct":     8.0,    # opening books are legitimately wider
    # ---- capacity
    "max_entries":             6,
    "max_concurrent":          3,
    "max_per_direction":       2,
    # ---- cost gate / target move
    "cost_multiple":           3.0,
    "charges_pct":             0.40,
    "slippage_pct":            0.10,
    "or_width_multiple":       1.50,   # target vs the opening range's own width
    "escape_fraction":         0.50,   # target vs the break already achieved
    "target_floor_pct":        0.50,
    "strike_max_spread_pct":   8.0,
}


def cfg_get(cfg: dict, key: str):
    v = (cfg or {}).get(key)
    return DEFAULTS[key] if v is None else v


# --------------------------------------------------------------- opening range

def _or(tracker: dict, sym: str) -> dict:
    o = tracker.setdefault("or", {})
    if sym not in o:
        o[sym] = {"hi": None, "lo": None, "frozen": False,
                  "vol_open": None, "vol_last": None, "vol_secs": 0.0,
                  "base_rate": None}
    return o[sym]


def _hist(tracker: dict, sym: str) -> dict:
    h = tracker.setdefault("hist", {})
    if sym not in h:
        h[sym] = {"spots": deque(maxlen=_MAX_HIST),
                  "vols": deque(maxlen=_MAX_HIST)}
    return h[sym]


def update_or(orx: dict, spot: float, volume: Optional[float],
              ssos: float, or_seconds: float, dt: float = 1.0) -> dict:
    """Maintain one symbol's opening range and its own volume baseline.

    The baseline is the stock's volume rate DURING the opening range. It is a
    per-stock reference that is available exactly when entries begin, and it
    makes participation a measure of acceleration against the stock's own
    opening activity.

    A cross-sectional median rate would be the obvious alternative but is
    structurally biased: a habitually heavy name sits above the field median
    every single day regardless of whether anything is happening in it, so the
    selection would drift permanently toward the largest caps.
    """
    if spot <= 0:
        return orx
    if not orx["frozen"]:
        orx["hi"] = spot if orx["hi"] is None else max(orx["hi"], spot)
        orx["lo"] = spot if orx["lo"] is None else min(orx["lo"], spot)
        if volume is not None:
            v = float(volume)
            if orx["vol_open"] is None:
                orx["vol_open"] = v
            # a cumulative counter that went backwards has reset: rebase
            if orx["vol_open"] is not None and v < orx["vol_open"]:
                orx["vol_open"] = v
            orx["vol_last"] = v
            orx["vol_secs"] += dt
        if ssos >= or_seconds:
            orx["frozen"] = True
            if (orx["vol_open"] is not None and orx["vol_last"] is not None
                    and orx["vol_secs"] > 0):
                rate = (orx["vol_last"] - orx["vol_open"]) / orx["vol_secs"]
                orx["base_rate"] = rate if rate > 0 else None
    return orx


def or_metrics(orx: dict, spot: float) -> Dict[str, Optional[float]]:
    """Opening-range geometry: width, midpoint, and signed escape."""
    hi, lo = orx.get("hi"), orx.get("lo")
    if hi is None or lo is None or spot <= 0:
        return {"width": None, "width_pct": None, "mid": None, "escape": None}
    width = hi - lo
    mid = (hi + lo) / 2.0
    if width <= 0:
        return {"width": 0.0, "width_pct": 0.0, "mid": mid, "escape": None}
    return {"width": width, "width_pct": width / spot * 100.0, "mid": mid,
            "escape": (spot - mid) / width}


def break_direction(orx: dict, spot: float, buffer_pct: float) -> int:
    """+1/-1 once spot has cleared an opening-range edge, else 0.

    The range must be frozen first: while it is still forming, every new
    extreme IS the range, so "breaking out" of it is not yet defined.
    """
    if not orx.get("frozen"):
        return 0
    hi, lo = orx.get("hi"), orx.get("lo")
    if hi is None or lo is None or spot <= 0:
        return 0
    b = abs(buffer_pct) / 100.0
    if spot > hi * (1.0 + b):
        return 1
    if spot < lo * (1.0 - b):
        return -1
    return 0


def direction_veto(F3: Optional[float], F4: Optional[float], cfg: dict) -> str:
    """Block only when the option market ACTIVELY contradicts the break.

    Absent or neutral option data is permitted. Opening books are frequently
    unquoted for the first seconds, and treating that absence as disagreement
    would veto exactly the fastest movers.
    """
    lim = float(cfg_get(cfg, "veto_pct"))
    if F3 is not None and F3 <= lim:
        return "BOOK_CONTRADICTS"
    if F4 is not None and F4 <= lim:
        return "OPTIONS_CONTRADICT"
    return ""


def entry_reasons(row: dict, cfg: dict, ssos: float,
                  already_entered: bool = False) -> List[str]:
    """Every reason this row may not be entered, in evaluation order.

    Pure over a finished row so each gate can be tested in isolation. Built as
    a LIST rather than a boolean because "no trades today" and "no
    opportunities today" are indistinguishable otherwise, and telling them
    apart is the difference between a tuning problem and a dead code path.
    """
    reasons: List[str] = []
    if ssos < float(cfg_get(cfg, "or_seconds")):
        reasons.append("RANGE_FORMING")
    if ssos > float(cfg_get(cfg, "entry_window_seconds")):
        reasons.append("WINDOW_CLOSED")
    if not row.get("d_break"):
        reasons.append("NO_BREAK")

    # Participation is UNKNOWN until the range has frozen and produced a
    # baseline. Unknown must not qualify — but it is not a permanent failure
    # either, since it becomes knowable a moment later.
    part = row.get("part")
    if part is None or part < float(cfg_get(cfg, "min_participation")):
        reasons.append("PARTICIPATION")

    ep = row.get("eff_pct")
    if ep is None or ep < float(cfg_get(cfg, "min_eff_pct")):
        reasons.append("EFFICIENCY")
    if (row.get("rank") or 999) > int(cfg_get(cfg, "top_k")):
        reasons.append("RANK")
    if (row.get("score_pct") or 0.0) < float(cfg_get(cfg, "entry_score_pct")):
        reasons.append("SCORE")
    if row.get("veto"):
        reasons.append(str(row["veto"]))
    if already_entered:
        reasons.append("ALREADY_ENTERED")
    return reasons


def vol_repricing(ce_chg: Optional[float], pe_chg: Optional[float],
                  min_both_pct: float = 5.0) -> bool:
    """True when BOTH sides are being bid up materially.

    That is the chain repricing volatility, not direction — an event is
    expected but its sign is not being expressed. Buying a direction into it
    pays for vol without an edge on which way.
    """
    if ce_chg is None or pe_chg is None:
        return False
    return ce_chg >= min_both_pct and pe_chg >= min_both_pct


# ------------------------------------------------------------------- scoring

def score_universe(stocks: Dict[str, Dict[str, Any]],
                   chains: Dict[str, Dict[str, List[Dict[str, Any]]]],
                   flow: Dict[str, Dict[str, Any]],
                   tracker: dict, cfg: dict, ssos: float,
                   now: Optional[float] = None,
                   dt: float = 1.0) -> Dict[str, Dict[str, Any]]:
    """Score and rank the universe for one scan. Pure over plain dicts.

    ssos : seconds since market open. Governs range formation and the entry
           window; the scan itself runs all session so the screener never
           serves a stale snapshot.
    """
    now = time.time() if now is None else now
    W = int(cfg_get(cfg, "window_scans"))
    or_secs = float(cfg_get(cfg, "or_seconds"))
    book_spread = float(cfg_get(cfg, "book_max_spread_pct"))
    buf = float(cfg_get(cfg, "break_buffer_pct"))

    prem_ref = tracker.setdefault("prem_ref", {})
    raw: Dict[str, Dict[str, Any]] = {}

    for sym, sd in stocks.items():
        spot = float(sd.get("ltp") or 0)
        if spot <= 0:
            continue
        orx = update_or(_or(tracker, sym), spot, sd.get("volume"), ssos,
                        or_secs, dt)
        h = _hist(tracker, sym)
        h["spots"].append(spot)
        h["vols"].append(float(sd.get("volume") or 0))

        spots = list(h["spots"])[-(W + 1):]
        vols = list(h["vols"])[-(W + 1):]
        secs = max(len(spots) - 1, 1) * dt

        om = or_metrics(orx, spot)
        d_break = break_direction(orx, spot, buf)

        eff = sc.rolling_efficiency(spots)
        ret_w = (spots[-1] / spots[0] - 1.0) * 100.0 \
            if len(spots) > 1 and spots[0] > 0 else None
        # Normalise by the stock's own opening volatility before any
        # cross-stock comparison; the opening-range width is the only
        # volatility estimate that exists this early.
        vol_norm = om["width_pct"] or sc.realized_vol_pct(spots)
        ret_norm = sc.safe_div(ret_w, vol_norm) if ret_w is not None else None

        vr = sc.volume_rate(vols, secs)
        base = orx.get("base_rate")
        part = sc.safe_div(vr, base) if (vr is not None and base) else None

        impact = None
        if ret_w is not None and vol_norm and vr:
            impact = abs(ret_w) / vol_norm / vr

        ce = (chains.get(sym) or {}).get("CE") or []
        pe = (chains.get(sym) or {}).get("PE") or []

        def _mean(legs, field):
            xs = [float(l.get(field) or 0) for l in legs
                  if float(l.get(field) or 0) > 0]
            return (sum(xs) / len(xs)) if xs else None

        ce_p, pe_p = _mean(ce, "ltp"), _mean(pe, "ltp")
        ref = prem_ref.setdefault(sym, deque(maxlen=_MAX_HIST))
        ref.append((ce_p, pe_p))
        # Exactly W scans back. Indexing ref[0] instead would compare against
        # the oldest sample ever recorded, so the reference would drift further
        # away all session and every premium change would read as enormous.
        old = ref[-(W + 1)] if len(ref) > W else (None, None)
        plead = sc.premium_leadership(ce_p, old[0], pe_p, old[1])
        ce_chg = ((ce_p / old[0] - 1.0) * 100.0
                  if (ce_p and old[0] and old[0] > 0) else None)
        pe_chg = ((pe_p / old[1] - 1.0) * 100.0
                  if (pe_p and old[1] and old[1] > 0) else None)

        raw[sym] = {
            "spot": spot, "or_hi": orx.get("hi"), "or_lo": orx.get("lo"),
            "or_frozen": orx.get("frozen"), "or_width_pct": om["width_pct"],
            "or_mid": om["mid"], "escape": om["escape"],
            "base_rate": base, "d_break": d_break,
            "eff": eff, "ret_w": ret_w, "ret_norm": ret_norm,
            "part": part, "impact": impact,
            "obi_ce": sc.book_imbalance(ce, book_spread),
            "obi_pe": sc.book_imbalance(pe, book_spread),
            "plead": plead, "ce_chg": ce_chg, "pe_chg": pe_chg,
            "iv_ce": _mean(ce, "iv"), "iv_pe": _mean(pe, "iv"),
            "nd": float((flow.get(sym) or {}).get("nd") or 0),
            "ce": ce, "pe": pe,
        }

    if not raw:
        return {}

    # Direction is the sign of the break. Where there is no break yet, the
    # escape's sign is carried so the screener still shows a leaning, but no
    # entry can fire without d_break (see below).
    dirs = {}
    for sym, r in raw.items():
        if r["d_break"] != 0:
            dirs[sym] = r["d_break"]
        else:
            e = r["escape"] or 0.0
            dirs[sym] = 1 if e > 0 else (-1 if e < 0 else 0)

    def _rank(field, sign=False, invert=False, absolute=False):
        vals = {}
        for sym, r in raw.items():
            v = r.get(field)
            if v is None:
                continue
            if absolute:
                v = abs(v)
            if sign:
                v = v * dirs.get(sym, 0)
            if invert:
                v = -v
            vals[sym] = v
        return sc.pct_rank(vals)

    r_esc = _rank("escape", sign=True)
    r_eff = _rank("eff")
    r_part = _rank("part")
    r_imp = _rank("impact", invert=True)
    r_pl = _rank("plead", sign=True)
    r_ret = _rank("ret_norm", sign=True)

    # Relative strength: own normalised move against the field's typical move.
    med_ret = sc.median([abs(r["ret_norm"]) for r in raw.values()
                         if r["ret_norm"] is not None]) or 0.0
    r_rs = sc.pct_rank({sym: abs(r["ret_norm"]) - med_ret
                        for sym, r in raw.items()
                        if r["ret_norm"] is not None})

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

    scores = {}
    for sym, r in raw.items():
        F1 = sc.mean_of_present([r_esc.get(sym), r_eff.get(sym),
                                 r_rs.get(sym), r_ret.get(sym)])
        F2 = sc.mean_of_present([r_part.get(sym), r_imp.get(sym)])
        F3 = r_obi.get(sym)
        F4 = sc.mean_of_present([r_pl.get(sym), r_iv.get(sym)])
        score = sc.mean_of_present([F1, F2, F3, F4])
        scores[sym] = score if score is not None else 0.0
        r.update({"F1": F1, "F2": F2, "F3": F3, "F4": F4, "score": score})

    score_pct = sc.pct_rank(scores)
    ranked = sorted(scores.items(), key=lambda kv: -kv[1])
    rank_of = {s: i + 1 for i, (s, _) in enumerate(ranked)}

    eff_pcts = {s: r_eff.get(s) for s in raw if r_eff.get(s) is not None}
    entered = set(tracker.get("entered", []))

    out: Dict[str, Dict[str, Any]] = {}
    for sym, r in raw.items():
        d = dirs.get(sym, 0)
        veto = direction_veto(r["F3"], r["F4"], cfg)
        if not veto and vol_repricing(r["ce_chg"], r["pe_chg"]):
            veto = "VOL_REPRICING"

        row = {
            "symbol": sym, "spot": r["spot"], "dir": d,
            "or_hi": r["or_hi"], "or_lo": r["or_lo"],
            "or_frozen": r["or_frozen"], "or_width_pct": r["or_width_pct"],
            "escape": r["escape"], "d_break": r["d_break"],
            "score": r["score"], "score_pct": score_pct.get(sym) or 0.0,
            "rank": rank_of.get(sym, 999),
            "F1": r["F1"], "F2": r["F2"], "F3": r["F3"], "F4": r["F4"],
            "eff": r["eff"], "eff_pct": eff_pcts.get(sym), "part": r["part"],
            "base_rate": r["base_rate"], "impact": r["impact"],
            "ret_w": r["ret_w"], "ret_norm": r["ret_norm"],
            "plead": r["plead"], "ce_chg": r["ce_chg"], "pe_chg": r["pe_chg"],
            "nd": r["nd"], "veto": veto,
            "ce": r["ce"], "pe": r["pe"],
        }
        reasons = entry_reasons(row, cfg, ssos, sym in entered)

        # The cost gate runs only for candidates that already passed everything
        # else: strike selection is the most expensive step here and there is
        # no reason to price 50 symbols every scan.
        pick = None
        if not reasons:
            ok, why, pick = cost_ok(row, cfg)
            if not ok:
                reasons.append(why)

        row["strike_pick"] = pick
        row["reject"] = ",".join(reasons)
        row["entry_ready"] = not reasons
        out[sym] = row
    return out


def confidence(row: dict, nd_top: float) -> float:
    """Size multiplier. Never affects eligibility."""
    c = 1.0
    nd = row.get("nd") or 0.0
    d = row.get("dir") or 0
    if nd_top > 0 and abs(nd) >= nd_top and d != 0:
        c *= 1.25 if (nd > 0) == (d > 0) else 0.70
    return c


def target_move(row: dict, cfg: dict) -> Optional[float]:
    """Absolute underlying move the trade is sized against.

    The opening range's own width replaces the ATR that does not exist yet.
    The escape term lets a stock that has already travelled be sized against
    what it has demonstrated rather than against the range it left behind.
    """
    spot = float(row.get("spot") or 0)
    width_pct = row.get("or_width_pct")
    esc = row.get("escape")
    esc_pct = None
    if esc is not None and width_pct:
        esc_pct = abs(esc) * width_pct
    return sc.target_move_abs(spot, width_pct, esc_pct,
                              float(cfg_get(cfg, "or_width_multiple")),
                              float(cfg_get(cfg, "escape_fraction")),
                              float(cfg_get(cfg, "target_floor_pct")))


def cost_ok(row: dict, cfg: dict) -> tuple:
    """Cost gate on the best available strike. (ok, reason, strike_row)."""
    move = target_move(row, cfg)
    if not move:
        return False, "NO_TARGET_MOVE", None
    d = row.get("dir") or 0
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


def mark_entry(tracker: dict, sym: str) -> None:
    """Called by the processor once an entry is actually emitted."""
    e = set(tracker.setdefault("entered", []))
    e.add(sym)
    tracker["entered"] = sorted(e)


# ------------------------------------------------------------- platform glue

def compute_snapshot(state: dict, tracker: dict, cfg: dict, ssos: float,
                     now: Optional[float] = None,
                     dt: float = 1.0) -> Dict[str, Dict[str, Any]]:
    """Platform-facing wrapper: extract dicts under lock, then score purely."""
    with state["locks"]["market_data"]:
        md = state["market_data"]
        stocks = {s: {"ltp": d.get("ltp"), "open": d.get("open"),
                      "prev_close": d.get("prev_close"),
                      "volume": d.get("volume")}
                  for s, d in md["stocks"].items()}
        flow = {s: {"nd": r.get("nd")} for s, r in
                ((md.get("option_flow") or {}).get("rows") or {}).items()}
        chains = {}
        for sym, sides in (md.get("options") or {}).items():
            chains[sym] = nearest_strikes(sides, stocks.get(sym, {}).get("ltp"), 2)
    return score_universe(stocks, chains, flow, tracker, cfg, ssos, now, dt)


def nearest_strikes(sides: dict, spot, n: int) -> Dict[str, List[Dict[str, Any]]]:
    """ATM +/- n strikes per side, flattened into plain leg dicts."""
    out = {"CE": [], "PE": []}
    try:
        spot = float(spot or 0)
    except (TypeError, ValueError):
        return out
    if spot <= 0:
        return out
    for side in ("CE", "PE"):
        legs = []
        for strike, leg in ((sides or {}).get(side) or {}).items():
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
