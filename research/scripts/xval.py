"""Do today's top metrics hold on the earlier sessions?

The 08-11 battery ranks a handful of metrics highly, but that is one session
and the last time a metric was trusted on one session (t_nd, 0.90 AUC) it
inverted the next day. This re-scores the stock-side candidates on every wide
tape available and reports them side by side.

Target here is the underlying's forward excursion, since 08-06 and 08-07 have
no option tape. That is a weaker target than premium, but the question being
asked is only whether a metric's sign and strength are STABLE.
"""
import csv
import sys
import math
import collections
import datetime

TAPES = sys.argv[1:]
MARKS = (30, 45, 60, 90)
TOP_N = 12
FWD_END = 900.0


def f(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def open_epoch(ts):
    d = datetime.datetime.fromtimestamp(ts).date()
    return datetime.datetime.combine(d, datetime.time(9, 15, 0)).timestamp()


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
    """sym -> [(dt, spot, vol, open, prev_close, high, low)]"""
    ser = collections.defaultdict(list)
    t0 = None
    with open(tape, newline="") as fh:
        for r in csv.DictReader(fh):
            ts, s = f(r.get("ts")), r.get("symbol")
            if ts is None or not s:
                continue
            if t0 is None:
                t0 = open_epoch(ts)
            dt = ts - t0
            if dt < 0 or dt > FWD_END:
                continue
            ser[s].append((dt, f(r.get("t_spot")), f(r.get("b_volume")),
                           f(r.get("o_open")) or f(r.get("b_open")),
                           f(r.get("b_prev_close")), f(r.get("b_high")),
                           f(r.get("b_low"))))
    for s in ser:
        ser[s].sort()
    return ser


def at(ser, t, i):
    v = None
    for row in ser:
        if row[0] > t:
            break
        if row[i] is not None:
            v = row[i]
    return v


def metrics(ser, mark):
    pts = [(d, p) for d, p, *_ in ser if p and d <= mark]
    if len(pts) < 5:
        return None
    spot = pts[-1][1]
    opn = at(ser, mark, 3) or pts[0][1]
    pc = at(ser, mark, 4)
    hi, lo = at(ser, mark, 5), at(ser, mark, 6)
    vol = at(ser, mark, 2)
    if not opn:
        return None
    m = {}
    drive = (spot - opn) / opn * 100.0
    m["S_drive"] = drive
    path, rr, prev = 0.0, [], opn
    for _, p in pts:
        path += abs(p - prev)
        if prev:
            rr.append(abs(p - prev) / prev)
        prev = p
    m["S_eff"] = (abs(spot - opn) / path) if path > 0 else None
    tv = (sum(rr) / len(rr) * 100.0) if rr else None
    m["S_sigma"] = (drive / tv) if tv else None
    m["S_nticks"] = float(len(pts))
    if hi and lo and hi > lo:
        m["S_rangepos"] = (spot - lo) / (hi - lo)
    if pc:
        m["S_vs_pc"] = (spot - pc) / pc * 100.0
        m["S_gapext"] = drive * (1 if (opn - pc) >= 0 else -1)
    half = mark * .5
    early = [p for d, p in pts if d <= half]
    if early and len(early) > 1:
        m["S_vel_late"] = (spot - early[-1]) / early[-1] * 100.0
        m["S_vel_early"] = (early[-1] - opn) / opn * 100.0
        m["S_accel"] = m["S_vel_late"] - m["S_vel_early"]
    if vol:
        m["S_drivevol"] = drive * math.sqrt(vol)
    return m


KEYS = ["S_vs_pc", "S_drive", "S_sigma", "S_drivevol", "S_vel_late",
        "S_vel_early", "S_accel", "S_nticks", "S_eff", "S_rangepos", "S_gapext"]

out = {}   # (day, mark) -> {key: (mag_auc, dir_acc)}
for tape in TAPES:
    day = tape.split("_")[-1].replace(".csv", "")
    ser = load(tape)
    for mark in MARKS:
        feats, tgt = {}, {}
        for s, sq in ser.items():
            spot = at(sq, mark, 1)
            if not spot:
                continue
            up = dn = 0.0
            for d, p, *_ in sq:
                if d < mark or p is None:
                    continue
                r = (p - spot) / spot * 100.0
                up, dn = max(up, r), min(dn, r)
            mm = metrics(sq, mark)
            if not mm:
                continue
            feats[s] = mm
            tgt[s] = {"best": max(up, -dn), "side": 1 if up >= -dn else -1}
        if len(feats) < 25:
            continue
        ranked = sorted(tgt, key=lambda s: -tgt[s]["best"])
        top, rest = set(ranked[:TOP_N]), set(ranked[TOP_N:])
        d = {}
        for c in KEYS:
            vt = [feats[s][c] for s in top if feats[s].get(c) is not None]
            vr = [feats[s][c] for s in rest if feats[s].get(c) is not None]
            if len(vt) < 8 or len(vr) < 15:
                continue
            mag = auc([abs(x) for x in vt], [abs(x) for x in vr])
            hits = tot = 0
            for s in feats:
                v = feats[s].get(c)
                if v is None or v == 0:
                    continue
                tot += 1
                if (1 if v > 0 else -1) == tgt[s]["side"]:
                    hits += 1
            d[c] = (mag, (hits / tot) if tot else None)
        out[(day, mark)] = d

days = sorted(set(k[0] for k in out))
print("sessions: %s" % ", ".join(days))

for mark in MARKS:
    cols = [(d, mark) for d in days if (d, mark) in out]
    if not cols:
        continue
    print()
    print("=== +%ds ===" % mark)
    print("   %-14s %s" % ("metric", "  ".join("%-14s" % d for d in days)))
    print("   %-14s %s" % ("", "  ".join("%-14s" % "mag / dir" for _ in days)))
    for c in KEYS:
        cells = []
        for d in days:
            v = out.get((d, mark), {}).get(c)
            cells.append("%-14s" % (("%.2f / %.0f%%" % (v[0], 100 * v[1]))
                                    if v and v[1] is not None else "-"))
        vals = [out.get((d, mark), {}).get(c) for d in days]
        mags = [v[0] for v in vals if v]
        dirs = [v[1] for v in vals if v and v[1] is not None]
        flag = ""
        if len(mags) >= 3:
            if all(m > .60 for m in mags):
                flag = "  <== stable magnitude"
            elif all(m < .40 for m in mags):
                flag = "  <== stable INVERTED magnitude"
        if len(dirs) >= 3 and all(x > .60 for x in dirs):
            flag += "  <== stable direction"
        if len(dirs) >= 3 and (max(dirs) - min(dirs)) > .30:
            flag += "  !! direction unstable"
        print("   %-14s %s%s" % (c, "  ".join(cells), flag))
