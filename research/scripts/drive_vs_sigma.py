"""Two questions the precision table raised.

1. Why does drive_sigma filter nothing while raw drive does?
   ODC divides the move by the symbol's own tick volatility. An option's payoff
   does not care about a vol-normalised move -- it is roughly delta x the
   ACTUAL percentage move. Normalising makes a quiet stock's small move look
   identical to a volatile stock's large one, and only the second pays.

2. Is +50% simply unreachable, or is the 9-minute horizon the problem?
   Zero of 150 reached it in 9 minutes. 08-10's chain tape runs to 15:35, so it
   can answer how long a big option move actually takes.
"""
import json
import sys
import csv
import collections
import datetime

ROWS = json.load(open("precision_rows.json"))
print("rows: %d" % len(ROWS))


def corr(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    num = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    dx = sum((x - mx) ** 2 for x in xs) ** .5
    dy = sum((y - my) ** 2 for y in ys) ** .5
    return (num / (dx * dy)) if dx and dy else None


print()
print("=== 1. what actually correlates with the option's move? ===")
for k in ("abs_drive", "sigma", "eff", "spread", "prem_agree", "aggr_agree",
          "vol_agree", "participation"):
    pairs = [(r[k], r["mfe"]) for r in ROWS if r.get(k) is not None]
    if len(pairs) < 20:
        continue
    c = corr([p[0] for p in pairs], [p[1] for p in pairs])
    print("   %-14s r = %+.3f   (n=%d)" % (k, c, len(pairs)))

print()
print("=== decile of abs_drive vs option MFE ===")
sel = sorted([r for r in ROWS if r.get("abs_drive") is not None],
             key=lambda r: r["abs_drive"])
step = max(1, len(sel) // 10)
print("   %-16s %5s %10s %10s %8s" % ("abs_drive band", "n", "mean MFE", "med MFE", ">=20%"))
for i in range(0, len(sel), step):
    ch = sel[i:i + step]
    if len(ch) < 5:
        continue
    m = [r["mfe"] for r in ch]
    m.sort()
    print("   %-16s %5d %+9.1f%% %+9.1f%% %7.0f%%"
          % ("%.2f-%.2f%%" % (ch[0]["abs_drive"], ch[-1]["abs_drive"]), len(ch),
             sum(m) / len(m), m[len(m) // 2],
             100.0 * sum(1 for x in m if x >= 20) / len(m)))

print()
print("=== decile of drive_sigma vs option MFE (for contrast) ===")
sel = sorted([r for r in ROWS if r.get("sigma") is not None], key=lambda r: r["sigma"])
step = max(1, len(sel) // 10)
print("   %-16s %5s %10s %10s %8s" % ("sigma band", "n", "mean MFE", "med MFE", ">=20%"))
for i in range(0, len(sel), step):
    ch = sel[i:i + step]
    if len(ch) < 5:
        continue
    m = [r["mfe"] for r in ch]
    m.sort()
    print("   %-16s %5d %+9.1f%% %+9.1f%% %7.0f%%"
          % ("%.0f-%.0f" % (ch[0]["sigma"], ch[-1]["sigma"]), len(ch),
             sum(m) / len(m), m[len(m) // 2],
             100.0 * sum(1 for x in m if x >= 20) / len(m)))

# ---- 2. horizon ----------------------------------------------------------
TAPE = sys.argv[1] if len(sys.argv) > 1 else None
if not TAPE:
    sys.exit(0)


def f(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


t0 = None
op = collections.defaultdict(list)
strikes = collections.defaultdict(set)
spot = collections.defaultdict(list)
with open(TAPE, newline="") as fh:
    for r in csv.DictReader(fh):
        ts = f(r.get("ts"))
        if ts is None:
            continue
        if t0 is None:
            d = datetime.datetime.fromtimestamp(ts).date()
            t0 = datetime.datetime.combine(d, datetime.time(9, 15, 0)).timestamp()
        dt = ts - t0
        if dt < 0:
            continue
        sym, side, k = r.get("symbol"), r.get("side"), f(r.get("strike"))
        if side not in ("CE", "PE") or k is None:
            continue
        strikes[(sym, side)].add(k)
        sp = f(r.get("spot"))
        if sp:
            spot[sym].append((dt, sp))
        op[(sym, side, k)].append((dt, f(r.get("ltp")), f(r.get("bid")), f(r.get("ask"))))
for k in op:
    op[k].sort()
for s in spot:
    spot[s].sort()

print()
print("=== 2. how long does a big option move take? (%s) ===" % TAPE.split("_")[-1])
span = max(x[0] for v in op.values() for x in v)
print("   tape spans %.0f minutes past the open" % (span / 60))

MARK = 60
HOR = (540, 1800, 3600, 7200, 14400, 21600)
res = collections.defaultdict(lambda: collections.Counter())
n_sym = 0
for s in sorted(spot):
    seq = [(d, p) for d, p in spot[s] if d <= MARK]
    if len(seq) < 5 or not seq[0][1]:
        continue
    sp, o = seq[-1][1], seq[0][1]
    drive = (sp - o) / o * 100.0
    side = "CE" if drive >= 0 else "PE"
    ks = strikes.get((s, side))
    if not ks:
        continue
    k = min(ks, key=lambda x: abs(x - sp))
    ser = op.get((s, side, k)) or []
    ask = None
    for row in ser:
        if row[0] > MARK:
            break
        if row[3] is not None:
            ask = row[3]
        elif row[1] is not None:
            ask = row[1]
    if not ask:
        continue
    n_sym += 1
    for h in HOR:
        best = None
        for row in ser:
            if row[0] < MARK or row[0] > MARK + h:
                continue
            b = row[2] or row[1]
            if b is not None:
                best = b if best is None else max(best, b)
        if best is None:
            continue
        m = (best - ask) / ask * 100.0
        res[h]["sum"] += m
        res[h]["n"] += 1
        for t in (20, 30, 50, 100):
            if m >= t:
                res[h]["h%d" % t] += 1

print("   %-12s %5s %10s %8s %8s %8s %8s" %
      ("horizon", "n", "mean MFE", ">=20%", ">=30%", ">=50%", ">=100%"))
for h in HOR:
    c = res[h]
    if not c["n"]:
        continue
    print("   %-12s %5d %+9.1f%% %7.0f%% %7.0f%% %7.0f%% %7.0f%%"
          % ("%.0f min" % (h / 60), c["n"], c["sum"] / c["n"],
             100.0 * c["h20"] / c["n"], 100.0 * c["h30"] / c["n"],
             100.0 * c["h50"] / c["n"], 100.0 * c["h100"] / c["n"]))
