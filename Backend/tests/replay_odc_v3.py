"""Replay ODC v3 against the recorded 2026-08-06 open.

Feeds the real tape through compute_scan tick by tick, exactly as the engine
would, and reports what it would have entered, when, and what each pick then
did. Compares against what v2 actually did that morning.
"""
import csv
import sys
import collections
import importlib.util

TAPE = sys.argv[1]
MOD = sys.argv[2]
WINDOW = 600.0
END = 900.0

spec = importlib.util.spec_from_file_location("odc_v3", MOD)
odc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(odc)


def f(x):
    try:
        v = float(x)
        return v if v == v else None
    except (TypeError, ValueError):
        return None


scans = collections.defaultdict(dict)
order = []
t0 = None
with open(TAPE, newline="") as fh:
    for r in csv.DictReader(fh):
        ts, s = f(r.get("ts")), r.get("symbol")
        if ts is None or not s:
            continue
        if t0 is None:
            t0 = ts
        dt = round(ts - t0, 1)
        if dt > END:
            continue
        if dt not in scans:
            order.append(dt)
        scans[dt][s] = r
order.sort()

px = collections.defaultdict(list)
for dt in order:
    for s, r in scans[dt].items():
        sp = f(r.get("t_spot"))
        if sp:
            px[s].append((dt, sp))

CFG = {}   # empty -> module defaults, so this verifies what actually ships
tracker = {}
entered = {}
reason_hist = collections.Counter()

for dt in order:
    rows = scans[dt]
    stocks, flow, prem = {}, {}, {}
    for s, r in rows.items():
        stocks[s] = {"ltp": f(r.get("t_spot")), "open": f(r.get("o_open")) or f(r.get("b_open")),
                     "prev_close": f(r.get("b_prev_close")), "volume": f(r.get("b_volume"))}
        flow[s] = {"dv": f(r.get("t_dv")), "nd": f(r.get("f_nd")),
                   "ce_buy": f(r.get("f_ce_buy_volume")), "ce_sell": f(r.get("f_ce_sell_volume")),
                   "pe_buy": f(r.get("f_pe_buy_volume")), "pe_sell": f(r.get("f_pe_sell_volume"))}
        pd_ = f(r.get("o_prem_div")) or 0.0
        prem[s] = (pd_, 0.0) if pd_ >= 0 else (0.0, -pd_)
    scan = odc.compute_scan(stocks, flow, prem, tracker, 1, CFG)
    if dt > WINDOW:
        continue
    for s, row in scan.items():
        for x in row["reasons"]:
            reason_hist[x] += 1
        if row["locked"] and s not in entered:
            entered[s] = (dt, row["spot"], row["direction"], row["drive_sigma"],
                          row["eff"], row["surge"])


def fwd(s, t, entry_px, side):
    up = dn = 0.0
    last = entry_px
    for dt, p in px[s]:
        if dt < t:
            continue
        m = (p - entry_px) / entry_px * 100 * side
        up = max(up, m)
        dn = min(dn, m)
        last = p
    return up, dn, (last - entry_px) / entry_px * 100 * side


print("=== ODC v3 replay on the 2026-08-06 open ===")
_g = odc.compute_scan.__defaults__
print("   gates: module defaults (empty cfg passed)")
print("   entries: %d\n" % len(entered))
if entered:
    print("   %-12s %6s %5s %7s %6s %6s %9s %9s %9s"
          % ("symbol", "fire", "side", "sigma", "eff", "surge", "fwdMFE", "fwdMAE", "opt@12x"))
    tot = 0.0
    for s, (dt, p0, side, sg, eff, sur) in sorted(entered.items(), key=lambda kv: kv[1][0]):
        up, dn, cl = fwd(s, dt, p0, side)
        tot += up
        print("   %-12s %5.0fs %5s %7.2f %6.2f %6s %+8.2f%% %+8.2f%% %+8.0f%%"
              % (s, dt, "CE" if side > 0 else "PE", sg, eff,
                 ("%.2f" % sur) if sur else "n/a", up, dn, up * 12))
    print("\n   mean forward MFE %+.2f%%  ->  ~%+.0f%% on the option" %
          (tot / len(entered), tot / len(entered) * 12))

print()
print("=== what v2 actually did that morning, for comparison ===")
V2 = {"BAJAJ-AUTO": (3, -1), "AXISBANK": (3, 1), "APOLLOHOSP": (3, -1),
      "TATASTEEL": (4, -1), "HCLTECH": (5, 1)}
t2 = 0.0
for s, (dt, side) in V2.items():
    if s not in px:
        continue
    p0 = next((p for d, p in px[s] if d >= dt), None)
    if not p0:
        continue
    up, dn, cl = fwd(s, dt, p0, side)
    t2 += up
    print("   %-12s %5ds %5s  fwdMFE %+6.2f%%" % (s, dt, "CE" if side > 0 else "PE", up))
print("   mean forward MFE %+.2f%%" % (t2 / len(V2)))

print()
print("=== top rejection reasons across the window ===")
for k, v in reason_hist.most_common(8):
    print("   %-24s %d" % (k, v))
