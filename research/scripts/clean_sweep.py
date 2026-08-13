"""Find the operating point for clean CE/PE divergence.

clean>=0.50 gave WR 83% and median +10.1% at the +90s mark, on six samples.
Six is not a result. This sweeps the observation window, the cleanliness cut,
and whether BOTH legs must be clean or only the leg being bought, and reports
every cell with its per-session split so a rule that only works on one day is
visible as such.

Cleanliness is path efficiency of the premium series: |net| / distance
travelled. 1.0 is a straight line.
"""
import csv
import sys
import collections
import datetime

TAPES = [(a, b) for a, b in zip(sys.argv[1::2], sys.argv[2::2])]
MARKS = (60, 90, 120, 180, 240)
FWD = 540.0


def f(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def shape(pts):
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
            "eff": (abs(net) / dist) if dist > 0 else None,
            "slope": ((net / first * 100.0) / (span / 60.0)) if (span > 0) else None}


def load(tape):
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
            op[(s, sd, k)].append((dt, f(r.get("ltp")), f(r.get("bid")), f(r.get("ask"))))
    for k in op:
        op[k].sort()
    for s in spot:
        spot[s].sort()
    return op, strikes, spot


DATA = {}
for tape, label in TAPES:
    DATA[label] = load(tape)
    print("loaded %s" % label)
labels = sorted(DATA)


def rows_at(label, mark):
    op, strikes, spot = DATA[label]
    out = []
    for s in sorted(spot):
        seq = [(d, p) for d, p in spot[s] if d <= mark]
        if len(seq) < 5 or not seq[0][1]:
            continue
        sp, o = seq[-1][1], seq[0][1]
        legs, fwd, asks = {}, {}, {}
        ok = True
        for sd in ("CE", "PE"):
            ks = strikes.get((s, sd))
            if not ks:
                ok = False
                break
            k = min(ks, key=lambda x: abs(x - sp))
            ser = op.get((s, sd, k)) or []
            sh = shape([(t, l) for t, l, b, a in ser if t <= mark and l])
            if not sh or sh["eff"] is None:
                ok = False
                break
            ask = None
            for t, l, b, a in ser:
                if t > mark:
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
                if t < mark or t > mark + FWD:
                    continue
                v = b or l
                if v is not None:
                    best = v if best is None else max(best, v)
            if best is None:
                ok = False
                break
            legs[sd], asks[sd] = sh, ask
            fwd[sd] = (best - ask) / ask * 100.0
        if not ok:
            continue
        ce, pe = legs["CE"], legs["PE"]
        opposed = (ce["net_pct"] > 0) != (pe["net_pct"] > 0)
        side = "CE" if ce["net_pct"] >= pe["net_pct"] else "PE"
        out.append({
            "day": label, "sym": s, "side": side, "opposed": opposed,
            "clean_both": min(ce["eff"], pe["eff"]),
            "clean_lead": (ce if side == "CE" else pe)["eff"],
            "slope": abs((ce if side == "CE" else pe)["slope"] or 0),
            "gap": abs(ce["net_pct"] - pe["net_pct"]),
            "ret": fwd[side], "other": fwd["PE" if side == "CE" else "CE"],
            "ce_better": 1 if fwd["CE"] >= fwd["PE"] else 0,
            "drive": (sp - o) / o * 100.0,
        })
    return out


def summarise(sel):
    n = len(sel)
    outs = sorted(r["ret"] for r in sel)
    wr = 100.0 * sum(1 for r in sel
                     if (1 if r["side"] == "CE" else 0) == r["ce_better"]) / n
    per = collections.Counter(r["day"] for r in sel)
    return (n, wr, sum(outs) / n, outs[n // 2],
            100.0 * sum(1 for x in outs if x >= 10) / n,
            100.0 * sum(1 for x in outs if x >= 20) / n,
            outs[0], " ".join("%s:%d" % (l, per[l]) for l in labels))


print()
print("=== sweep: window x cleanliness (both legs), opposed only ===")
print("   %-6s %-14s %4s %6s %8s %8s %6s %6s %8s  %s"
      % ("mark", "cut", "n", "WR", "meanRet", "medRet", ">=10%", ">=20%", "worst", "per day"))
best = []
for mark in MARKS:
    allr = []
    for l in labels:
        allr += rows_at(l, mark)
    for cut in (0.30, 0.40, 0.50, 0.60):
        sel = [r for r in allr if r["opposed"] and r["clean_both"] >= cut]
        if len(sel) < 5:
            print("   %-6s %-14s %4d  (too few)" % ("+%ds" % mark, "both>=%.2f" % cut, len(sel)))
            continue
        n, wr, mn, md, h10, h20, worst, per = summarise(sel)
        days = len(set(r["day"] for r in sel))
        print("   %-6s %-14s %4d %5.0f%% %+7.1f%% %+7.1f%% %5.0f%% %5.0f%% %+7.1f%%  %s"
              % ("+%ds" % mark, "both>=%.2f" % cut, n, wr, mn, md, h10, h20, worst, per))
        if days == len(labels) and n >= 8:
            best.append((md, mark, cut, n, wr, mn, h10))

print()
print("=== same, but only the leg being BOUGHT has to be clean ===")
print("   %-6s %-14s %4s %6s %8s %8s %6s %6s %8s  %s"
      % ("mark", "cut", "n", "WR", "meanRet", "medRet", ">=10%", ">=20%", "worst", "per day"))
for mark in MARKS:
    allr = []
    for l in labels:
        allr += rows_at(l, mark)
    for cut in (0.40, 0.50, 0.60, 0.70):
        sel = [r for r in allr if r["opposed"] and r["clean_lead"] >= cut]
        if len(sel) < 5:
            continue
        n, wr, mn, md, h10, h20, worst, per = summarise(sel)
        print("   %-6s %-14s %4d %5.0f%% %+7.1f%% %+7.1f%% %5.0f%% %5.0f%% %+7.1f%%  %s"
              % ("+%ds" % mark, "lead>=%.2f" % cut, n, wr, mn, md, h10, h20, worst, per))

print()
if best:
    best.sort(reverse=True)
    md, mark, cut, n, wr, mn, h10 = best[0]
    print("=== best cell present on every session with n>=8 ===")
    print("   +%ds, both legs clean >= %.2f  ->  n=%d, WR %.0f%%, mean %+.1f%%, "
          "median %+.1f%%, %.0f%% reach +10%%" % (mark, cut, n, wr, mn, md, h10))
else:
    print("=== no cell reached n>=8 while appearing on all three sessions ===")
    print("   The pattern is real but RARE. More sessions are needed before")
    print("   a threshold can be set with any confidence.")

print()
print("=== does the STOCK add anything once the options have spoken? ===")
allr = []
for l in labels:
    allr += rows_at(l, 120)
sel = [r for r in allr if r["opposed"] and r["clean_both"] >= 0.30]
if len(sel) >= 10:
    agree = [r for r in sel
             if (r["drive"] >= 0) == (r["side"] == "CE")]
    disagree = [r for r in sel if (r["drive"] >= 0) != (r["side"] == "CE")]
    for nm, ss in (("stock agrees with the options", agree),
                   ("stock DISAGREES", disagree)):
        if len(ss) >= 3:
            n, wr, mn, md, h10, h20, worst, per = summarise(ss)
            print("   %-32s n=%-3d WR %3.0f%%  mean %+6.1f%%  med %+6.1f%%  %s"
                  % (nm, n, wr, mn, md, per))
