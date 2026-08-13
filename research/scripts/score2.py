"""Base-rate-invariant scoring of every candidate metric, across both option
sessions.

The earlier direction numbers were raw accuracy of sign(metric) against the
better side, which is dominated by the session's base rate: on 08-10 CE was the
better side for ~80% of symbols and on 08-11 it was ~35%, so an always-positive
metric scored 80% on one day and 35% on the other while carrying no information
at all.

Both scores here are AUC, which is invariant to class balance:
  MAG  AUC(|metric|)  separating the day's top option movers from the field
  DIR  AUC( metric )  separating CE-better symbols from PE-better symbols
       0.5 = useless, >0.5 = high value means buy the call, <0.5 = inverted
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
            op[(sym, side, k)].append((
                dt, f(r.get("ltp")), f(r.get("bid")), f(r.get("ask")),
                f(r.get("bid_qty")), f(r.get("ask_qty")), f(r.get("oi")),
                f(r.get("iv")), f(r.get("buy_vol")), f(r.get("sell_vol")),
                f(r.get("gamma")), f(r.get("volume"))))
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
        if len(row) > i and row[i] is not None:
            v = row[i]
    return v


def tilt(a, b):
    if a is None or b is None:
        return None
    t = abs(a) + abs(b)
    return ((a - b) / t) if t else None


KEYS = ["O_prem_div", "O_ret_tilt", "O_aggr_tilt", "O_part_tilt", "O_book_tilt",
        "O_oi_tilt", "O_iv_skew", "O_gamma_tilt", "O_spread_avg", "O_vol_tilt",
        "O_bid_tilt"]

results = {}
for tape, label in [(a, b) for a, b in zip(sys.argv[1::2], sys.argv[2::2])]:
    op, strikes, spot = load(tape)
    syms = sorted(spot)

    def atm(sym, side, sp):
        ks = strikes.get((sym, side))
        return min(ks, key=lambda x: abs(x - sp)) if (ks and sp) else None

    def fwd(sym, side, sp, mark):
        k = atm(sym, side, sp)
        if k is None:
            return None
        ser = op.get((sym, side, k))
        if not ser:
            return None
        ask_in = at(ser, mark, 3) or at(ser, mark, 1)
        if not ask_in:
            return None
        best = None
        for row in ser:
            if row[0] < mark:
                continue
            b = row[2] or row[1]
            if b is not None:
                best = b if best is None else max(best, b)
        return ((best - ask_in) / ask_in * 100.0) if best else None

    for mark in MARKS:
        feats, tgt = {}, {}
        for s in syms:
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
                d[side] = {"ltp": cur, "bid": at(ser, mark, 2), "ask": at(ser, mark, 3),
                           "bq": at(ser, mark, 4), "aq": at(ser, mark, 5),
                           "oi": at(ser, mark, 6), "iv": at(ser, mark, 7),
                           "buy": at(ser, mark, 8), "sell": at(ser, mark, 9),
                           "gamma": at(ser, mark, 10), "vol": at(ser, mark, 11),
                           "ret": (((cur - first) / first * 100.0) if (cur and first) else None)}
            if not ok:
                continue
            c, p = d["CE"], d["PE"]
            m = {}
            m["O_prem_div"] = ((c["ret"] or 0) - (p["ret"] or 0))
            m["O_ret_tilt"] = tilt(c["ret"], p["ret"])
            m["O_oi_tilt"] = tilt(c["oi"], p["oi"])
            m["O_iv_skew"] = tilt(c["iv"], p["iv"])
            m["O_gamma_tilt"] = tilt(c["gamma"], p["gamma"])
            m["O_vol_tilt"] = tilt(c["vol"], p["vol"])
            if c["buy"] is not None and p["buy"] is not None:
                m["O_aggr_tilt"] = tilt((c["buy"] or 0) - (c["sell"] or 0),
                                        (p["buy"] or 0) - (p["sell"] or 0))
                m["O_part_tilt"] = tilt((c["buy"] or 0) + (c["sell"] or 0),
                                        (p["buy"] or 0) + (p["sell"] or 0))

            def bi(x):
                if x["bq"] is None or x["aq"] is None:
                    return None
                t = x["bq"] + x["aq"]
                return ((x["bq"] - x["aq"]) / t) if t else None

            a_, b_ = bi(c), bi(p)
            m["O_book_tilt"] = (a_ - b_) if (a_ is not None and b_ is not None) else None
            m["O_bid_tilt"] = tilt(c["bq"], p["bq"])

            def sp_(x):
                if x["bid"] and x["ask"] and x["ask"] >= x["bid"]:
                    mid = (x["bid"] + x["ask"]) / 2
                    return ((x["ask"] - x["bid"]) / mid * 100) if mid else None
                return None

            cs, ps = sp_(c), sp_(p)
            if cs is not None and ps is not None:
                m["O_spread_avg"] = (cs + ps) / 2
            feats[s] = m
            tgt[s] = {"best": max(ce, pe), "ce_better": 1 if ce >= pe else 0}

        if len(feats) < 25:
            continue
        ranked = sorted(tgt, key=lambda s: -tgt[s]["best"])
        top, rest = set(ranked[:TOP_N]), set(ranked[TOP_N:])
        ce_side = [s for s in feats if tgt[s]["ce_better"] == 1]
        pe_side = [s for s in feats if tgt[s]["ce_better"] == 0]
        base = 100.0 * len(ce_side) / len(feats)
        for c in KEYS:
            vt = [feats[s][c] for s in top if feats[s].get(c) is not None]
            vr = [feats[s][c] for s in rest if feats[s].get(c) is not None]
            vc = [feats[s][c] for s in ce_side if feats[s].get(c) is not None]
            vp = [feats[s][c] for s in pe_side if feats[s].get(c) is not None]
            mag = auc([abs(x) for x in vt], [abs(x) for x in vr]) if (len(vt) >= 8 and len(vr) >= 15) else None
            dr = auc(vc, vp) if (len(vc) >= 8 and len(vp) >= 8) else None
            results[(label, mark, c)] = (mag, dr, base)

labels = sorted(set(k[0] for k in results))
print("sessions: %s" % ", ".join(labels))
for mark in MARKS:
    base = {l: next((v[2] for k, v in results.items() if k[0] == l and k[1] == mark), None)
            for l in labels}
    print()
    print("=== +%ds   (CE-better base rate: %s) ===" %
          (mark, "  ".join("%s %.0f%%" % (l, base[l]) for l in labels if base[l])))
    print("   %-15s %s" % ("metric", "   ".join("%-17s" % l for l in labels)))
    print("   %-15s %s" % ("", "   ".join("%-17s" % "mag / dir" for _ in labels)))
    for c in KEYS:
        cells, mags, dirs = [], [], []
        for l in labels:
            v = results.get((l, mark, c))
            if v and v[0] is not None and v[1] is not None:
                cells.append("%-17s" % ("%.2f / %.2f" % (v[0], v[1])))
                mags.append(v[0])
                dirs.append(v[1])
            else:
                cells.append("%-17s" % "-")
        flag = ""
        if len(dirs) == 2:
            if all(d > .62 for d in dirs):
                flag = "  <== DIRECTION holds both days"
            elif all(d < .38 for d in dirs):
                flag = "  <== DIRECTION holds, INVERTED"
            elif (dirs[0] - .5) * (dirs[1] - .5) < 0 and max(abs(d - .5) for d in dirs) > .12:
                flag = "  !! direction flips"
        if len(mags) == 2 and all(m > .62 for m in mags):
            flag += "  <== magnitude holds"
        if len(mags) == 2 and all(m < .38 for m in mags):
            flag += "  <== magnitude holds, INVERTED"
        print("   %-15s %s%s" % (c, "   ".join(cells), flag))
