"""ATM vs OTM: which strike should ODC actually buy?

The live config uses strike_offset=1, one strike out of the money. On 2026-08-12
that put ODC into an ONGC 245 CE at a premium of 2.74 with spot at 241 -- an
option where one 0.05 tick is 1.8% of the position.

This prices every strike from ATM-2 to ATM+2 for each real entry, ask in and bid
out, from the tick tape. Same entry instant, same direction; the only thing that
varies is which strike was bought.
"""
import csv
import sys
import collections
import datetime

TAPE = sys.argv[1]
DAY = sys.argv[2]
# symbol, side, seconds after 09:15 when the engine locked
ENTRIES = [tuple(x.split(":")) for x in sys.argv[3:]]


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
        ts = f(r.get("recv_ts"))
        if ts is None:
            continue
        if t0 is None:
            d = datetime.datetime.fromtimestamp(ts).date()
            t0 = datetime.datetime.combine(d, datetime.time(9, 15, 0)).timestamp()
        dt = ts - t0
        if dt < 0:
            continue
        k, sym = r.get("kind"), r.get("symbol")
        if k == "EQ":
            p = f(r.get("ltp"))
            if p:
                spot[sym].append((dt, p))
        elif k in ("CE", "PE"):
            st = f(r.get("strike"))
            if st is None:
                continue
            strikes[(sym, k)].add(st)
            op[(sym, k, st)].append((dt, f(r.get("ltp")), f(r.get("bid1")),
                                     f(r.get("ask1")), f(r.get("delta"))))

for key in op:
    op[key].sort()
for s in spot:
    spot[s].sort()


def at(ser, t, i):
    v = None
    for row in ser:
        if row[0] > t:
            break
        if row[i] is not None:
            v = row[i]
    return v


def spot_at(sym, t):
    v = None
    for d, p in spot.get(sym, []):
        if d > t:
            break
        v = p
    return v


print("=== %s: what each strike would have done ===" % DAY)
print("offset is in STRIKE STEPS from ATM, signed toward OTM for the side held")
print()
agg = collections.defaultdict(list)

for sym, side, tstr in ENTRIES:
    t = float(tstr)
    sp = spot_at(sym, t)
    ks = sorted(strikes.get((sym, side)) or [])
    if not sp or not ks:
        print("%-10s %-3s  no data" % (sym, side))
        continue
    atm = min(ks, key=lambda x: abs(x - sp))
    i_atm = ks.index(atm)
    print("%-10s %-3s  spot %.2f  ATM %g  (%d strikes)" % (sym, side, sp, atm, len(ks)))
    print("   %-8s %-8s %8s %8s %8s %8s %8s %8s" %
          ("offset", "strike", "delta", "ask in", "spread%", "MFE", "MAE", "at end"))
    for off in (-2, -1, 0, 1, 2):
        # positive offset = further OTM: higher strike for CE, lower for PE
        idx = i_atm + (off if side == "CE" else -off)
        if idx < 0 or idx >= len(ks):
            continue
        k = ks[idx]
        ser = op.get((sym, side, k)) or []
        if not ser:
            continue
        ask = at(ser, t, 3) or at(ser, t, 1)
        bid = at(ser, t, 2)
        dl = at(ser, t, 4)
        if not ask:
            continue
        spr = ((ask - bid) / ((ask + bid) / 2) * 100) if (bid and ask > bid) else None
        best = last = None
        for row in ser:
            if row[0] < t:
                continue
            b = row[2] or row[1]
            if b is None:
                continue
            last = b
            best = b if best is None else max(best, b)
        worst = None
        for row in ser:
            if row[0] < t:
                continue
            b = row[2] or row[1]
            if b is None:
                continue
            worst = b if worst is None else min(worst, b)
        if best is None:
            continue
        mfe = (best - ask) / ask * 100
        mae = (worst - ask) / ask * 100
        end = (last - ask) / ask * 100
        tag = "  <-- LIVE" if off == 1 else ("  (ATM)" if off == 0 else "")
        print("   %-8s %-8g %8s %8.2f %8s %+7.1f%% %+7.1f%% %+7.1f%%%s"
              % ("%+d" % off, k, ("%.3f" % dl) if dl else "-", ask,
                 ("%.2f" % spr) if spr is not None else "-", mfe, mae, end, tag))
        agg[off].append((mfe, mae, end, ask))
    print()

print("=== pooled across these entries ===")
print("   %-8s %4s %9s %9s %9s %10s" %
      ("offset", "n", "meanMFE", "meanMAE", "mean end", "mean ask"))
for off in sorted(agg):
    v = agg[off]
    n = len(v)
    tag = "  <-- LIVE" if off == 1 else ("  (ATM)" if off == 0 else "")
    print("   %-8s %4d %+8.1f%% %+8.1f%% %+8.1f%% %10.2f%s"
          % ("%+d" % off, n, sum(x[0] for x in v) / n, sum(x[1] for x in v) / n,
             sum(x[2] for x in v) / n, sum(x[3] for x in v) / n, tag))
