"""What limit price should ODC actually use?

Today it prices at ask x 1.005 -- the worst quote plus a further 0.5%. That was
put in after mid-based limits failed to fill 7 of 8 signals on 2026-08-07, but
it over-corrected: it pays the full spread and then some, on every entry.

For each candidate limit this measures BOTH halves of the trade-off, from the
tape:
    FILL%   did the ask ever trade down to the limit within the timeout
    COST    what the fill actually cost against the mid at signal time

A limit that never fills is free and useless; a limit that always fills at the
worst price is expensive and certain. The answer is whichever maximises
(fill rate x edge kept).
"""
import csv
import sys
import collections
import datetime

TAPES = [(a, b) for a, b in zip(sys.argv[1::2], sys.argv[2::2])]
MARK = 90
TIMEOUTS = (3, 5, 10, 20)


def f(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


rows = []
for tape, label in TAPES:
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
            if dt < 0 or dt > MARK + 600:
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

    for s in sorted(spot):
        seq = [(d, p) for d, p in spot[s] if d <= MARK]
        if len(seq) < 5:
            continue
        sp = seq[-1][1]
        for sd in ("CE", "PE"):
            ks = strikes.get((s, sd))
            if not ks:
                continue
            k = min(ks, key=lambda x: abs(x - sp))
            ser = op.get((s, sd, k)) or []
            bid = ask = None
            for t, l, b, a in ser:
                if t > MARK:
                    break
                if b:
                    bid = b
                if a:
                    ask = a
            if not bid or not ask or ask <= bid:
                continue
            mid = (bid + ask) / 2
            best = None
            for t, l, b, a in ser:
                if t < MARK:
                    continue
                v = b or l
                if v is not None:
                    best = v if best is None else max(best, v)
            if best is None:
                continue
            fwd = []
            for t, l, b, a in ser:
                if t < MARK or t > MARK + 30:
                    continue
                if a:
                    fwd.append((t - MARK, a))
            rows.append({"day": label, "sym": s, "side": sd, "bid": bid,
                         "ask": ask, "mid": mid, "spread_pct": (ask - bid) / mid * 100,
                         "best": best, "fwd_ask": fwd})
    print("%s: %d quotes" % (label, sum(1 for r in rows if r["day"] == label)))

print()
print("median relative spread: %.2f%%"
      % sorted(r["spread_pct"] for r in rows)[len(rows) // 2])

LIMITS = [
    ("bid", lambda r: r["bid"]),
    ("mid", lambda r: r["mid"]),
    ("mid + 25% spread", lambda r: r["mid"] + 0.25 * (r["ask"] - r["bid"])),
    ("mid + 50% spread", lambda r: r["mid"] + 0.50 * (r["ask"] - r["bid"])),
    ("ask", lambda r: r["ask"]),
    ("ask x 1.005 (LIVE)", lambda r: r["ask"] * 1.005),
]

print()
print("=== fill rate and cost, n=%d quotes ===" % len(rows))
print("   %-22s %s   %9s %10s %12s"
      % ("limit", "".join("fill@%-4ss" % t for t in TIMEOUTS),
         "avg cost", "vs mid", "edge kept*"))
for name, fn in LIMITS:
    cells = ""
    for to in TIMEOUTS:
        filled = 0
        for r in rows:
            lim = fn(r)
            if lim >= r["ask"]:
                filled += 1                      # marketable immediately
                continue
            if any(a <= lim for t, a in r["fwd_ask"] if t <= to):
                filled += 1
        cells += "%8.0f%%" % (100.0 * filled / len(rows))
    # cost of the fills that DO happen, at the 10s timeout
    costs, kept = [], []
    for r in rows:
        lim = fn(r)
        px = None
        if lim >= r["ask"]:
            px = r["ask"]
        elif any(a <= lim for t, a in r["fwd_ask"] if t <= 10):
            px = lim
        if px is None:
            continue
        costs.append((px - r["mid"]) / r["mid"] * 100)
        kept.append((r["best"] - px) / px * 100)
    if not costs:
        print("   %-22s %s   %9s" % (name, cells, "never fills"))
        continue
    fillrate = len(costs) / len(rows)
    print("   %-22s %s   %+8.2f%% %+9.2f%% %+11.2f%%"
          % (name, cells, sum(costs) / len(costs), sum(costs) / len(costs),
             fillrate * (sum(kept) / len(kept))))

print()
print("   * edge kept = fill rate x mean forward excursion from the fill price.")
print("     This is the number to maximise: a limit that never fills scores 0,")
print("     and one that always fills at the worst price pays the whole spread.")
