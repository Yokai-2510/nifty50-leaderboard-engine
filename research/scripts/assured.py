"""Which metrics predict, and what does "only when assured" actually cost?

Three option sessions now: 08-10 (chain tape), 08-11 and 08-12 (full tick).
They differ in character, which is what makes them useful together --
08-10 reverted, 08-11 trended, and 08-12 was mixed.

Two questions, scored separately because a metric can answer one and not the
other, and both with AUC because the sessions have very different CE/PE base
rates:

    MAGNITUDE  AUC(|metric|)  top option movers vs the field
    DIRECTION  AUC( metric )  CE-better vs PE-better

Then the question that actually matters for a strategy that should only fire
when it is sure: PRECISION. For each gate and each conjunction of gates, how
many symbols pass, and what fraction of those go on to make the target move?
AUC says a metric ranks; precision says whether acting on it is safe.

Target is the ATM option, ask in / bid out, forward to the end of the tape.
"""
import csv
import sys
import collections
import datetime

MARKS = (30, 60, 90)
TOP_N = 12
HIT = 10.0        # a signal "worked" if the ATM option gained this much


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
            op[(sym, side, k)].append((
                dt, f(r.get("ltp")), f(r.get("bid")), f(r.get("ask")),
                f(r.get("bid_qty")), f(r.get("ask_qty")), f(r.get("oi")),
                f(r.get("iv")), f(r.get("buy_vol")), f(r.get("sell_vol")),
                f(r.get("volume"))))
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
    tt = abs(a) + abs(b)
    return ((a - b) / tt) if tt else None


def session(tape, label):
    op, strikes, spot = load(tape)
    out = {}

    def atm(sym, side, sp):
        ks = strikes.get((sym, side))
        return min(ks, key=lambda x: abs(x - sp)) if (ks and sp) else None

    def fwd(sym, side, sp, mark):
        k = atm(sym, side, sp)
        ser = op.get((sym, side, k)) if k else None
        if not ser:
            return None
        a_in = at(ser, mark, 3) or at(ser, mark, 1)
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
        rows = {}
        for s in sorted(spot):
            sp = at([(d, p) for d, p in spot[s]], mark, 1)
            if not sp:
                continue
            ce, pe = fwd(s, "CE", sp, mark), fwd(s, "PE", sp, mark)
            if ce is None or pe is None:
                continue
            d = {}
            ok = True
            for side in ("CE", "PE"):
                k = atm(s, side, sp)
                ser = op.get((s, side, k)) if k else None
                if not ser:
                    ok = False
                    break
                first = next((x[1] for x in ser if x[1]), None)
                cur = at(ser, mark, 1)
                d[side] = {
                    "ltp": cur, "bid": at(ser, mark, 2), "ask": at(ser, mark, 3),
                    "bq": at(ser, mark, 4), "aq": at(ser, mark, 5),
                    "oi": at(ser, mark, 6), "iv": at(ser, mark, 7),
                    "buy": at(ser, mark, 8), "sell": at(ser, mark, 9),
                    "vol": at(ser, mark, 10),
                    "ret": (((cur - first) / first * 100.0) if (cur and first) else None)}
            if not ok:
                continue
            c, p = d["CE"], d["PE"]
            m = {}

            def spr(x):
                if x["bid"] and x["ask"] and x["ask"] >= x["bid"]:
                    mid = (x["bid"] + x["ask"]) / 2
                    return ((x["ask"] - x["bid"]) / mid * 100) if mid else None
                return None

            cs, ps = spr(c), spr(p)
            if cs is not None and ps is not None:
                m["spread_avg"] = (cs + ps) / 2
            m["prem_div"] = ((c["ret"] or 0) - (p["ret"] or 0))
            m["ret_tilt"] = tilt(c["ret"], p["ret"])
            m["aggr_tilt"] = tilt((c["buy"] or 0) - (c["sell"] or 0),
                                  (p["buy"] or 0) - (p["sell"] or 0))
            m["part_tilt"] = tilt((c["buy"] or 0) + (c["sell"] or 0),
                                  (p["buy"] or 0) + (p["sell"] or 0))
            m["vol_tilt"] = tilt(c["vol"], p["vol"])
            m["iv_skew"] = tilt(c["iv"], p["iv"])
            m["oi_tilt"] = tilt(c["oi"], p["oi"])

            def bi(x):
                if x["bq"] is None or x["aq"] is None:
                    return None
                t = x["bq"] + x["aq"]
                return ((x["bq"] - x["aq"]) / t) if t else None

            a_, b_ = bi(c), bi(p)
            m["book_tilt"] = (a_ - b_) if (a_ is not None and b_ is not None) else None
            # total option participation, both sides -- a magnitude candidate
            tot = sum(x or 0 for x in (c["buy"], c["sell"], p["buy"], p["sell"]))
            m["participation"] = tot
            # stock drive from the option tape's own spot series
            seq = [p_ for d_, p_ in spot[s] if d_ <= mark]
            if len(seq) > 3 and seq[0]:
                m["drive"] = (seq[-1] - seq[0]) / seq[0] * 100.0
            rows[s] = {"m": m, "ce": ce, "pe": pe, "best": max(ce, pe),
                       "ce_better": 1 if ce >= pe else 0}
        out[mark] = rows
    return out


SESSIONS = {}
for tape, label in [(a, b) for a, b in zip(sys.argv[1::2], sys.argv[2::2])]:
    SESSIONS[label] = session(tape, label)
    print("loaded %s" % label)

KEYS = ["spread_avg", "prem_div", "ret_tilt", "aggr_tilt", "part_tilt",
        "vol_tilt", "iv_skew", "oi_tilt", "book_tilt", "participation", "drive"]
labels = sorted(SESSIONS)

for mark in MARKS:
    print()
    print("=" * 78)
    print("=== +%ds ===" % mark)
    base = {}
    for l in labels:
        rows = SESSIONS[l].get(mark) or {}
        if rows:
            base[l] = 100.0 * sum(r["ce_better"] for r in rows.values()) / len(rows)
    print("CE-better base rate: %s" %
          "  ".join("%s %.0f%%" % (l, base.get(l, 0)) for l in labels))
    print("   %-14s %s" % ("metric", "   ".join("%-16s" % l for l in labels)))
    print("   %-14s %s" % ("", "   ".join("%-16s" % "mag / dir" for _ in labels)))
    for k in KEYS:
        cells, mags, dirs = [], [], []
        for l in labels:
            rows = SESSIONS[l].get(mark) or {}
            if not rows:
                cells.append("%-16s" % "-")
                continue
            ranked = sorted(rows, key=lambda s: -rows[s]["best"])
            top, rest = set(ranked[:TOP_N]), set(ranked[TOP_N:])
            vt = [rows[s]["m"][k] for s in top if rows[s]["m"].get(k) is not None]
            vr = [rows[s]["m"][k] for s in rest if rows[s]["m"].get(k) is not None]
            vc = [rows[s]["m"][k] for s in rows if rows[s]["m"].get(k) is not None
                  and rows[s]["ce_better"] == 1]
            vp = [rows[s]["m"][k] for s in rows if rows[s]["m"].get(k) is not None
                  and rows[s]["ce_better"] == 0]
            mag = auc([abs(x) for x in vt], [abs(x) for x in vr]) if (len(vt) >= 6 and len(vr) >= 12) else None
            dr = auc(vc, vp) if (len(vc) >= 6 and len(vp) >= 6) else None
            if mag is None or dr is None:
                cells.append("%-16s" % "-")
                continue
            cells.append("%-16s" % ("%.2f / %.2f" % (mag, dr)))
            mags.append(mag)
            dirs.append(dr)
        flag = ""
        if len(mags) == 3:
            if all(m > .60 for m in mags):
                flag += "  MAG holds"
            elif all(m < .40 for m in mags):
                flag += "  MAG holds INVERTED"
        if len(dirs) == 3:
            if all(d > .60 for d in dirs):
                flag += "  DIR holds"
            elif all(d < .40 for d in dirs):
                flag += "  DIR holds INVERTED"
            elif max(dirs) - min(dirs) > .25:
                flag += "  !! dir unstable"
        print("   %-14s %s%s" % (k, "   ".join(cells), flag))
