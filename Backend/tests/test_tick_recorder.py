"""Functional test for the tick recorder's frame flattening and hot path.

The parts that can actually break: field names against the real feed shape,
the string/empty coercions, index frames that have no depth or greeks, and the
guarantee that offer() never raises into the websocket callback.
"""
import sys
import importlib.util
import queue

MOD = sys.argv[1] if len(sys.argv) > 1 else "src/tick_recorder.py"
spec = importlib.util.spec_from_file_location("tr", MOD)
tr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tr)

fails = []


def check(name, cond, detail=""):
    print("%-4s %s%s" % ("ok" if cond else "FAIL", name,
                         ("  -- " + detail) if (detail and not cond) else ""))
    if not cond:
        fails.append(name)


IMAP = {"NSE_FO|1": ("TCS", "CE", 2400.0),
        "NSE_EQ|2": ("TCS", "EQ", None),
        "NSE_INDEX|Nifty 50": ("NIFTY", "INDEX", None)}

OPTION = {"fullFeed": {"marketFF": {
    "ltpc": {"ltp": 86.65, "ltt": "1786356599000", "ltq": "175", "cp": 81.2},
    "marketLevel": {"bidAskQuote": [
        {"bidP": 85.85, "bidQ": 309, "askP": 86.95, "askQ": 350},
        {"bidP": 85.80, "bidQ": 200, "askP": 87.00, "askQ": 250},
        {"bidP": 85.75, "bidQ": 100, "askP": 87.05, "askQ": 150},
        {"bidP": 85.70, "bidQ": 90, "askP": 87.10, "askQ": 80},
        {"bidP": 85.65, "bidQ": 70, "askP": 87.15, "askQ": 60}]},
    "optionGreeks": {"delta": 0.5636, "theta": -2.4469, "gamma": 0.0021,
                     "vega": 2.4139, "rho": 0.51},
    "marketOHLC": {"ohlc": [
        {"open": 80.0, "high": 91.4, "low": 78.2, "close": 86.65, "vol": 128450},
        {"open": 86.0, "high": 87.1, "low": 85.9, "close": 86.65, "vol": 1200}]},
    "atp": 85.1, "vtt": "128450", "oi": 610584, "iv": 0.3039,
    "tbq": 44100, "tsq": 39200}}}

# before the first trade: ltt and vtt are empty strings, no depth, no greeks
PRISTINE = {"fullFeed": {"marketFF": {
    "ltpc": {"ltp": 0.0, "ltt": "", "ltq": "", "cp": 81.2},
    "marketLevel": {"bidAskQuote": []},
    "optionGreeks": {},
    "marketOHLC": {"ohlc": []},
    "atp": 0.0, "vtt": "", "oi": 0, "iv": 0.0, "tbq": 0, "tsq": 0}}}

INDEX = {"fullFeed": {"indexFF": {
    "ltpc": {"ltp": 24500.5, "ltt": "1786356599000", "cp": 24400.0},
    "marketOHLC": {"ohlc": [
        {"open": 24450.0, "high": 24560.0, "low": 24440.0,
         "close": 24500.5, "vol": 0}]}}}}

JUNK = {"nothing": {}}

# ---- 1. option frame ----------------------------------------------------
r = tr._row("NSE_FO|1", OPTION, 1786356600.0, 1786356599123, IMAP)
check("option frame produces a row", r is not None)
want = {"symbol": "TCS", "kind": "CE", "strike": 2400.0, "ltp": 86.65,
        "ltt": 1786356599000, "ltq": 175, "prev_close": 81.2, "atp": 85.1,
        "volume": 128450, "oi": 610584, "tbq": 44100, "tsq": 39200,
        "delta": 0.5636, "rho": 0.51, "d_open": 80.0, "d_high": 91.4,
        "d_volume": 128450, "m_high": 87.1,
        "bid1": 85.85, "ask_qty1": 350, "bid5": 85.65, "ask_qty5": 60}
for k, v in want.items():
    if r.get(k) != v:
        check("field %s" % k, False, "got %r want %r" % (r.get(k), v))
check("all option fields map", not any(f.startswith("field ") for f in fails))
check("row has every declared column", set(r) == set(tr.FIELDS),
      "missing=%s extra=%s" % (set(tr.FIELDS) - set(r), set(r) - set(tr.FIELDS)))

# ---- 2. pre-trade frame -------------------------------------------------
r = tr._row("NSE_FO|1", PRISTINE, 1786356600.0, None, IMAP)
check("pristine frame still produces a row", r is not None)
check("empty ltt is None not 0", r["ltt"] is None, repr(r["ltt"]))
check("empty vtt is None not 0", r["volume"] is None, repr(r["volume"]))
check("absent depth is None", r["bid1"] is None and r["ask_qty5"] is None)
check("absent greeks are None", r["delta"] is None)

# ---- 3. index frame (indexFF, no depth, no greeks) ----------------------
r = tr._row("NSE_INDEX|Nifty 50", INDEX, 1786356600.0, None, IMAP)
check("index frame produces a row", r is not None)
check("index ltp read", r and r["ltp"] == 24500.5)
check("index has no depth", r and r["bid1"] is None)
check("index daily ohlc read", r and r["d_high"] == 24560.0)

# ---- 4. unknown shapes are skipped, not crashed on ----------------------
check("junk frame returns None", tr._row("X", JUNK, 0.0, None, IMAP) is None)
check("unmapped key falls back", (tr._row("NSE_FO|999", OPTION, 0.0, None, IMAP)
                                  or {}).get("kind") == "UNKNOWN")

# ---- 5. hot path never raises ------------------------------------------
tr._Q = None
try:
    tr.offer({"feeds": {}})
    check("offer with no queue is a no-op", True)
except Exception as e:
    check("offer with no queue is a no-op", False, str(e))

tr._Q = queue.Queue(maxsize=1)
tr._STATS["dropped"] = 0
try:
    for _ in range(5):
        tr.offer({"feeds": {}})
    check("offer drops instead of blocking when full", tr._STATS["dropped"] == 4,
          "dropped=%d" % tr._STATS["dropped"])
except Exception as e:
    check("offer drops instead of blocking when full", False, str(e))


class Exploding:
    def __hash__(self):
        raise RuntimeError("boom")


try:
    tr.offer(Exploding())
    check("offer swallows arbitrary failures", True)
except Exception as e:
    check("offer swallows arbitrary failures", False, str(e))

print()
print("FAILURES: %d %s" % (len(fails), fails if fails else ""))
sys.exit(1 if fails else 0)
