"""Functional test for ODC v5 against a synthetic market open.

Five archetypes across 50 symbols:
  DRIVER  strong clean one-directional drive, rising volume, CE demand
  FADER   drives then rolls over
  CHOPPY  same net move but a messy path
  QUIET   barely moves
  DOWNER  clean drive to the downside

A correct implementation locks DRIVER and DOWNER, and rejects the rest.
"""
import random
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "modules"))

from strategy import odc  # noqa: E402

random.seed(5)

KINDS = (["DRIVER"] * 4 + ["DOWNER"] * 3 + ["FADER"] * 8
         + ["CHOPPY"] * 10 + ["QUIET"] * 25)
SYMS = {"S%02d" % i: KINDS[i] for i in range(len(KINDS))}

OPEN = 1000.0
tracker = {}
CFG = {"market_open_epoch": 1786419900}

N = 40
vol = {s: 100000.0 for s in SYMS}
ce_b = {s: 10000.0 for s in SYMS}
ce_s = {s: 10000.0 for s in SYMS}
pe_b = {s: 10000.0 for s in SYMS}
pe_s = {s: 10000.0 for s in SYMS}
scan = {}

for k in range(N):
    f = k / float(N)
    stocks, flow, prem = {}, {}, {}
    for s, kind in SYMS.items():
        if kind == "DRIVER":
            px = OPEN * (1 + 0.016 * f)
            dv, dceb, dpes = 9000, 900, 700
        elif kind == "DOWNER":
            px = OPEN * (1 - 0.015 * f)
            dv, dceb, dpes = 8500, 100, 100
        elif kind == "FADER":
            g = min(f * 2.5, 1.0)
            px = OPEN * (1 + 0.014 * g - 0.010 * max(f - 0.4, 0))
            dv, dceb, dpes = 9000 - 6000 * f, 300, 300
        elif kind == "CHOPPY":
            px = OPEN * (1 + 0.012 * f + 0.004 * random.gauss(0, 1))
            dv, dceb, dpes = 5000, 300, 300
        else:
            px = OPEN * (1 + random.gauss(0, 0.0006))
            dv, dceb, dpes = 2000, 100, 100

        vol[s] += max(dv, 100) * (2 if kind in ("DRIVER", "DOWNER") and k >= 30 else 1)
        if SYMS[s] == "DRIVER":
            ce_b[s] += dceb; pe_s[s] += dpes; ce_s[s] += 100; pe_b[s] += 80
        elif SYMS[s] == "DOWNER":
            pe_b[s] += 900; ce_s[s] += 700; pe_s[s] += 100; ce_b[s] += 80
        else:
            ce_b[s] += dceb; ce_s[s] += dceb; pe_b[s] += dpes; pe_s[s] += dpes

        stocks[s] = {"ltp": px, "open": OPEN, "prev_close": OPEN, "volume": vol[s],
                     "ltt": CFG["market_open_epoch"] + k}
        flow[s] = {"dv": 1.0, "nd": 1.0, "fr": 1.0,
                   "ce_buy": ce_b[s], "ce_sell": ce_s[s],
                   "pe_buy": pe_b[s], "pe_sell": pe_s[s],
                   "ce_spread": 0.5, "pe_spread": 0.5}
        # premium divergence tracks the drive, richer for the demanded side
        drift = (px - OPEN) / OPEN * 100.0
        # CE richens / PE cheapens with an up-drive; mirrored for a down-drive.
        # drift is negative for DOWNER, so d_ce = drift*6 is correctly negative.
        prem[s] = ((drift * 6.0, -drift * 4.0) if SYMS[s] in ("DRIVER", "DOWNER")
                   else (drift * 2.0, -drift * 2.0))

    scan = odc.compute_scan(stocks, flow, prem, tracker, 3, CFG)

assert set(scan) == set(SYMS)
for symbol, kind in SYMS.items():
    row = scan[symbol]
    expected = {"DRIVER": 1, "DOWNER": -1}.get(kind, 0)
    assert row["locked"] == bool(expected), (symbol, kind, row)
    assert row["direction"] == expected, (symbol, kind, row)
