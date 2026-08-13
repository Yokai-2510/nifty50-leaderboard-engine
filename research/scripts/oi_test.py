"""Is O_oi_tilt a real intraday signal, or a static per-symbol bias?

O_oi_tilt is the LEVEL of CE open interest against PE open interest, and open
interest is carried across days. A level that barely moves intraday can still
score 0.6-0.7 AUC simply because some symbols persistently have more call OI
and those symbols persistently favour calls -- which is a fixed cross-sectional
bias, not a signal about today.

The discriminating test: compare the LEVEL against the CHANGE since the open.
If only the level scores, it is a bias and must not drive direction.
Also compares each day's tilt against the other day's, since a static bias
would be nearly identical across sessions.
"""
import csv
import sys
import collections
import datetime

MARKS = (30, 45, 60, 90)
TOP_N = 12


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
            if dt < 0:
                continue
            sym, side, k = r.get("symbol"), r.get("side"), f(r.get("strike"))
            if side not in ("CE", "PE") or k is None:
                continue
            strikes[(sym, side)].add(k)
            sp = f(r.get("spot"))
            if sp:
                spot[sym].append((dt, sp))
            op[(sym, side, k)].append((dt, f(r.get("ltp")), f(r.get("bid")),
                                       f(r.get("oi"))))
    for k in op:
        op[k].sort()
    for s in spot:
        spot[s].sort()
    return op, strikes, spot


def at(ser, t, i):
    v = None
    for row in ser:
        if row[0] > t:
            break
        if row[i] is not None:
            v = row[i]
    return v


def tilt(a, b):
    if a is None or b is None:
        return None
    t = abs(a) + abs(b)
    return ((a - b) / t) if t else None


store = {}
for tape, label in [(a, b) for a, b in zip(sys.argv[1::2], sys.argv[2::2])]:
    op, strikes, spot = load(tape)

    def atm(sym, side, sp):
        ks = strikes.get((sym, side))
        return min(ks, key=lambda x: abs(x - sp)) if (ks and sp) else None

    def fwd(sym, side, sp, mark):
        k = atm(sym, side, sp)
        ser = op.get((sym, side, k)) if k else None
        if not ser:
            return None
        a_in = at(ser, mark, 2) or at(ser, mark, 1)
        if not a_in:
            return None
        best = None
        for row in ser:
            if row[0] < mark:
                continue
            b = row[2] or row[1]
            if b is not None:
                best = b if best is None else max(best, b)
        return ((best - a_in) / a_in * 100.0) if best else None

    for mark in MARKS:
        lvl, chg, tg, syms = {}, {}, {}, []
        for s in sorted(spot):
            sp = at([(d, p, None, None) for d, p in spot[s]], mark, 1)
            if not sp:
                continue
            ce, pe = fwd(s, "CE", sp, mark), fwd(s, "PE", sp, mark)
            if ce is None or pe is None:
                continue
            o = {}
            ok = True
            for side in ("CE", "PE"):
                k = atm(s, side, sp)
                ser = op.get((s, side, k)) if k else None
                if not ser:
                    ok = False
                    break
                first = next((x[3] for x in ser if x[3]), None)
                cur = at(ser, mark, 3)
                o[side] = (cur, first)
            if not ok or any(v[0] is None or v[1] is None for v in o.values()):
                continue
            lvl[s] = tilt(o["CE"][0], o["PE"][0])
            dce, dpe = o["CE"][0] - o["CE"][1], o["PE"][0] - o["PE"][1]
            chg[s] = tilt(dce, dpe)
            tg[s] = 1 if ce >= pe else 0
            syms.append(s)
        if len(syms) < 25:
            continue
        for name, d in (("oi_LEVEL", lvl), ("oi_CHANGE", chg)):
            a = [d[s] for s in syms if d.get(s) is not None and tg[s] == 1]
            b = [d[s] for s in syms if d.get(s) is not None and tg[s] == 0]
            if len(a) >= 8 and len(b) >= 8:
                store[(label, mark, name)] = auc(a, b)
        store[(label, mark, "_lvl_vals")] = dict(lvl)

labels = sorted(set(k[0] for k in store))
print("=== direction AUC: OI level vs OI change since open ===")
print("%-6s %-12s %s" % ("mark", "metric", "  ".join("%-10s" % l for l in labels)))
for mark in MARKS:
    for name in ("oi_LEVEL", "oi_CHANGE"):
        cells = []
        for l in labels:
            v = store.get((l, mark, name))
            cells.append("%-10s" % (("%.2f" % v) if v is not None else "-"))
        print("%-6s %-12s %s" % ("+%ds" % mark, name, "  ".join(cells)))
    print()

# how static is the level between the two sessions?
if len(labels) == 2:
    a = store.get((labels[0], 60, "_lvl_vals")) or {}
    b = store.get((labels[1], 60, "_lvl_vals")) or {}
    common = [s for s in a if s in b and a[s] is not None and b[s] is not None]
    if len(common) > 10:
        xa = [a[s] for s in common]
        xb = [b[s] for s in common]
        ma, mb = sum(xa) / len(xa), sum(xb) / len(xb)
        num = sum((x - ma) * (y - mb) for x, y in zip(xa, xb))
        da = sum((x - ma) ** 2 for x in xa) ** .5
        db = sum((y - mb) ** 2 for y in xb) ** .5
        r = num / (da * db) if da and db else 0
        same = sum(1 for x, y in zip(xa, xb) if (x > 0) == (y > 0))
        print("=== how static is the OI LEVEL tilt across the two sessions? ===")
        print("  symbols in both: %d" % len(common))
        print("  correlation of per-symbol tilt: r = %.3f" % r)
        print("  same sign on both days: %d of %d (%.0f%%)"
              % (same, len(common), 100.0 * same / len(common)))
        print()
        if r > 0.8:
            print("  VERDICT: the level is essentially fixed per symbol. Its AUC is a")
            print("  static cross-sectional bias, NOT a read on today's direction.")
        elif r > 0.5:
            print("  VERDICT: largely static; treat any edge as mostly structural.")
        else:
            print("  VERDICT: the level does move between sessions, so its AUC is not")
            print("  purely a fixed bias.")
