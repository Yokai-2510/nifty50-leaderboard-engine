"""End-to-end: start the recorder thread, push frames through offer(), verify
the files it writes.

The thread only starts in phase 2 (08:30), so without this the first proof it
works would arrive at the open. This drives the whole path -- start, snapshot
trigger, queue drain, tick window, meta counters -- against a fake state in
/tmp.
"""
import csv
import glob
import importlib.util
import os
import shutil
import sys
import threading
import time
from datetime import datetime, timedelta

MOD = sys.argv[1]
OUT = "/tmp/rec_e2e"

spec = importlib.util.spec_from_file_location("tr", MOD)
tr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tr)

shutil.rmtree(OUT, ignore_errors=True)
os.makedirs(OUT, exist_ok=True)

now = datetime.now()
snap_at = (now + timedelta(seconds=3)).strftime("%H:%M:%S")
win_end = (now + timedelta(seconds=12)).strftime("%H:%M:%S")

# override config: the real one reads source/system_configs.json
tr._cfg = lambda state: {
    "enabled": True, "directory": OUT,
    "snapshots": [{"name": "testsnap", "at": snap_at}],
    "tick_window": {"start": now.strftime("%H:%M:%S"), "end": win_end},
    "queue_maxsize": 50000,
}
# no instruments_manager in this harness
tr._maps = lambda state: {"NSE_FO|1": ("TCS", "CE", 2400.0),
                          "NSE_EQ|2": ("TCS", "EQ", None)}

state = {"system": {"is_running": True},
         "locks": {"market_data": threading.RLock()},
         "market_data": {"_raw_feeds": {}}}


def frame(ltp, vtt, ltt):
    return {"fullFeed": {"marketFF": {
        "ltpc": {"ltp": ltp, "ltt": str(ltt), "ltq": "50", "cp": 81.2},
        # the real feed sends five levels; sending one would leave levels 2-5
        # legitimately null and the all-null check would flag the fixture
        "marketLevel": {"bidAskQuote": [
            {"bidP": ltp - .05 * n, "bidQ": 300 - 10 * n,
             "askP": ltp + .05 * n, "askQ": 310 - 10 * n}
            for n in range(1, 6)]},
        "optionGreeks": {"delta": .56, "theta": -2.4, "gamma": .002,
                         "vega": 2.4, "rho": .5},
        "marketOHLC": {"ohlc": [
            {"open": 80.0, "high": ltp, "low": 78.2, "close": ltp, "vol": vtt},
            {"open": ltp, "high": ltp, "low": ltp, "close": ltp, "vol": 10}]},
        "atp": ltp, "vtt": str(vtt), "oi": 610584, "iv": .30,
        "tbq": 44100, "tsq": 39200}}}


print("starting recorder (snapshot at %s, window ends %s)" % (snap_at, win_end))
assert tr.start(state) is True, "start() returned False"

# seed _raw_feeds so the snapshot has something to write
with state["locks"]["market_data"]:
    state["market_data"]["_raw_feeds"]["NSE_FO|1"] = frame(86.0, 1000, 1786356599000)
    state["market_data"]["_raw_feeds"]["NSE_EQ|2"] = frame(2400.0, 5000, 1786356599000)

N = 400
for i in range(N):
    tr.offer({"currentTs": str(int(time.time() * 1000) - 40),
              "feeds": {"NSE_FO|1": frame(86.0 + i * 0.01, 1000 + i * 5,
                                          1786356599000 + i)}})
    time.sleep(0.01)

print("offered %d frames; waiting for the window to close..." % N)
time.sleep(14)
state["system"]["is_running"] = False
time.sleep(1.5)

fails = []


def check(name, cond, detail=""):
    print("%-4s %s%s" % ("ok" if cond else "FAIL", name,
                         ("  -- " + detail) if (detail and not cond) else ""))
    if not cond:
        fails.append(name)


print()
print("files:", sorted(os.path.basename(p) for p in glob.glob(OUT + "/*")))

snaps = glob.glob(OUT + "/snap_testsnap_*.csv")
check("snapshot file written", len(snaps) == 1)
if snaps:
    rows = list(csv.DictReader(open(snaps[0])))
    check("snapshot has one row per instrument", len(rows) == 2, "n=%d" % len(rows))
    check("snapshot carries ltp", rows and rows[0]["ltp"] not in ("", "None"))

ticks = glob.glob(OUT + "/ticks_*.csv")
check("tick file written", len(ticks) == 1)
if ticks:
    rows = list(csv.DictReader(open(ticks[0])))
    check("every offered frame recorded", len(rows) == N, "got %d want %d" % (len(rows), N))
    cols = rows[0].keys() if rows else []
    empty = [c for c in cols
             if all(r[c] in ("", "None") for r in rows)]
    # strike is null for EQ only; here all rows are the option, so nothing
    # should be entirely empty
    check("no all-null column", not empty, "empty=%s" % empty)
    check("ltp increments across rows",
          rows and float(rows[-1]["ltp"]) > float(rows[0]["ltp"]))
    check("packet_ts recorded", rows and rows[0]["packet_ts"] not in ("", "None"))
    check("all 5 depth levels present as columns",
          all(("bid%d" % n) in cols for n in range(1, 6)))

meta = glob.glob(OUT + "/recmeta_*.csv")
check("meta file written", len(meta) == 1)
if meta:
    mrows = list(csv.DictReader(open(meta[0])))
    check("meta has rows", len(mrows) >= 1, "n=%d" % len(mrows))
    if mrows:
        last = mrows[-1]
        check("meta counted receipts", int(last["recv"]) >= N,
              "recv=%s" % last["recv"])
        check("meta reports zero drops", int(last["dropped"]) == 0,
              "dropped=%s" % last["dropped"])
        check("meta measured feed lag", last["mean_lag_ms"] not in ("", "None"))

print()
print("FAILURES: %d %s" % (len(fails), fails if fails else ""))
sys.exit(1 if fails else 0)
