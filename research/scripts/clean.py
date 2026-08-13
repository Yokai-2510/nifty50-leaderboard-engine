"""Clean divergence: CE climbing smoothly while PE bleeds.

Everything measured so far has been the STOCK's behaviour -- drive, path
efficiency, realised vol -- scored at an instant. This measures the OPTION
PREMIUM PATHS instead, and specifically their shape:

    OPPOSITION   CE and PE must move in OPPOSITE directions. Both rising is
                 volatility repricing and both falling is theta; neither is
                 direction. This is the single hard requirement.

    CLEANLINESS  path efficiency of each premium series -- |net| / total
                 distance travelled. 1.0 is a straight line, 0.2 is chop that
                 happens to end somewhere. Computed on the OPTION, not the
                 stock, because a stock can grind sideways while its calls bid
                 up steadily, and that is the thing worth buying.

    SLOPE        how fast, in % of premium per minute.

The composite is min(eff_ce, eff_pe) -- both legs must be clean, since a
smooth CE against a thrashing PE is not the pattern -- gated on opposition and
signed by the CE direction.

Scored against the same target as everything else: the ATM option on the
chosen side, ask in / bid out, forward to a common horizon.
"""
import csv
import sys
import collections
import datetime

MARK = int(sys.argv[1]) if len(sys.argv) > 1 else 90
FWD = 540.0
TAPES = [(a, b) for a, b in zip(sys.argv[2::2], sys.argv[3::2])]


def f(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def auc(a, b):
    p = w = 0
    for x in a:
        for y in b:
            p += 1
            if x > y:
                w += 1
            elif x == y:
                w += 0.5
    return (w / p) if p else None


def shape(series):
    """(net% , efficiency, slope %/min) of a premium path"""
    pts = [(t, p) for t, p in series if p and p > 0]
    if len(pts) < 6:
        return None
    first, last = pts[0][1], pts[-1][1]
    dist = 0.0
    prev = first
    for _, p in pts:
        dist += abs(p - prev)
        prev = p
    net = last - first
    eff = (abs(net) / dist) if dist > 0 else None
    span = pts[-1][0] - pts[0][0]
    slope = (net / first * 100.0) / (span / 60.0) if (span > 0 and first) else None
    return {"net_pct": net / first * 100.0, "eff": eff, "slope": slope,
            "first": first, "last": last}


def build(tape, label):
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
            if dt < 0 or dt > MARK + FWD:
                continue
            s, sd, k = r.get("symbol"), r.get("side"), f(r.get("strike"))
            if sd not in ("CE", "PE") or k is None:
                continue
            strikes[(s, sd)].add(k)
            sp = f(r.get("spot"))
            if sp:
                spot[s].append((dt, sp))
            op[(s, sd, k)].append((dt, f(r.get("ltp")), f(r.get("bid")),
                                   f(r.get("ask"))))
    for k in op:
        op[k].sort()
    for s in spot:
        spot[s].sort()

    rows = {}
    for s in sorted(spot):
        seq = [(d, p) for d, p in spot[s] if d <= MARK]
        if len(seq) < 5 or not seq[0][1]:
            continue
        sp, o = seq[-1][1], seq[0][1]
        legs, fwd_out = {}, {}
        ok = True
        for sd in ("CE", "PE"):
            ks = strikes.get((s, sd))
            if not ks:
                ok = False
                break
            k = min(ks, key=lambda x: abs(x - sp))
            ser = op.get((s, sd, k)) or []
            # LTP drives the shape: bid can be absent in the first seconds,
            # and a missing bid would read as a collapse. ask/bid are used only
            # for entry and exit pricing.
            early = [(t, l) for t, l, b, a in ser if t <= MARK and l]
            sh = shape(early)
            if not sh:
                ok = False
                break
            ask = None
            for t, l, b, a in ser:
                if t > MARK:
                    break
                if a:
                    ask = a
                elif l:
                    ask = l
            if not ask:
                ok = False
                break
            best = None
            for t, l, b, a in ser:
                if t < MARK:
                    continue
                v = b or l
                if v is not None:
                    best = v if best is None else max(best, v)
            if best is None:
                ok = False
                break
            legs[sd] = sh
            legs[sd]["ask"] = ask
            fwd_out[sd] = (best - ask) / ask * 100.0
        if not ok:
            continue
        ce, pe = legs["CE"], legs["PE"]
        opposed = (ce["net_pct"] > 0 and pe["net_pct"] < 0) or \
                  (ce["net_pct"] < 0 and pe["net_pct"] > 0)
        both_up = ce["net_pct"] > 0 and pe["net_pct"] > 0
        both_dn = ce["net_pct"] < 0 and pe["net_pct"] < 0
        clean = min(ce["eff"] or 0, pe["eff"] or 0)
        rows[s] = {
            "ce": ce, "pe": pe, "opposed": opposed,
            "both_up": both_up, "both_dn": both_dn,
            "clean": clean,
            "side": "CE" if ce["net_pct"] >= pe["net_pct"] else "PE",
            "spread_gap": abs(ce["net_pct"] - pe["net_pct"]),
            "out": fwd_out,
            "ce_better": 1 if fwd_out["CE"] >= fwd_out["PE"] else 0,
            "drive": (sp - o) / o * 100.0,
        }
    return rows


SESS = {}
for tape, label in TAPES:
    SESS[label] = build(tape, label)
    print("%s: %d symbols" % (label, len(SESS[label])))
labels = sorted(SESS)
pool = [(l, s, r) for l in labels for s, r in SESS[l].items()]
print("pooled: %d symbol-days   (shape measured over the first %ds)"
      % (len(pool), MARK))

print()
print("=== 1. how often are CE and PE actually OPPOSED? ===")
for l in labels + ["POOLED"]:
    rr = [r for _, _, r in pool] if l == "POOLED" else list(SESS[l].values())
    n = len(rr)
    print("   %-8s opposed %2.0f%%   both up %2.0f%%   both down %2.0f%%"
          % (l, 100.0 * sum(1 for r in rr if r["opposed"]) / n,
             100.0 * sum(1 for r in rr if r["both_up"]) / n,
             100.0 * sum(1 for r in rr if r["both_dn"]) / n))


def outcome(r):
    return r["out"][r["side"]]


print()
print("=== 2. does OPPOSITION alone help? (side = the rising leg) ===")
print("   %-26s %5s %7s %8s %8s %7s %7s"
      % ("group", "n", "WR", "meanRet", "medRet", ">=10%", ">=20%"))
for name, fn in (("all", lambda r: True),
                 ("opposed", lambda r: r["opposed"]),
                 ("both up (vol repricing)", lambda r: r["both_up"]),
                 ("both down (theta)", lambda r: r["both_dn"])):
    sel = [r for _, _, r in pool if fn(r)]
    if not sel:
        continue
    n = len(sel)
    outs = sorted(outcome(r) for r in sel)
    wr = 100.0 * sum(1 for r in sel
                     if (1 if r["side"] == "CE" else 0) == r["ce_better"]) / n
    print("   %-26s %5d %6.0f%% %+7.1f%% %+7.1f%% %6.0f%% %6.0f%%"
          % (name, n, wr, sum(outs) / n, outs[n // 2],
             100.0 * sum(1 for x in outs if x >= 10) / n,
             100.0 * sum(1 for x in outs if x >= 20) / n))

print()
print("=== 3. opposed AND clean: does path quality add anything? ===")
print("   %-26s %5s %7s %8s %8s %7s %7s %s"
      % ("group", "n", "WR", "meanRet", "medRet", ">=10%", ">=20%", "per day"))
for lo in (0.0, 0.3, 0.5, 0.7, 0.85):
    sel = [r for _, _, r in pool if r["opposed"] and r["clean"] >= lo]
    if len(sel) < 4:
        print("   %-26s %5d  (too few)" % ("opposed + clean>=%.2f" % lo, len(sel)))
        continue
    n = len(sel)
    outs = sorted(outcome(r) for r in sel)
    wr = 100.0 * sum(1 for r in sel
                     if (1 if r["side"] == "CE" else 0) == r["ce_better"]) / n
    per = collections.Counter()
    for l, s, r in pool:
        if r["opposed"] and r["clean"] >= lo:
            per[l] += 1
    print("   %-26s %5d %6.0f%% %+7.1f%% %+7.1f%% %6.0f%% %6.0f%% %s"
          % ("opposed + clean>=%.2f" % lo, n, wr, sum(outs) / n, outs[n // 2],
             100.0 * sum(1 for x in outs if x >= 10) / n,
             100.0 * sum(1 for x in outs if x >= 20) / n,
             " ".join("%s:%d" % (l, per[l]) for l in labels)))

print()
print("=== 4. add SPEED: the rising leg must be moving ===")
print("   %-30s %5s %7s %8s %7s %7s %s"
      % ("group", "n", "WR", "meanRet", ">=10%", ">=20%", "per day"))
for lo_c, lo_s in ((0.5, 0), (0.5, 5), (0.5, 10), (0.7, 5), (0.7, 10), (0.7, 20)):
    sel = []
    for l, s, r in pool:
        if not r["opposed"] or r["clean"] < lo_c:
            continue
        lead = r["ce"] if r["side"] == "CE" else r["pe"]
        sl = lead["slope"]
        if sl is None or abs(sl) < lo_s:
            continue
        sel.append((l, r))
    if len(sel) < 4:
        print("   %-30s %5d  (too few)" % ("clean>=%.1f + slope>=%d%%/min" % (lo_c, lo_s), len(sel)))
        continue
    n = len(sel)
    outs = sorted(outcome(r) for _, r in sel)
    wr = 100.0 * sum(1 for _, r in sel
                     if (1 if r["side"] == "CE" else 0) == r["ce_better"]) / n
    per = collections.Counter(l for l, _ in sel)
    print("   %-30s %5d %6.0f%% %+7.1f%% %6.0f%% %6.0f%% %s"
          % ("clean>=%.1f + slope>=%d%%/min" % (lo_c, lo_s), n, wr,
             sum(outs) / n, 100.0 * sum(1 for x in outs if x >= 10) / n,
             100.0 * sum(1 for x in outs if x >= 20) / n,
             " ".join("%s:%d" % (l, per[l]) for l in labels)))

print()
print("=== 5. the cleanest opposed setups, and what they did ===")
cands = [(r["clean"], l, s, r) for l, s, r in pool if r["opposed"]]
cands.sort(reverse=True)
print("   %-8s %-12s %-3s %6s %8s %8s %9s %9s %9s"
      % ("day", "symbol", "sd", "clean", "ceNet", "peNet", "slope", "drive", "fwdMFE"))
for cl, l, s, r in cands[:20]:
    lead = r["ce"] if r["side"] == "CE" else r["pe"]
    print("   %-8s %-12s %-3s %6.2f %+7.1f%% %+7.1f%% %+8.1f %+8.2f%% %+8.1f%%"
          % (l, s, r["side"], cl, r["ce"]["net_pct"], r["pe"]["net_pct"],
             lead["slope"] or 0, r["drive"], outcome(r)))
