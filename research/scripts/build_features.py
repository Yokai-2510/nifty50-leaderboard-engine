"""Build the analysis-ready feature matrix from a chain tape.

One row per (session, symbol, observation mark). Every metric this project has
tested, computed at that mark, alongside the forward outcome of BOTH option
sides -- so any question about magnitude or direction can be asked without
re-parsing hundreds of megabytes of ticks.

Outcome convention throughout: the ATM option on a side, entered at the ASK at
the mark and marked at the BID afterwards. That is what a taker actually gets,
and it is why several metrics that look strong on mid-to-mid vanish here.

usage: build_features.py OUT.csv  TAPE LABEL [TAPE LABEL ...]
"""
import csv
import sys
import collections
import datetime

OUT = sys.argv[1]
TAPES = [(a, b) for a, b in zip(sys.argv[2::2], sys.argv[3::2])]
MARKS = (30, 60, 90, 120, 180)
FWD = 540.0          # common forward horizon; tapes differ in length


def f(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def tilt(a, b):
    """(a-b)/(|a|+|b|) -- bounded [-1,1], symmetric, scale-free."""
    if a is None or b is None:
        return None
    t = abs(a) + abs(b)
    return ((a - b) / t) if t else None


def at(ser, t, i):
    """last non-null value of field i at or before t"""
    v = None
    for row in ser:
        if row[0] > t:
            break
        if row[i] is not None:
            v = row[i]
    return v


def shape(pts):
    """net %, path efficiency and slope of a price path.

    efficiency = |last-first| / total distance travelled. 1.0 is a straight
    line; the same endpoints reached by thrashing score near 0.
    """
    pts = [(t, p) for t, p in pts if p and p > 0]
    if len(pts) < 6:
        return None
    first, last = pts[0][1], pts[-1][1]
    dist, prev = 0.0, first
    for _, p in pts:
        dist += abs(p - prev)
        prev = p
    net = last - first
    span = pts[-1][0] - pts[0][0]
    return {"net_pct": net / first * 100.0,
            "eff": (abs(net) / dist) if dist > 0 else 0.0,
            "slope": ((net / first * 100.0) / (span / 60.0)) if span > 0 else 0.0}


COLS = [
    "session", "symbol", "mark_s",
    # ---- stock side
    "spot", "open", "drive_pct", "abs_drive_pct", "tick_vol_pct", "drive_sigma",
    "stock_eff", "range_pos", "n_spot_ticks",
    # ---- option level, ATM both sides
    "ce_strike", "pe_strike", "ce_ltp", "pe_ltp", "ce_ask", "pe_ask",
    "ce_bid", "pe_bid", "ce_spread_pct", "pe_spread_pct", "spread_avg_pct",
    "ce_oi", "pe_oi", "ce_vol", "pe_vol", "ce_iv", "pe_iv",
    "ce_gamma", "pe_gamma", "ce_buyvol", "ce_sellvol", "pe_buyvol", "pe_sellvol",
    # ---- option derived
    "ce_ret_pct", "pe_ret_pct", "prem_div", "ret_tilt",
    "aggr_tilt", "part_tilt", "vol_tilt", "oi_tilt", "iv_skew", "gamma_tilt",
    "book_tilt", "prem_cheap", "participation",
    # ---- premium path shape (the 'clean divergence' family)
    "ce_path_eff", "pe_path_eff", "clean_min", "ce_slope_pct_min",
    "pe_slope_pct_min", "opposed", "divergence_pct",
    # ---- outcomes
    "ce_fwd_mfe_pct", "pe_fwd_mfe_pct", "ce_fwd_mae_pct", "pe_fwd_mae_pct",
    "ce_fwd_end_pct", "pe_fwd_end_pct", "ce_better", "best_mfe_pct",
]


def build(tape, label, w):
    t0 = None
    op = collections.defaultdict(list)
    strikes = collections.defaultdict(set)
    spot = collections.defaultdict(list)
    with open(tape, newline="") as fh:
        for r in csv.DictReader(fh):
            ts = f(r.get("ts"))
            if ts is None:
                continue
            if t0 is None:
                d = datetime.datetime.fromtimestamp(ts).date()
                t0 = datetime.datetime.combine(d, datetime.time(9, 15, 0)).timestamp()
            dt = ts - t0
            if dt < 0 or dt > max(MARKS) + FWD:
                continue
            s, sd, k = r.get("symbol"), r.get("side"), f(r.get("strike"))
            if sd not in ("CE", "PE") or k is None:
                continue
            strikes[(s, sd)].add(k)
            sp = f(r.get("spot"))
            if sp:
                spot[s].append((dt, sp))
            op[(s, sd, k)].append((
                dt, f(r.get("ltp")), f(r.get("bid")), f(r.get("ask")),
                f(r.get("bid_qty")), f(r.get("ask_qty")), f(r.get("oi")),
                f(r.get("iv")), f(r.get("buy_vol")), f(r.get("sell_vol")),
                f(r.get("volume")), f(r.get("gamma"))))
    for k in op:
        op[k].sort()
    for s in spot:
        spot[s].sort()

    n = 0
    for mark in MARKS:
        for s in sorted(spot):
            seq = [(d, p) for d, p in spot[s] if d <= mark]
            if len(seq) < 5 or not seq[0][1]:
                continue
            sp, o = seq[-1][1], seq[0][1]
            row = {"session": label, "symbol": s, "mark_s": mark,
                   "spot": sp, "open": o}

            # ---- stock metrics
            drive = (sp - o) / o * 100.0
            path, rr, prev = 0.0, [], o
            for _, p in seq:
                path += abs(p - prev)
                if prev:
                    rr.append(abs(p - prev) / prev)
                prev = p
            tv = (sum(rr) / len(rr) * 100.0) if rr else None
            hi = max(p for _, p in seq)
            lo = min(p for _, p in seq)
            row.update({
                "drive_pct": round(drive, 4),
                "abs_drive_pct": round(abs(drive), 4),
                "tick_vol_pct": round(tv, 6) if tv else None,
                "drive_sigma": round(drive / tv, 3) if tv else None,
                "stock_eff": round(abs(sp - o) / path, 4) if path > 0 else None,
                "range_pos": round((sp - lo) / (hi - lo), 4) if hi > lo else None,
                "n_spot_ticks": len(seq),
            })

            legs, ok = {}, True
            for sd in ("CE", "PE"):
                ks = strikes.get((s, sd))
                if not ks:
                    ok = False
                    break
                k = min(ks, key=lambda x: abs(x - sp))
                ser = op.get((s, sd, k)) or []
                ask = at(ser, mark, 3) or at(ser, mark, 1)
                if not ask:
                    ok = False
                    break
                first = next((x[1] for x in ser if x[1]), None)
                cur = at(ser, mark, 1)
                bid = at(ser, mark, 2)
                sh = shape([(t, l) for t, l, *_ in ser if t <= mark and l])
                best = worst = last = None
                for rr_ in ser:
                    if rr_[0] < mark or rr_[0] > mark + FWD:
                        continue
                    v = rr_[2] or rr_[1]
                    if v is None:
                        continue
                    last = v
                    best = v if best is None else max(best, v)
                    worst = v if worst is None else min(worst, v)
                if best is None:
                    ok = False
                    break
                legs[sd] = {
                    "strike": k, "ltp": cur, "ask": ask, "bid": bid,
                    "spread": (((ask - bid) / ((ask + bid) / 2) * 100)
                               if (bid and ask and ask > bid) else None),
                    "oi": at(ser, mark, 6), "vol": at(ser, mark, 10),
                    "iv": at(ser, mark, 7), "gamma": at(ser, mark, 11),
                    "buy": at(ser, mark, 8), "sell": at(ser, mark, 9),
                    "bq": at(ser, mark, 4), "aq": at(ser, mark, 5),
                    "ret": (((cur - first) / first * 100.0) if (cur and first) else None),
                    "sh": sh,
                    "mfe": (best - ask) / ask * 100.0,
                    "mae": (worst - ask) / ask * 100.0,
                    "end": (last - ask) / ask * 100.0,
                }
            if not ok:
                continue
            c, p = legs["CE"], legs["PE"]

            def bi(x):
                if x["bq"] is None or x["aq"] is None:
                    return None
                t = x["bq"] + x["aq"]
                return ((x["bq"] - x["aq"]) / t) if t else None

            cb, pb = bi(c), bi(p)
            csh, psh = c["sh"], p["sh"]
            row.update({
                "ce_strike": c["strike"], "pe_strike": p["strike"],
                "ce_ltp": c["ltp"], "pe_ltp": p["ltp"],
                "ce_ask": c["ask"], "pe_ask": p["ask"],
                "ce_bid": c["bid"], "pe_bid": p["bid"],
                "ce_spread_pct": round(c["spread"], 4) if c["spread"] is not None else None,
                "pe_spread_pct": round(p["spread"], 4) if p["spread"] is not None else None,
                "spread_avg_pct": (round((c["spread"] + p["spread"]) / 2, 4)
                                   if (c["spread"] is not None and p["spread"] is not None) else None),
                "ce_oi": c["oi"], "pe_oi": p["oi"],
                "ce_vol": c["vol"], "pe_vol": p["vol"],
                "ce_iv": c["iv"], "pe_iv": p["iv"],
                "ce_gamma": c["gamma"], "pe_gamma": p["gamma"],
                "ce_buyvol": c["buy"], "ce_sellvol": c["sell"],
                "pe_buyvol": p["buy"], "pe_sellvol": p["sell"],
                "ce_ret_pct": round(c["ret"], 4) if c["ret"] is not None else None,
                "pe_ret_pct": round(p["ret"], 4) if p["ret"] is not None else None,
                "prem_div": (round((c["ret"] or 0) - (p["ret"] or 0), 4)),
                "ret_tilt": _r(tilt(c["ret"], p["ret"])),
                "aggr_tilt": _r(tilt((c["buy"] or 0) - (c["sell"] or 0),
                                     (p["buy"] or 0) - (p["sell"] or 0))),
                "part_tilt": _r(tilt((c["buy"] or 0) + (c["sell"] or 0),
                                     (p["buy"] or 0) + (p["sell"] or 0))),
                "vol_tilt": _r(tilt(c["vol"], p["vol"])),
                "oi_tilt": _r(tilt(c["oi"], p["oi"])),
                "iv_skew": _r(tilt(c["iv"], p["iv"])),
                "gamma_tilt": _r(tilt(c["gamma"], p["gamma"])),
                "book_tilt": _r((cb - pb) if (cb is not None and pb is not None) else None),
                "prem_cheap": _r(tilt(p["ask"], c["ask"])),
                "participation": sum(x or 0 for x in (c["buy"], c["sell"],
                                                      p["buy"], p["sell"])),
                "ce_path_eff": _r(csh["eff"]) if csh else None,
                "pe_path_eff": _r(psh["eff"]) if psh else None,
                "clean_min": (_r(min(csh["eff"], psh["eff"])) if (csh and psh) else None),
                "ce_slope_pct_min": _r(csh["slope"]) if csh else None,
                "pe_slope_pct_min": _r(psh["slope"]) if psh else None,
                "opposed": (int((csh["net_pct"] > 0) != (psh["net_pct"] > 0))
                            if (csh and psh) else None),
                "divergence_pct": (_r(csh["net_pct"] - psh["net_pct"])
                                   if (csh and psh) else None),
                "ce_fwd_mfe_pct": round(c["mfe"], 3), "pe_fwd_mfe_pct": round(p["mfe"], 3),
                "ce_fwd_mae_pct": round(c["mae"], 3), "pe_fwd_mae_pct": round(p["mae"], 3),
                "ce_fwd_end_pct": round(c["end"], 3), "pe_fwd_end_pct": round(p["end"], 3),
                "ce_better": int(c["mfe"] >= p["mfe"]),
                "best_mfe_pct": round(max(c["mfe"], p["mfe"]), 3),
            })
            w.writerow(row)
            n += 1
    return n


def _r(v, nd=4):
    return round(v, nd) if v is not None else None


with open(OUT, "w", newline="") as fh:
    w = csv.DictWriter(fh, fieldnames=COLS, extrasaction="ignore")
    w.writeheader()
    total = 0
    for tape, label in TAPES:
        k = build(tape, label, w)
        print("%s: %d rows" % (label, k))
        total += k
print("wrote %s  rows=%d  cols=%d" % (OUT, total, len(COLS)))
