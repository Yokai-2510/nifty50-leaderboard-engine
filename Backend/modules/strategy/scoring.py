"""
scoring — shared momentum-scoring engine for TRIAD and ODC.

Pure functions over plain dicts: no platform state, no locks, no I/O, so the
whole selection layer is unit-testable without a running engine.

Design rules enforced here (each exists because its violation broke a previous
version):

  * Every quantity is volatility-normalised PER STOCK before any cross-stock
    comparison. Comparing raw returns across 50 stocks of different volatility
    permanently biases selection toward the highest-volatility names.
  * All cross-stock comparison is by PERCENTILE RANK, which is robust to the
    outliers that dominate this data (a z-score is not).
  * Rolling windows only. A since-open denominator grows monotonically, so any
    ratio built on it decays mechanically through the session regardless of
    what price does.
  * Missing data is UNKNOWN, never false. An absent family contributes nothing
    and the composite averages over the families that are present; it never
    disqualifies a candidate.
  * Nothing sparse is ever a mandatory gate.
"""

from typing import Any, Dict, List, Optional, Tuple


# ---------------------------------------------------------------- primitives

def pct_rank(values: Dict[str, float]) -> Dict[str, float]:
    """Percentile rank in [0,1] of each value among all values.

    Ties share the average rank. Robust to outliers by construction, which is
    why this is used instead of z-scores: a single stock moving 8% would
    dominate a z-score and flatten everything else.
    """
    n = len(values)
    if n == 0:
        return {}
    if n == 1:
        return {k: 0.5 for k in values}
    ordered = sorted(values.items(), key=lambda kv: kv[1])
    out: Dict[str, float] = {}
    i = 0
    while i < n:
        j = i
        while j + 1 < n and ordered[j + 1][1] == ordered[i][1]:
            j += 1
        # average rank position for the tied block, mapped to [0,1]
        avg_pos = (i + j) / 2.0
        r = avg_pos / (n - 1)
        for k in range(i, j + 1):
            out[ordered[k][0]] = r
        i = j + 1
    return out


def median(xs: List[float]) -> Optional[float]:
    if not xs:
        return None
    s = sorted(xs)
    m = len(s) // 2
    return s[m] if len(s) % 2 else (s[m - 1] + s[m]) / 2.0


def safe_div(a: float, b: float, default: Optional[float] = None) -> Optional[float]:
    if b is None or b == 0:
        return default
    return a / b


def mean_of_present(vals: List[Optional[float]]) -> Optional[float]:
    """Average only the values that exist. Returns None if none do.

    This is the mechanism that makes a missing signal family harmless: the
    composite is the mean of what IS known, not a penalty for what is not.
    """
    present = [v for v in vals if v is not None]
    if not present:
        return None
    return sum(present) / len(present)


# ------------------------------------------------------------ per-symbol raw

def path_and_net(spots: List[float]) -> Tuple[float, float]:
    """(net displacement, total path travelled) over the supplied samples."""
    if len(spots) < 2:
        return 0.0, 0.0
    net = spots[-1] - spots[0]
    path = 0.0
    for a, b in zip(spots, spots[1:]):
        path += abs(b - a)
    return net, path


def rolling_efficiency(spots: List[float]) -> Optional[float]:
    """|net| / path over the window, in [0,1].

    ROLLING by construction. Measured since the open this decays mechanically
    (path only grows), which is why a previous absolute floor on it ended up
    passing 0/50 stocks mid-session.
    """
    net, path = path_and_net(spots)
    if path <= 0:
        return None
    return abs(net) / path


def realized_vol_pct(spots: List[float]) -> Optional[float]:
    """Rolling per-stock volatility over the window, in percent.

    median|tick return| x sqrt(n). A robust stand-in for ATR that is available
    from the third sample, so cross-sectional normalisation does not have to
    wait a full minute for an ATR to accumulate — and does not fail
    permanently for a symbol whose ATR never becomes estimable. Median rather
    than mean because one large print would otherwise set the scale.
    """
    if len(spots) < 3:
        return None
    rets = []
    for a, b in zip(spots, spots[1:]):
        if a > 0:
            rets.append(abs(b / a - 1.0) * 100.0)
    if len(rets) < 2:
        return None
    m = median(rets)
    if m is None or m <= 0:
        return None
    return m * (len(rets) ** 0.5)


def volume_rate(vols: List[float], seconds: float) -> Optional[float]:
    """Traded volume per second over the window, from cumulative samples."""
    if len(vols) < 2 or seconds <= 0:
        return None
    delta = vols[-1] - vols[0]
    if delta < 0:          # cumulative counter reset
        return None
    return delta / seconds


# ------------------------------------------------------------------ families

def family_tape(leg_size_norm: Optional[float],
                eff: Optional[float],
                rel_strength: Optional[float],
                r_leg: Dict[str, float],
                r_eff: Dict[str, float],
                r_rs: Dict[str, float],
                sym: str) -> Optional[float]:
    """F1 — tape structure: leg size, rolling efficiency, relative strength."""
    return mean_of_present([
        r_leg.get(sym) if leg_size_norm is not None else None,
        r_eff.get(sym) if eff is not None else None,
        r_rs.get(sym) if rel_strength is not None else None,
    ])


def family_participation(part: Optional[float],
                         impact: Optional[float],
                         r_part: Dict[str, float],
                         r_impact_inv: Dict[str, float],
                         sym: str) -> Optional[float]:
    """F2 — participation and price impact.

    Low impact scores HIGH (r_impact_inv is the rank of -impact): a move
    achieved on little volume is fragile, while a move on rising volume with
    low price-impact-per-unit indicates genuine absorption of opposing supply.
    """
    return mean_of_present([
        r_part.get(sym) if part is not None else None,
        r_impact_inv.get(sym) if impact is not None else None,
    ])


def book_imbalance(legs: List[Dict[str, Any]], max_spread_pct: float) -> Optional[float]:
    """Quoted resting-size imbalance over the supplied strikes, in [-1,1].

    Only strikes whose spread is tight enough to be meaningful are counted.
    On a very wide book the quoted sizes are defensive placeholders rather
    than intent, so including them would inject noise exactly on the
    volatile names that matter most. If no strike qualifies the result is
    None (unknown), not zero.
    """
    bid = ask = 0.0
    used = 0
    for leg in legs:
        b = float(leg.get("bid_price") or 0)
        a = float(leg.get("ask_price") or 0)
        bq = float(leg.get("bid_qty") or 0)
        aq = float(leg.get("ask_qty") or 0)
        if b <= 0 or a <= 0 or a < b:
            continue
        mid = (a + b) / 2.0
        if mid <= 0:
            continue
        if (a - b) / mid * 100.0 > max_spread_pct:
            continue
        bid += bq
        ask += aq
        used += 1
    if used == 0 or (bid + ask) <= 0:
        return None
    return (bid - ask) / (bid + ask)


def premium_leadership(ce_now: Optional[float], ce_ref: Optional[float],
                       pe_now: Optional[float], pe_ref: Optional[float]
                       ) -> Optional[float]:
    """%change in mean CE premium minus %change in mean PE premium.

    The dense replacement for trade-derived flow: aggressive call buying IS
    rising call premium, and premium exists for every stock on every tick
    whereas trade-derived flow is absent for roughly half the universe.
    """
    if not ce_now or not ce_ref or not pe_now or not pe_ref:
        return None
    if ce_ref <= 0 or pe_ref <= 0:
        return None
    return (ce_now / ce_ref - 1.0) - (pe_now / pe_ref - 1.0)


# --------------------------------------------------------------- cost & size

def round_trip_cost_pct(spread_pct: float, charges_pct: float,
                        slippage_pct: float) -> float:
    """Total round-trip cost as a percentage of premium.

    A round trip crosses the spread once (buy at ask, sell at bid), plus
    modelled slippage on each leg, plus charges. The aggressive LIMIT cushion
    is deliberately NOT included: the exchange fills a marketable limit at the
    resting order's price, not at the limit, so the cushion buys fill
    certainty rather than costing money.
    """
    return abs(spread_pct) + abs(charges_pct) + 2.0 * abs(slippage_pct)


def estimate_delta(spot: float, strike: float, side: str,
                   width_pct: float = 4.0) -> Optional[float]:
    """Rough |delta| from moneyness, for when the feed supplies none.

    A linear ramp through ATM: 0.5 at the money, saturating towards 0.05/0.95
    about `width_pct` away. It is not a pricing model and is not meant to be —
    its only job is to keep strike selection and the cost gate WORKING when
    greeks are missing, instead of rejecting every strike in the universe and
    silently halting the strategy for the session.

    Rows record whether the feed's delta or this estimate was used, so the
    difference is never invisible.
    """
    if not spot or spot <= 0 or not strike or strike <= 0 or not width_pct:
        return None
    # moneyness, positive = in the money for this side
    m = (spot - strike) / spot * 100.0
    if str(side).upper() == "PE":
        m = -m
    d = 0.5 + 0.5 * (m / float(width_pct))
    return max(0.05, min(0.95, d))


def expected_option_return_pct(delta: float, gamma: float, premium: float,
                               move_abs: float) -> Optional[float]:
    """Expected % premium change for an absolute underlying move `move_abs`.

    Second-order Taylor expansion:  Δpremium ≈ δ·ΔS + ½·γ·ΔS²
    """
    if premium is None or premium <= 0 or move_abs is None or move_abs <= 0:
        return None
    d = abs(float(delta or 0.0))
    g = abs(float(gamma or 0.0))
    if d <= 0:
        return None
    dp = d * move_abs + 0.5 * g * move_abs * move_abs
    return dp / premium * 100.0


def target_move_abs(spot: float, atr_leg_pct: Optional[float],
                    leg_size_pct: Optional[float],
                    atr_multiple: float, leg_fraction: float,
                    floor_pct: float) -> Optional[float]:
    """The move size the trade is sized against, as an ABSOLUTE price amount.

    CRITICAL CALIBRATION. An earlier version used one unit of the 15-minute
    ATR, which on a typical Nifty 50 stock is ~0.3-0.6%. Against a realistic
    ~2.3% round-trip cost and a 3x gate (requiring ~7% expected return), an
    ATM option only returns ~4% for a 0.4% move — so EVERY candidate in the
    universe was rejected and the strategy would have run all day without
    firing once. The target must be the LEG the strategy intends to capture
    (~1% of spot), not the noise floor.

        target = max( atr_multiple x ATR_leg,
                      leg_fraction x |current leg|,
                      floor_pct )                     ... x spot

    The leg term lets a stock that has already proven it can travel be sized
    against its own demonstrated range.
    """
    if not spot or spot <= 0:
        return None
    cands = [floor_pct]
    if atr_leg_pct:
        cands.append(atr_multiple * atr_leg_pct)
    if leg_size_pct:
        cands.append(leg_fraction * abs(leg_size_pct))
    pct = max(cands)
    if pct <= 0:
        return None
    return spot * pct / 100.0


def cost_gate(expected_return_pct: Optional[float], rt_cost_pct: float,
              multiple: float) -> Tuple[bool, str]:
    """A trade must be able to pay its own transaction cost."""
    if expected_return_pct is None:
        return False, "NO_EXPECTED_RETURN"
    need = multiple * rt_cost_pct
    if expected_return_pct < need:
        return False, "COST_GATE(%.1f%%<%.1f%%)" % (expected_return_pct, need)
    return True, ""


def select_strike(candidates: List[Dict[str, Any]], move_abs: float,
                  charges_pct: float, slippage_pct: float,
                  max_spread_pct: float, iv_top_decile: Optional[float],
                  min_qty: int) -> Optional[Dict[str, Any]]:
    """Choose the strike with the best expected return per unit of cost.

    candidates: [{strike, premium, delta, gamma, iv, bid_price, ask_price,
                  ask_qty, ...}]

    Selects on reward/cost rather than a fixed moneyness rule, which lands
    naturally in the 0.35-0.60 delta region and makes very low-premium strikes
    (where a single tick is a large percentage) structurally unselectable.
    """
    best = None
    for c in candidates:
        prem = float(c.get("premium") or 0)
        bid = float(c.get("bid_price") or 0)
        ask = float(c.get("ask_price") or 0)
        if prem <= 0 or bid <= 0 or ask <= 0 or ask < bid:
            continue
        mid = (ask + bid) / 2.0
        spread_pct = (ask - bid) / mid * 100.0
        if spread_pct > max_spread_pct:
            continue
        if min_qty and float(c.get("ask_qty") or 0) < min_qty:
            continue
        er = expected_option_return_pct(c.get("delta"), c.get("gamma"), prem, move_abs)
        if er is None:
            continue
        rt = round_trip_cost_pct(spread_pct, charges_pct, slippage_pct)
        if rt <= 0:
            continue
        iv = c.get("iv")
        pen = 1.5 if (iv_top_decile is not None and iv is not None
                      and float(iv) >= iv_top_decile) else 1.0
        score = er / (rt * pen)
        row = dict(c)
        row.update({"expected_return_pct": er, "spread_pct": spread_pct,
                    "rt_cost_pct": rt, "iv_penalty": pen,
                    "strike_score": score})
        if best is None or score > best["strike_score"]:
            best = row
    return best


# ------------------------------------------------------------------- fills

def model_fill_price(side: str, bid: float, ask: float, ltp: float,
                     slippage_pct: float) -> Optional[float]:
    """Realistic simulated fill.

    A marketable LIMIT is filled by the exchange at the RESTING order's price,
    not at the aggressive limit that was sent. So a buy fills at the best ask
    (or better) and a sell at the best bid — plus a small slippage allowance
    for the book moving between decision and fill.

    Filling at the aggressive limit instead overstates cost badly: measured
    live fills came in ~0.9% BELOW the ask, i.e. close to mid.
    """
    s = abs(slippage_pct) / 100.0
    if bid > 0 and ask > 0 and ask >= bid:
        return ask * (1.0 + s) if side == "BUY" else bid * (1.0 - s)
    if ltp > 0:
        return ltp * (1.0 + s) if side == "BUY" else ltp * (1.0 - s)
    return None
