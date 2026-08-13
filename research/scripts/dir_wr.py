"""Win rate of every candidate DIRECTION metric.

WR here is the plain thing: sign(metric) says CE or PE, and it is right if that
side's ATM option outperformed the other side's over the forward window.

WR alone is misleading and is reported next to the two numbers that make it
readable:

  BASE   what "always CE" would have scored that session. 08-10 was 68-80%
         CE-better and 08-11/08-12 were 28-42%, so a metric scoring 70% on
         08-10 may be doing nothing at all.
  EDGE   WR minus the better constant rule (max(base, 100-base)). This is what
         the metric adds over knowing nothing except which way the day leaned.
         Positive EDGE is the only thing that counts.
  AUC    base-rate invariant ranking quality, for cross-checking.

A metric can only be trusted if EDGE is positive on every session, because the
sessions lean opposite ways.
"""
import csv
import sys
import collections
import datetime

MARK = int(sys.argv[1]) if len(sys.argv) > 1 else 60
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
            op[(s, sd, k)].append((
                dt, f(r.get("ltp")), f(r.get("bid")), f(r.get("ask")),
                f(r.get("bid_qty")), f(r.get("ask_qty")), f(r.get("oi")),
                f(r.get("iv")), f(r.get("buy_vol")), f(r.get("sell_vol")),
                f(r.get("volume")), f(r.get("gamma"))))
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
        side_data, out = {}, {}
        ok = True
        for sd in ("CE", "PE"):
            ks = strikes.get((s, sd))
            if not ks:
                ok = False
                break
            k = min(ks, key=lambda x: abs(x - sp))
            ser = op.get((s, sd, k)) or []
            ask = at(ser, MARK, 3) or at(ser, MARK, 1)
            if not ask:
                ok = False
                break
            best = None
            for row in ser:
                if row[0] < MARK:
                    continue
                b = row[2] or row[1]
                if b is not None:
                    best = b if best is None else max(best, b)
            if best is None:
                ok = False
                break
            first = next((x[1] for x in ser if x[1]), None)
            cur = at(ser, MARK, 1)
            side_data[sd] = {
                "ask": ask, "bid": at(ser, MARK, 2), "ltp": cur,
                "bq": at(ser, MARK, 4), "aq": at(ser, MARK, 5),
                "oi": at(ser, MARK, 6), "iv": at(ser, MARK, 7),
                "buy": at(ser, MARK, 8), "sell": at(ser, MARK, 9),
                "vol": at(ser, MARK, 10), "gamma": at(ser, MARK, 11),
                "ret": (((cur - first) / first * 100.0) if (cur and first) else None)}
            out[sd] = (best - ask) / ask * 100.0
        if not ok:
            continue
        c, p = side_data["CE"], side_data["PE"]
        m = {
            "drive": (sp - o) / o * 100.0,
            "prem_div": ((c["ret"] or 0) - (p["ret"] or 0)),
            "ret_tilt": tilt(c["ret"], p["ret"]),
            "aggr_tilt": tilt((c["buy"] or 0) - (c["sell"] or 0),
                              (p["buy"] or 0) - (p["sell"] or 0)),
            "part_tilt": tilt((c["buy"] or 0) + (c["sell"] or 0),
                              (p["buy"] or 0) + (p["sell"] or 0)),
            "vol_tilt": tilt(c["vol"], p["vol"]),
            "oi_tilt": tilt(c["oi"], p["oi"]),
            "iv_skew": tilt(c["iv"], p["iv"]),
            "gamma_tilt": tilt(c["gamma"], p["gamma"]),
            "book_tilt": None,
            "prem_cheap": tilt(p["ask"], c["ask"]),   # CE cheaper than PE
        }

        def bi(x):
            if x["bq"] is None or x["aq"] is None:
                return None
            t = x["bq"] + x["aq"]
            return ((x["bq"] - x["aq"]) / t) if t else None

        a_, b_ = bi(c), bi(p)
        m["book_tilt"] = (a_ - b_) if (a_ is not None and b_ is not None) else None
        rows[s] = {"m": m, "ce": out["CE"], "pe": out["PE"],
                   "ce_better": 1 if out["CE"] >= out["PE"] else 0,
                   "gap": abs(out["CE"] - out["PE"])}
    return rows


KEYS = ["drive", "prem_div", "ret_tilt", "aggr_tilt", "part_tilt", "vol_tilt",
        "oi_tilt", "iv_skew", "gamma_tilt", "book_tilt", "prem_cheap"]

SESS = {}
for tape, label in TAPES:
    SESS[label] = build(tape, label)
    print("%s: %d symbols" % (label, len(SESS[label])))
labels = sorted(SESS)

print()
print("mark +%ds, forward %ds, target = which side's ATM option ran further"
      % (MARK, FWD))
print()
print("mark +%ds, forward %ds" % (MARK, FWD))
print()
print("=== base rates (what 'always CE' would score) ===")
for l in labels:
    rows = SESS[l]
    b = 100.0 * sum(r["ce_better"] for r in rows.values()) / len(rows)
    print("   %-8s n=%-4d CE-better %.0f%%   best constant rule = %.0f%%"
          % (l, len(rows), b, max(b, 100 - b)))
pool = [(l, s, r) for l in labels for s, r in SESS[l].items()]
pb = 100.0 * sum(1 for _, _, r in pool if r["ce_better"]) / len(pool)
print("   %-8s n=%-4d CE-better %.0f%%   best constant rule = %.0f%%"
      % ("POOLED", len(pool), pb, max(pb, 100 - pb)))
CONST = max(pb, 100 - pb)


def stats(sel):
    """sel = [(metric_value, ce_better, ce_ret, pe_ret)]"""
    n = len(sel)
    chosen = [(ce if v > 0 else pe) for v, cb, ce, pe in sel]
    other = [(pe if v > 0 else ce) for v, cb, ce, pe in sel]
    wr_side = 100.0 * sum(1 for v, cb, ce, pe in sel if (1 if v > 0 else 0) == cb) / n
    wr_pos = 100.0 * sum(1 for x in chosen if x > 0) / n
    ch = sorted(chosen)
    return {
        "n": n, "wr_side": wr_side, "wr_pos": wr_pos,
        "mean": sum(chosen) / n, "med": ch[n // 2],
        "h10": 100.0 * sum(1 for x in chosen if x >= 10) / n,
        "h20": 100.0 * sum(1 for x in chosen if x >= 20) / n,
        "worst": ch[0], "best": ch[-1],
        "fore": sum(chosen) / n - sum(other) / n,
        "n_ce": sum(1 for v, _, _, _ in sel if v > 0),
    }


def gather(k, rows_iter):
    out = []
    for r in rows_iter:
        v = r["m"].get(k)
        if v is None or v == 0:
            continue
        out.append((v, r["ce_better"], r["ce"], r["pe"]))
    return out


print()
print("=== POOLED across all sessions, %d symbol-days ===" % len(pool))
print()
hdr = ("   %-12s %5s %7s %7s %7s %7s %8s %8s %7s %7s %9s %8s"
       % ("metric", "n", "WR", "WRpos", "EDGE", "AUC", "meanRet", "medRet",
          ">=10%", ">=20%", "vs other", "%said CE"))
print(hdr)
print("   " + "-" * (len(hdr) - 3))
table = {}
for k in KEYS:
    sel = gather(k, (r for _, _, r in pool))
    if len(sel) < 30:
        continue
    st = stats(sel)
    a = auc([v for v, cb, _, _ in sel if cb == 1],
            [v for v, cb, _, _ in sel if cb == 0]) or 0.5
    edge = st["wr_side"] - CONST
    table[k] = (st, a, edge)
    print("   %-12s %5d %6.0f%% %6.0f%% %+6.0f %7.2f %+7.1f%% %+7.1f%% %6.0f%% %6.0f%% %+8.1f%% %7.0f%%"
          % (k, st["n"], st["wr_side"], st["wr_pos"], edge, a,
             st["mean"], st["med"], st["h10"], st["h20"], st["fore"],
             100.0 * st["n_ce"] / st["n"]))

print()
print("   WR       picked the side whose ATM option ran further")
print("   WRpos    the side it picked actually made money (>0)")
print("   EDGE     WR minus the best constant rule (%.0f%%). Only positive counts." % CONST)
print("   vs other how much better the chosen side was than the rejected one")
print("   %said CE how one-sided the metric is; near 100 or 0 means it is a constant")

print()
print("=== per session: WR / EDGE, must be positive on ALL THREE ===")
print("   %-12s %s %10s" % ("metric", "  ".join("%-16s" % l for l in labels), "min EDGE"))
rank = []
for k in KEYS:
    cells, edges = [], []
    for l in labels:
        sel = gather(k, SESS[l].values())
        if len(sel) < 15:
            cells.append("%-16s" % "-")
            continue
        st = stats(sel)
        b = 100.0 * sum(cb for _, cb, _, _ in sel) / len(sel)
        e = st["wr_side"] - max(b, 100 - b)
        edges.append(e)
        cells.append("%-16s" % ("%.0f%% / %+.0f" % (st["wr_side"], e)))
    mn = min(edges) if len(edges) == len(labels) else None
    rank.append((mn if mn is not None else -99, k))
    print("   %-12s %s %9s" % (k, "  ".join(cells),
                               ("%+.0f" % mn) if mn is not None else "-"))

print()
rank.sort(reverse=True)
print("=== verdict ===")
best = [k for e, k in rank if e > 0]
if best:
    for e, k in rank:
        if e > 0:
            print("   %-12s positive edge on every session, worst %+.0f pts" % (k, e))
else:
    print("   NO metric has a positive edge on all three sessions.")
    print("   Best worst-case: %s at %+.0f points." % (rank[0][1], rank[0][0]))
    print("   A metric that only beats the constant rule on some sessions is a")
    print("   coin flip with extra steps -- the sessions lean opposite ways, so")
    print("   picking the right one in advance is the same unsolved problem.")
