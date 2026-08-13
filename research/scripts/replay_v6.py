"""Replay ODC v6 against the recorded sessions, driving the real module.

Feeds each chain tape through compute_scan scan by scan, exactly as the engine
would, applies the live slot rules, and prices every entry off the tape --
ask in, bid out, on the strike the config would actually buy.

This is the number that decides whether v6 ships.
"""
import csv
import sys
import collections
import datetime
import importlib.util

MOD = sys.argv[1]
TAPES = [(a, b) for a, b in zip(sys.argv[2::2], sys.argv[3::2])]
WINDOW = 600.0
FWD = 540.0
MAX_STOCKS = 4
MIN_CONFIRM = 2
CFG = {
    "require_real_open": False,      # tapes carry no stock ltt
    "observation_seconds": 90,
    "min_premium_points": 6,
    "clean_min": 0.40,
    "divergence_min_pct": 8.0,
    "lead_slope_min_pct_min": 3.0,
    "max_option_spread_pct": 1.5,
    "min_premium": 5.0,
}

spec = importlib.util.spec_from_file_location("odc", MOD)
odc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(odc)


def f(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def run(tape, label):
    t0 = None
    scans = collections.defaultdict(dict)      # bucket -> (sym,side) -> row
    spot = collections.defaultdict(list)
    op = collections.defaultdict(list)
    strikes = collections.defaultdict(set)
    with open(tape, newline="") as fh:
        for r in csv.DictReader(fh):
            ts = f(r.get("ts"))
            if ts is None:
                continue
            if t0 is None:
                d = datetime.datetime.fromtimestamp(ts).date()
                t0 = datetime.datetime.combine(d, datetime.time(9, 15, 0)).timestamp()
            dt = ts - t0
            if dt < 0 or dt > WINDOW + FWD:
                continue
            s, sd, k = r.get("symbol"), r.get("side"), f(r.get("strike"))
            if sd not in ("CE", "PE") or k is None:
                continue
            strikes[(s, sd)].add(k)
            sp = f(r.get("spot"))
            if sp:
                spot[s].append((dt, sp))
            op[(s, sd, k)].append((dt, f(r.get("ltp")), f(r.get("bid")), f(r.get("ask"))))
            if dt <= WINDOW:
                scans[round(dt / 5.0) * 5][(s, sd, k)] = r
    for k in op:
        op[k].sort()
    for s in spot:
        spot[s].sort()

    def spot_at(s, t):
        v = None
        for d, p in spot.get(s, []):
            if d > t:
                break
            v = p
        return v

    def atm(s, sd, sp):
        ks = strikes.get((s, sd))
        return min(ks, key=lambda x: abs(x - sp)) if (ks and sp) else None

    def quote(s, sd, sp, t):
        k = atm(s, sd, sp)
        ser = op.get((s, sd, k)) if k else None
        if not ser:
            return None, None, None
        bid = ask = ltp = None
        for d, l, b, a in ser:
            if d > t:
                break
            if b:
                bid = b
            if a:
                ask = a
            if l:
                ltp = l
        spr = (((ask - bid) / ((ask + bid) / 2)) * 100) if (bid and ask and ask > bid) else None
        return spr, ltp, ask

    tracker, entered = {}, {}
    syms = sorted(spot)
    for b in sorted(scans):
        stocks, flow = {}, {}
        for s in syms:
            sp = spot_at(s, b)
            if not sp:
                continue
            ce_spr, ce_ltp, _ = quote(s, "CE", sp, b)
            pe_spr, pe_ltp, _ = quote(s, "PE", sp, b)
            first = spot[s][0][1]
            stocks[s] = {"ltp": sp, "open": first, "prev_close": first * 0.99,
                         "volume": 1, "ltt": None}
            flow[s] = {"dv": 0, "ce_spread": ce_spr, "pe_spread": pe_spr,
                       "ce_ltp": ce_ltp, "pe_ltp": pe_ltp}
        cfg = dict(CFG)
        cfg["now_epoch"] = t0 + b
        scan = odc.compute_scan(stocks, flow, {}, tracker, MIN_CONFIRM, cfg)
        if len(entered) >= MAX_STOCKS:
            continue
        cands = sorted((r for r in scan.values()
                        if r["locked"] and r["symbol"] not in entered),
                       key=lambda r: -float(r.get("q_score") or 0))
        for row in cands:
            if len(entered) >= MAX_STOCKS:
                break
            entered[row["symbol"]] = (b, row)

    res = []
    for s, (b, row) in sorted(entered.items(), key=lambda kv: kv[1][0]):
        sd = "CE" if row["direction"] > 0 else "PE"
        sp = spot_at(s, b)
        k = atm(s, sd, sp)
        ser = op.get((s, sd, k)) or []
        _, _, ask = quote(s, sd, sp, b)
        if not ask:
            continue
        best = worst = last = None
        for d, l, bd, a in ser:
            if d < b or d > b + FWD:
                continue
            v = bd or l
            if v is None:
                continue
            last = v
            best = v if best is None else max(best, v)
            worst = v if worst is None else min(worst, v)
        if best is None:
            continue
        res.append({"day": label, "sym": s, "side": sd, "t": b, "ask": ask,
                    "mfe": (best - ask) / ask * 100,
                    "mae": (worst - ask) / ask * 100,
                    "end": (last - ask) / ask * 100,
                    "clean": row["clean"], "div": row["divergence"],
                    "slope": row["lead_slope"], "spr": row["opt_spread"],
                    "drive": row["ret_pct"]})
    return res


ALL = []
for tape, label in TAPES:
    r = run(tape, label)
    print("%s: %d entries" % (label, len(r)))
    ALL += r

print()
if not ALL:
    print("=== v6 takes NO entries on any recorded session ===")
    print("    Thresholds are too tight to trade. Do not ship as-is.")
    sys.exit(0)

print("=== every entry v6 would have taken ===")
print("   %-8s %-12s %-3s %6s %7s %7s %7s %6s %8s %8s %8s"
      % ("day", "symbol", "sd", "fire", "clean", "diverg", "slope", "spr%",
         "MFE", "MAE", "at end"))
for r in ALL:
    print("   %-8s %-12s %-3s %5.0fs %7.2f %+6.1f%% %+6.1f %5.2f %+7.1f%% %+7.1f%% %+7.1f%%"
          % (r["day"], r["sym"], r["side"], r["t"], r["clean"], r["div"],
             r["slope"], r["spr"] or 0, r["mfe"], r["mae"], r["end"]))

n = len(ALL)
mfe = sorted(r["mfe"] for r in ALL)
end = sorted(r["end"] for r in ALL)
print()
print("   n=%d over %d sessions" % (n, len(set(r["day"] for r in ALL))))
print("   mean MFE %+.1f%%   median %+.1f%%   >=10%%: %.0f%%   >=20%%: %.0f%%"
      % (sum(mfe) / n, mfe[n // 2],
         100.0 * sum(1 for x in mfe if x >= 10) / n,
         100.0 * sum(1 for x in mfe if x >= 20) / n))
print("   mean MAE %+.1f%%   worst %+.1f%%"
      % (sum(r["mae"] for r in ALL) / n, min(r["mae"] for r in ALL)))
print("   hold to +9min: mean %+.1f%%  median %+.1f%%  win %.0f%%"
      % (sum(end) / n, end[n // 2], 100.0 * sum(1 for x in end if x > 0) / n))


def sim(r, stop=15, act=5, dist=5):
    return max(-stop, min(r["mfe"] - dist, r["end"]) if r["mfe"] >= act else r["end"])


sims = [sim(r) for r in ALL]
print("   with stop -15 / arm +5 / trail 5pp: mean %+.1f%%  win %.0f%%"
      % (sum(sims) / n, 100.0 * sum(1 for x in sims if x > 0) / n))
print()
print("   per day: %s" % "  ".join(
    "%s n=%d mean %+.1f%%" % (d, len([r for r in ALL if r["day"] == d]),
                              sum(r["mfe"] for r in ALL if r["day"] == d)
                              / max(1, len([r for r in ALL if r["day"] == d])))
    for d in sorted(set(r["day"] for r in ALL))))
