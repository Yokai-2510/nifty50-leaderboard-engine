"""How long does a big option move actually take?

Zero of 150 ATM options reached +50% within 9 minutes of the +60s mark. Two
very different explanations:

  (a) moves that size do not happen, so the target is unreachable; or
  (b) they happen, but not in nine minutes -- in which case the strategy's
      whole shape is wrong: it should hold, not scalp the open.

The full-day 08-10 chain answers it. Streamed gzipped rather than loaded, and
only the ATM series per symbol is retained.
"""
import csv
import gzip
import sys
import collections
import datetime

TAPE = sys.argv[1]
MARK = 60
HOR = (540, 1800, 3600, 7200, 14400, 22500)
TARGETS = (10, 20, 30, 50, 100)


def f(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


# pass 1: spot at the mark, to fix each symbol's side and ATM strike
t0 = None
spot_early = collections.defaultdict(list)
op = gzip.open if TAPE.endswith(".gz") else open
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
        sp = f(r.get("spot"))
        if sp:
            spot_early[r.get("symbol")].append((dt, sp))
for s in spot_early:
    spot_early[s].sort()

pick = {}
for s, seq in spot_early.items():
    if len(seq) < 5 or not seq[0][1]:
        continue
    o, cur = seq[0][1], seq[-1][1]
    drive = (cur - o) / o * 100.0
    pick[s] = {"side": "CE" if drive >= 0 else "PE", "spot": cur, "drive": drive}
print("symbols with a usable open: %d" % len(pick))

# pass 2: find each symbol's ATM strike on its chosen side
strikes = collections.defaultdict(set)
with op(TAPE, "rt", newline="") as fh:
    for r in csv.DictReader(fh):
        s, sd, k = r.get("symbol"), r.get("side"), f(r.get("strike"))
        if s in pick and sd == pick[s]["side"] and k is not None:
            strikes[s].add(k)
for s in list(pick):
    ks = strikes.get(s)
    if not ks:
        del pick[s]
        continue
    pick[s]["strike"] = min(ks, key=lambda x: abs(x - pick[s]["spot"]))
print("symbols with a chain: %d" % len(pick))

# pass 3: stream the chosen series only
ask = {}
best = collections.defaultdict(dict)
last_t = 0.0
with op(TAPE, "rt", newline="") as fh:
    for r in csv.DictReader(fh):
        s = r.get("symbol")
        p = pick.get(s)
        if not p or r.get("side") != p["side"]:
            continue
        k = f(r.get("strike"))
        if k != p["strike"]:
            continue
        ts = f(r.get("ts"))
        if ts is None:
            continue
        dt = ts - t0
        last_t = max(last_t, dt)
        if dt <= MARK:
            a = f(r.get("ask")) or f(r.get("ltp"))
            if a:
                ask[s] = a
            continue
        if s not in ask:
            continue
        b = f(r.get("bid")) or f(r.get("ltp"))
        if b is None:
            continue
        for h in HOR:
            if dt <= MARK + h:
                cur = best[h].get(s)
                best[h][s] = b if cur is None else max(cur, b)

print("tape spans %.0f minutes past the open" % (last_t / 60))
print()
print("=== ATM option, entered at the ask at +60s, best bid by horizon ===")
print("   %-10s %5s %10s %s" %
      ("horizon", "n", "mean MFE", "".join("%8s" % (">=%d%%" % t) for t in TARGETS)))
for h in HOR:
    d = best[h]
    vals = []
    for s, bb in d.items():
        a = ask.get(s)
        if a:
            vals.append((bb - a) / a * 100.0)
    if not vals:
        continue
    line = "   %-10s %5d %+9.1f%%" % ("%.0f min" % (h / 60), len(vals),
                                      sum(vals) / len(vals))
    for t in TARGETS:
        line += "%7.0f%%" % (100.0 * sum(1 for v in vals if v >= t) / len(vals))
    print(line)

print()
print("=== the symbols that DID make a big move (best horizon) ===")
h = HOR[-1]
rows = []
for s, bb in best[h].items():
    a = ask.get(s)
    if a:
        rows.append(((bb - a) / a * 100.0, s, a, bb, pick[s]))
rows.sort(reverse=True)
print("   %-12s %-3s %8s %9s %9s %9s" %
      ("symbol", "sd", "ask in", "best bid", "MFE", "drive@60s"))
for m, s, a, bb, p in rows[:12]:
    print("   %-12s %-3s %8.2f %9.2f %+8.1f%% %+8.2f%%"
          % (s, p["side"], a, bb, m, p["drive"]))
