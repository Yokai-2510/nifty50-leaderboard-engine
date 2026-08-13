"""Re-score every metric against the FULL-DAY option outcome.

The 9-minute target was wrong. Holding to the close takes the +20% rate from 6%
to 20% and the mean MFE from +1.2% to +10.3%, so any metric judged against a
9-minute horizon was judged against the wrong thing.

Two questions, now at the horizon where the money actually is:

  DIRECTION  does sign(drive) at +60s pick the better side for the WHOLE day?
             The winners list suggested yes even when the drift was ~0.05%,
             but a winners list cannot show that -- the side is set by
             sign(drive) by construction, so of course the winners agree with
             it. This measures all 50.

  MAGNITUDE  does anything measurable at +60s predict which symbols make the
             big move? The biggest mover of the day drifted -0.20%.

Only 08-10 has a full-day chain, so this is ONE session. It reframes the
question; it does not settle it.
"""
import csv
import gzip
import sys
import collections
import datetime

TAPE = sys.argv[1]
MARK = 60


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


op = gzip.open if TAPE.endswith(".gz") else open

# pass 1: early state per symbol and per side
t0 = None
early = collections.defaultdict(list)          # sym -> [(dt, spot)]
snap = collections.defaultdict(dict)           # (sym, side) -> strike -> last row <= MARK
with op(TAPE, "rt", newline="") as fh:
    for r in csv.DictReader(fh):
        ts = f(r.get("ts"))
        if ts is None:
            continue
        if t0 is None:
            d = datetime.datetime.fromtimestamp(ts).date()
            t0 = datetime.datetime.combine(d, datetime.time(9, 15, 0)).timestamp()
        dt = ts - t0
        if dt < 0 or dt > MARK:
            continue
        s, sd, k = r.get("symbol"), r.get("side"), f(r.get("strike"))
        sp = f(r.get("spot"))
        if sp:
            early[s].append((dt, sp))
        if sd in ("CE", "PE") and k is not None:
            snap[(s, sd)][k] = r
for s in early:
    early[s].sort()

info = {}
for s, seq in early.items():
    if len(seq) < 5 or not seq[0][1]:
        continue
    o, cur = seq[0][1], seq[-1][1]
    drive = (cur - o) / o * 100.0
    path, rr, prev = 0.0, [], o
    for _, p in seq:
        path += abs(p - prev)
        if prev:
            rr.append(abs(p - prev) / prev)
        prev = p
    eff = (abs(cur - o) / path) if path > 0 else None
    tv = (sum(rr) / len(rr) * 100.0) if rr else None
    d = {"spot": cur, "drive": drive, "eff": eff,
         "sigma": (drive / tv) if tv else None}
    for sd in ("CE", "PE"):
        rows = snap.get((s, sd)) or {}
        if not rows:
            d = None
            break
        k = min(rows, key=lambda x: abs(x - cur))
        r = rows[k]
        bid, ask = f(r.get("bid")), f(r.get("ask"))
        d[sd] = {
            "strike": k, "ask": ask or f(r.get("ltp")), "bid": bid,
            "ltp": f(r.get("ltp")), "oi": f(r.get("oi")), "iv": f(r.get("iv")),
            "buy": f(r.get("buy_vol")), "sell": f(r.get("sell_vol")),
            "bq": f(r.get("bid_qty")), "aq": f(r.get("ask_qty")),
            "spread": (((ask - bid) / ((ask + bid) / 2) * 100)
                       if (bid and ask and ask > bid) else None),
        }
    if d and d.get("CE") and d.get("PE") and d["CE"]["ask"] and d["PE"]["ask"]:
        info[s] = d
print("symbols usable at +60s: %d" % len(info))

# pass 2: full-day best bid for BOTH sides' ATM strikes
best = collections.defaultdict(dict)
with op(TAPE, "rt", newline="") as fh:
    for r in csv.DictReader(fh):
        s = r.get("symbol")
        d = info.get(s)
        if not d:
            continue
        sd = r.get("side")
        if sd not in ("CE", "PE"):
            continue
        k = f(r.get("strike"))
        if k != d[sd]["strike"]:
            continue
        ts = f(r.get("ts"))
        if ts is None or ts - t0 <= MARK:
            continue
        b = f(r.get("bid")) or f(r.get("ltp"))
        if b is None:
            continue
        cur = best[sd].get(s)
        best[sd][s] = b if cur is None else max(cur, b)

rows = {}
for s, d in info.items():
    ce_b, pe_b = best["CE"].get(s), best["PE"].get(s)
    if ce_b is None or pe_b is None:
        continue
    ce = (ce_b - d["CE"]["ask"]) / d["CE"]["ask"] * 100.0
    pe = (pe_b - d["PE"]["ask"]) / d["PE"]["ask"] * 100.0
    rows[s] = {"d": d, "ce": ce, "pe": pe, "best": max(ce, pe),
               "ce_better": 1 if ce >= pe else 0,
               "taken": ce if d["drive"] >= 0 else pe}
print("symbols with a full-day outcome: %d" % len(rows))

print()
print("=== DIRECTION: does sign(drive at +60s) pick the better side all day? ===")
hit = sum(1 for s, r in rows.items()
          if (1 if r["d"]["drive"] >= 0 else 0) == r["ce_better"])
n = len(rows)
base = sum(r["ce_better"] for r in rows.values())
print("   sign(drive) correct on %d of %d = %.0f%%" % (hit, n, 100.0 * hit / n))
print("   (CE was the better side for %d of %d = %.0f%%, so a constant 'always CE'"
      % (base, n, 100.0 * base / n))
print("    would have scored %.0f%% -- beat THAT, not 50%%)" % (100.0 * max(base, n - base) / n))
dvals = [r["d"]["drive"] for r in rows.values()]
cb = [r["d"]["drive"] for r in rows.values() if r["ce_better"] == 1]
pb = [r["d"]["drive"] for r in rows.values() if r["ce_better"] == 0]
if len(cb) >= 6 and len(pb) >= 6:
    print("   AUC(drive -> CE better) = %.3f" % auc(cb, pb))

print()
print("   by size of the drift:")
print("   %-18s %5s %10s %12s" % ("|drive| band", "n", "dir correct", "mean taken"))
srt = sorted(rows.values(), key=lambda r: abs(r["d"]["drive"]))
step = max(1, len(srt) // 5)
for i in range(0, len(srt), step):
    ch = srt[i:i + step]
    if len(ch) < 4:
        continue
    c = sum(1 for r in ch if (1 if r["d"]["drive"] >= 0 else 0) == r["ce_better"])
    print("   %-18s %5d %10.0f%% %+11.1f%%"
          % ("%.2f-%.2f%%" % (abs(ch[0]["d"]["drive"]), abs(ch[-1]["d"]["drive"])),
             len(ch), 100.0 * c / len(ch),
             sum(r["taken"] for r in ch) / len(ch)))

print()
print("=== MAGNITUDE: what at +60s predicts the day's biggest option movers? ===")
ranked = sorted(rows, key=lambda s: -rows[s]["best"])
TOP = 12
top, rest = set(ranked[:TOP]), set(ranked[TOP:])


def val(r, k):
    d = r["d"]
    if k == "abs_drive":
        return abs(d["drive"])
    if k in ("eff", "sigma"):
        v = d.get(k)
        return abs(v) if (v is not None and k == "sigma") else v
    if k == "spread_avg":
        a, b = d["CE"]["spread"], d["PE"]["spread"]
        return ((a + b) / 2) if (a is not None and b is not None) else None
    if k == "participation":
        return sum(x or 0 for x in (d["CE"]["buy"], d["CE"]["sell"],
                                    d["PE"]["buy"], d["PE"]["sell"]))
    if k == "oi_total":
        return (d["CE"]["oi"] or 0) + (d["PE"]["oi"] or 0)
    if k == "iv_avg":
        a, b = d["CE"]["iv"], d["PE"]["iv"]
        return ((a + b) / 2) if (a is not None and b is not None) else None
    if k == "premium":
        return (d["CE"]["ask"] + d["PE"]["ask"]) / 2
    return None


print("   %-16s %9s %10s %10s" % ("metric", "AUC", "mean top", "mean rest"))
for k in ("abs_drive", "sigma", "eff", "spread_avg", "participation",
          "oi_total", "iv_avg", "premium"):
    vt = [val(rows[s], k) for s in top if val(rows[s], k) is not None]
    vr = [val(rows[s], k) for s in rest if val(rows[s], k) is not None]
    if len(vt) < 6 or len(vr) < 12:
        continue
    a = auc(vt, vr)
    print("   %-16s %9.3f %10.2f %10.2f"
          % (k, a, sum(vt) / len(vt), sum(vr) / len(vr)))

print()
print("=== the day's 12 biggest option movers, and what they looked like at +60s ===")
print("   %-12s %8s %9s %8s %8s %9s %10s"
      % ("symbol", "bestMFE", "drive", "sigma", "eff", "spread%", "premium"))
for s in ranked[:12]:
    r = rows[s]
    d = r["d"]
    sa = d["CE"]["spread"], d["PE"]["spread"]
    spr = ((sa[0] + sa[1]) / 2) if (sa[0] is not None and sa[1] is not None) else None
    print("   %-12s %+7.1f%% %+8.2f%% %8s %8s %9s %10.2f"
          % (s, r["best"], d["drive"],
             ("%.0f" % abs(d["sigma"])) if d["sigma"] is not None else "-",
             ("%.2f" % d["eff"]) if d["eff"] is not None else "-",
             ("%.2f" % spr) if spr is not None else "-",
             (d["CE"]["ask"] + d["PE"]["ask"]) / 2))
