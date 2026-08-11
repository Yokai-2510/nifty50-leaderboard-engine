"""Functional test for ODC v5's G4 liquidity gate (plus the v4 G0 cases).

The failure modes that matter: a missing quote must not read as a perfect
spread, the gate must look at the side the drive points at rather than a blend,
and turning it off must restore v4 behaviour exactly.
"""
import sys
import importlib.util

MOD = sys.argv[1] if len(sys.argv) > 1 else "src/odc_v5.py"
spec = importlib.util.spec_from_file_location("odc", MOD)
odc = importlib.util.module_from_spec(spec)
spec.loader.exec_module(odc)

MO = 1786419900.0
BASE = {"market_open_epoch": MO, "require_real_open": True,
        "drive_sigma_min": 8.0, "min_samples": 3, "surge_lookback_scans": 2,
        "volume_surge_min": 1.0}

N = 20
UP = [100.0 * (1 + 0.0015 * i) for i in range(N)]
DOWN = [100.0 * (1 - 0.0015 * i) for i in range(N)]
V = [1000 * (i + 1) ** 2 for i in range(N)]

fails = []


def check(name, cond, detail=""):
    print("%-4s %s%s" % ("ok" if cond else "FAIL", name,
                         ("  -- " + detail) if (detail and not cond) else ""))
    if not cond:
        fails.append(name)


def run(prices, cfg, ce_spread=0.5, pe_spread=0.5, ltt=None, opn=100.0, pc=98.0):
    tr, row = {}, None
    for i, p in enumerate(prices):
        stocks = {"X": {"ltp": p, "open": opn, "prev_close": pc,
                        "volume": V[i], "ltt": ltt if ltt is not None else int((MO + 3) * 1000)}}
        flow = {"X": {"dv": 0, "ce_spread": ce_spread, "pe_spread": pe_spread}}
        row = odc.compute_scan(stocks, flow, {"X": (0.0, 0.0)}, tr, 1, cfg)["X"]
    return row


# ---- G4 ------------------------------------------------------------------
c = dict(BASE, max_option_spread_pct=2.0)

r = run(UP, c, ce_spread=0.5, pe_spread=9.0)
check("tight CE spread lets an up-drive through", r["locked"], str(r["reasons"]))
check("gate reads the traded side only", r["opt_spread"] == 0.5,
      "opt_spread=%s" % r["opt_spread"])

r = run(UP, c, ce_spread=9.0, pe_spread=0.1)
check("wide CE spread blocks an up-drive", not r["locked"], str(r["reasons"]))
check("names spread_too_wide", "spread_too_wide" in r["reasons"], str(r["reasons"]))

r = run(DOWN, c, ce_spread=0.1, pe_spread=9.0)
check("wide PE spread blocks a down-drive", not r["locked"], str(r["reasons"]))
r = run(DOWN, c, ce_spread=9.0, pe_spread=0.4)
check("tight PE spread lets a down-drive through", r["locked"], str(r["reasons"]))
check("down-drive reads pe_spread", r["opt_spread"] == 0.4,
      "opt_spread=%s" % r["opt_spread"])

# a missing quote must never read as zero spread
r = run(UP, c, ce_spread=None, pe_spread=None)
check("missing quote blocks, does not pass as 0", not r["locked"], str(r["reasons"]))
check("names no_quote", "no_quote" in r["reasons"], str(r["reasons"]))
check("opt_spread stays None", r["opt_spread"] is None, repr(r["opt_spread"]))

# boundary
r = run(UP, dict(BASE, max_option_spread_pct=2.0), ce_spread=2.0)
check("spread exactly at the cap passes", r["locked"], str(r["reasons"]))
r = run(UP, dict(BASE, max_option_spread_pct=2.0), ce_spread=2.01)
check("spread just over the cap blocks", not r["locked"], str(r["reasons"]))

# disabled -> v4 behaviour
r = run(UP, dict(BASE, max_option_spread_pct=None), ce_spread=None)
check("gate disabled ignores spread entirely", r["locked"], str(r["reasons"]))

# ---- q_score ordering ----------------------------------------------------
a = run(UP, c, ce_spread=0.2)
b = run(UP, c, ce_spread=1.9)
check("tighter quote scores higher", a["q_score"] > b["q_score"],
      "%.3f vs %.3f" % (a["q_score"], b["q_score"]))

# ---- v4 G0 still holds ---------------------------------------------------
r = run(UP, c, ltt=int((MO - 66000) * 1000), opn=98.0)
check("stale ltt still blocked", not r["locked"], str(r["reasons"]))
check("G0 precedes G4", r["reasons"] == ["no_opening_trade"], str(r["reasons"]))
r = run(UP, c, ltt="", opn=98.0, pc=98.0)
check("empty ltt falls back to open==prev_close", not r["locked"], str(r["reasons"]))
r = run(UP, c, ltt=int(MO + 3))
check("seconds-scale ltt accepted", r["locked"], str(r["reasons"]))

# ---- blocked symbol must not poison its accumulators ---------------------
tr = {}
for i, p in enumerate([98.0, 97.5, 98.4, 97.9]):
    odc.compute_scan({"L": {"ltp": p, "open": 98.0, "prev_close": 98.0,
                            "volume": 100 * (i + 1), "ltt": int((MO - 66000) * 1000)}},
                     {"L": {"dv": 0, "ce_spread": .5, "pe_spread": .5}},
                     {"L": (0.0, 0.0)}, tr, 1, c)
row = None
for i, p in enumerate(UP):
    row = odc.compute_scan({"L": {"ltp": p, "open": 100.0, "prev_close": 98.0,
                                  "volume": V[i], "ltt": int((MO + 3) * 1000)}},
                           {"L": {"dv": 0, "ce_spread": .5, "pe_spread": .5}},
                           {"L": (0.0, 0.0)}, tr, 1, c)["L"]
check("pre-open chop does not poison efficiency",
      row["locked"] and row["eff"] > 0.9, "eff=%s" % row["eff"])

print()
print("FAILURES: %d %s" % (len(fails), fails if fails else ""))
sys.exit(1 if fails else 0)
