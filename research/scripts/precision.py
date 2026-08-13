"""What does "fire only when assured" actually cost, and is it reachable?

AUC says a metric ranks symbols. It says nothing about whether acting on it is
safe, because a metric can rank well and still have every one of its top picks
lose. The question a strategy needs answered is PRECISION:

    of the symbols that pass this gate, what fraction go on to make the move?

Measured over three option sessions with deliberately different character --
08-10 reverted, 08-11 trended, 08-12 was mixed -- pooled and per session, since
a rule that only works on trending days is not a rule.

Direction is taken as sign(drive), which is what ODC uses. The outcome is the
ATM option on that side, ask in / bid out, forward to the end of the tape.
"""
import csv
import json
import sys
import collections
import datetime

MARK = 60
# A 2-3% option move is noise once spread and slippage are paid. These are the
# thresholds that would actually matter.
HITS = (20.0, 30.0, 50.0)
# The three tapes are different lengths -- 08-10 runs to 15:35, 08-11 to 09:25,
# 08-12 to 09:40 -- so excursions must be capped to a common forward window or
# 08-10 wins every comparison for a reason that has nothing to do with signal.
FWD_END = MARK + 540.0


def f(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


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

    def atm(sym, side, sp):
        ks = strikes.get((sym, side))
        return min(ks, key=lambda x: abs(x - sp)) if (ks and sp) else None

    rows = []
    for s in sorted(spot):
        seq = [(d, p) for d, p in spot[s] if d <= MARK]
        if len(seq) < 5:
            continue
        sp = seq[-1][1]
        o = seq[0][1]
        if not o:
            continue
        drive = (sp - o) / o * 100.0
        side = "CE" if drive >= 0 else "PE"
        k = atm(s, side, sp)
        ser = op.get((s, side, k)) if k else None
        if not ser:
            continue
        ask = at(ser, MARK, 3) or at(ser, MARK, 1)
        bid = at(ser, MARK, 2)
        if not ask:
            continue
        best = None
        for row in ser:
            if row[0] < MARK or row[0] > FWD_END:
                continue
            b = row[2] or row[1]
            if b is not None:
                best = b if best is None else max(best, b)
        if best is None:
            continue
        mfe = (best - ask) / ask * 100.0

        # metrics at the mark, on the traded side and its opposite
        d = {}
        ok = True
        for sd in ("CE", "PE"):
            kk = atm(s, sd, sp)
            ss = op.get((s, sd, kk)) if kk else None
            if not ss:
                ok = False
                break
            first = next((x[1] for x in ss if x[1]), None)
            cur = at(ss, MARK, 1)
            d[sd] = {"ltp": cur, "bid": at(ss, MARK, 2), "ask": at(ss, MARK, 3),
                     "bq": at(ss, MARK, 4), "aq": at(ss, MARK, 5),
                     "buy": at(ss, MARK, 8), "sell": at(ss, MARK, 9),
                     "vol": at(ss, MARK, 10),
                     "ret": (((cur - first) / first * 100.0) if (cur and first) else None)}
        if not ok:
            continue
        c, p = d["CE"], d["PE"]
        spr = ((ask - bid) / ((ask + bid) / 2) * 100) if (bid and ask > bid) else None

        # path efficiency and own-vol drive, as ODC computes them
        path, rr, prev = 0.0, [], o
        for _, pr in seq:
            path += abs(pr - prev)
            if prev:
                rr.append(abs(pr - prev) / prev)
            prev = pr
        eff = (abs(sp - o) / path) if path > 0 else None
        tv = (sum(rr) / len(rr) * 100.0) if rr else None
        sigma = (drive / tv) if tv else None

        prem_div = ((c["ret"] or 0) - (p["ret"] or 0))
        rows.append({
            "day": label, "sym": s, "side": side, "mfe": mfe, "ask": ask,
            "drive": drive, "abs_drive": abs(drive),
            "sigma": abs(sigma) if sigma is not None else None,
            "eff": eff, "spread": spr,
            # premium divergence AGREEING with the drive direction
            "prem_agree": prem_div if side == "CE" else -prem_div,
            "aggr_agree": (lambda t: (t if side == "CE" else -t) if t is not None else None)(
                tilt((c["buy"] or 0) - (c["sell"] or 0), (p["buy"] or 0) - (p["sell"] or 0))),
            "vol_agree": (lambda t: (t if side == "CE" else -t) if t is not None else None)(
                tilt(c["vol"], p["vol"])),
            "participation": sum(x or 0 for x in (c["buy"], c["sell"], p["buy"], p["sell"])),
        })
    return rows


ALL = []
for tape, label in [(a, b) for a, b in zip(sys.argv[1::2], sys.argv[2::2])]:
    r = build(tape, label)
    print("%s: %d symbols" % (label, len(r)))
    ALL += r
json.dump(ALL, open("precision_rows.json", "w"))
days = sorted(set(r["day"] for r in ALL))

print()
print("=== baseline: no gate at all ===")
for h in HITS:
    n = len(ALL)
    hit = sum(1 for r in ALL if r["mfe"] >= h)
    print("   reach +%.0f%%: %d of %d = %.0f%%" % (h, hit, n, 100.0 * hit / n))
print("   mean MFE %+.1f%%" % (sum(r["mfe"] for r in ALL) / len(ALL)))


def report(name, sel):
    if not sel:
        print("   %-40s   (no symbols pass)" % name)
        return
    n = len(sel)
    line = "   %-40s n=%-4d" % (name, n)
    for h in HITS:
        line += "  +%.0f%%:%3.0f%%" % (h, 100.0 * sum(1 for r in sel if r["mfe"] >= h) / n)
    line += "   meanMFE %+6.1f%%" % (sum(r["mfe"] for r in sel) / n)
    per = []
    for d in days:
        dd = [r for r in sel if r["day"] == d]
        per.append("%s:%d" % (d, len(dd)))
    line += "   [%s]" % " ".join(per)
    print(line)


def ok(r, k, lo=None, hi=None):
    v = r.get(k)
    if v is None:
        return False
    if lo is not None and v < lo:
        return False
    if hi is not None and v > hi:
        return False
    return True


print()
print("=== single gates ===")
report("(none)", ALL)
for lo in (0.3, 0.5, 0.8):
    report("abs_drive >= %.1f%%" % lo, [r for r in ALL if ok(r, "abs_drive", lo=lo)])
for lo in (8, 12, 16):
    report("sigma >= %d" % lo, [r for r in ALL if ok(r, "sigma", lo=lo)])
for lo in (0.45, 0.6, 0.75):
    report("eff >= %.2f" % lo, [r for r in ALL if ok(r, "eff", lo=lo)])
for hi in (3.0, 2.0, 1.5, 1.0):
    report("spread <= %.1f%%" % hi, [r for r in ALL if ok(r, "spread", hi=hi)])
for lo in (0, 2, 5):
    report("prem_agree >= %d" % lo, [r for r in ALL if ok(r, "prem_agree", lo=lo)])
for lo in (0, 0.2):
    report("aggr_agree >= %.1f" % lo, [r for r in ALL if ok(r, "aggr_agree", lo=lo)])
for lo in (0, 0.2):
    report("vol_agree >= %.1f" % lo, [r for r in ALL if ok(r, "vol_agree", lo=lo)])

print()
print("=== conjunctions: 'only when assured' ===")
CONJ = [
    ("drive>=0.3 + spread<=2", lambda r: ok(r, "abs_drive", lo=.3) and ok(r, "spread", hi=2)),
    ("drive>=0.5 + spread<=2", lambda r: ok(r, "abs_drive", lo=.5) and ok(r, "spread", hi=2)),
    ("drive>=0.5 + spread<=2 + eff>=.45",
     lambda r: ok(r, "abs_drive", lo=.5) and ok(r, "spread", hi=2) and ok(r, "eff", lo=.45)),
    ("+ prem_agree>=0",
     lambda r: ok(r, "abs_drive", lo=.5) and ok(r, "spread", hi=2)
     and ok(r, "eff", lo=.45) and ok(r, "prem_agree", lo=0)),
    ("+ prem_agree>=2",
     lambda r: ok(r, "abs_drive", lo=.5) and ok(r, "spread", hi=2)
     and ok(r, "eff", lo=.45) and ok(r, "prem_agree", lo=2)),
    ("+ prem_agree>=2 + vol_agree>=0",
     lambda r: ok(r, "abs_drive", lo=.5) and ok(r, "spread", hi=2)
     and ok(r, "eff", lo=.45) and ok(r, "prem_agree", lo=2) and ok(r, "vol_agree", lo=0)),
    ("+ prem_agree>=2 + aggr_agree>=0",
     lambda r: ok(r, "abs_drive", lo=.5) and ok(r, "spread", hi=2)
     and ok(r, "eff", lo=.45) and ok(r, "prem_agree", lo=2) and ok(r, "aggr_agree", lo=0)),
    ("ALL FOUR agree",
     lambda r: ok(r, "abs_drive", lo=.5) and ok(r, "spread", hi=2)
     and ok(r, "eff", lo=.45) and ok(r, "prem_agree", lo=2)
     and ok(r, "vol_agree", lo=0) and ok(r, "aggr_agree", lo=0)),
]
for name, fn in CONJ:
    report(name, [r for r in ALL if fn(r)])
