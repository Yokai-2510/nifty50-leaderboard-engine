"""Unified session recorder -- stocks and every option strike, from 08:40.

Replaces wide_recorder.py + chain_recorder.py, which between them lost four
things:

  1. They started at 09:10, so pre-open (09:00-09:08), the settlement auction
     (09:08-09:12) and the equilibrium open price were never recorded. The
     opening price is DISCOVERED in that auction; a strategy that reacts to
     the gap is reacting to something already knowable at 09:08.

  2. Neither wrote any freshness marker. The screener endpoints keep serving
     their last computed rows after the websocket stops, so a tape row taken
     at 08:51 on a dead socket is indistinguishable from a live one. Every
     row here carries the instrument's own exchange timestamp (ltt), and
     meta_*.csv logs the websocket heartbeat age for every scan.

  3. The chain recorder read option volume from a key the feed parser never
     writes, so that column was null all along, and it never captured ltt,
     atp, tbq/tsq, rho, or the per-strike daily OHLC -- which is the option's
     own high, the number the whole exit question turns on.

  4. Fixed cadence. The open is where resolution matters and 09:45-15:30 is
     where it does not.

Cadence
    08:40 - 09:14:59   1.0s   all strikes    pre-open, settlement, gap
    09:15 - 09:20:00   0.1s   all strikes    everything the feed pushes
    09:20 - 09:45:00   1.0s   all strikes
    09:45 - stop       1.0s   ATM +/- 3

What "every tick" can and cannot mean here
------------------------------------------
The engine does not queue ticks and neither can we. on_message writes
_raw_feeds[key] = data, a last-value overwrite with no queue, and a separate
thread sweeps all ~1600 instruments every 8.7ms. So the trading engine itself
sees last-known-value at roughly 100 Hz, never a tick sequence.

That is not a client defect: Upstox v3 "full" mode is a SNAPSHOT stream --
LTP, 5-level depth, OHLC and greeks pushed about once a second per instrument
-- not a trade-by-trade tape. There is no per-tick stream on this channel to
capture at any polling rate.

What IS fully capturable is every distinct packet, and that is what this does:
poll at 10 Hz across the open, roughly 10x the push rate, and write a row only
when something about that instrument actually changed. Duplicates are dropped,
so the poll rate does not inflate the output -- raising it only narrows the
window in which two updates could collapse into one.

meta_*.csv records feed_ts, the broker's own packet clock, so packet loss and
true feed lag are measurable from the tape rather than assumed.
"""
import csv
import gzip
import json
import os
import shutil
import sys
import time
import urllib.request

BASE = "http://127.0.0.1:8080"
DAY = time.strftime("%Y-%m-%d")
DIR = os.environ.get("TAPE_DIR", "/home/ubuntu/tape")
STOP_AT = sys.argv[1] if len(sys.argv) > 1 else "15:35"
# TAPE_PHASE forces one cadence for a dry run, so the fast path can be
# exercised outside 09:15-09:30.
FORCE = os.environ.get("TAPE_PHASE", "")

# (until, interval, width, label)
#
# The feed itself is the ceiling here. Upstox v3 "full" mode is a SNAPSHOT
# stream -- LTP, 5-level depth, OHLC and greeks pushed roughly once a second
# per instrument -- not a trade-by-trade tape, so there is no per-tick stream
# to capture however fast we poll. What is capturable is every distinct packet,
# and 10 Hz across the open leaves ~10x headroom over the push rate.
PHASES = [
    ("09:15", 1.0, 99, "preopen"),
    ("09:20", 0.1, 99, "open"),
    ("09:45", 1.0, 99, "early"),
    ("23:59", 1.0, 3, "session"),
]

S_FIELDS = ["ts", "symbol", "ltp", "vwap", "volume", "ltt", "open", "high",
            "low", "prev_close", "change_pct"]
O_FIELDS = ["ts", "symbol", "side", "strike", "is_atm", "spot", "ltp", "ltt",
            "ltq", "prev_close", "bid", "bid_qty", "ask", "ask_qty", "oi",
            "volume", "atp", "tbq", "tsq", "iv", "delta", "gamma", "theta",
            "vega", "rho", "d_open", "d_high", "d_low", "d_close", "d_volume",
            "m_open", "m_high", "m_low", "m_close", "m_volume",
            "buy_vol", "sell_vol"]
M_FIELDS = ["ts", "phase", "market_status", "session_date", "trading_active",
            "ws_age", "feed_ts", "feed_lag_ms", "n_raw_feeds", "triad_ts",
            "n_stocks", "n_options", "n_stock_written", "n_opt_written",
            "build_ms", "fetch_ms", "err"]

# fields whose change means the instrument moved. Greeks and IV are excluded:
# they are recomputed continuously off spot, so including them would defeat
# the dedup entirely and write every strike on every scan.
S_KEY = ("ltp", "volume", "ltt", "high", "low")
O_KEY = ("ltp", "ltt", "bid", "bid_qty", "ask", "ask_qty", "oi", "volume",
         "tbq", "tsq", "buy_vol", "sell_vol")

os.makedirs(DIR, exist_ok=True)


def opener(path, fields):
    new = not os.path.exists(path)
    fh = open(path, "a", newline="")
    w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
    if new:
        w.writeheader()
        fh.flush()
    return fh, w


sfh, sw = opener("%s/stk_%s.csv" % (DIR, DAY), S_FIELDS)
ofh, ow = opener("%s/opt_%s.csv" % (DIR, DAY), O_FIELDS)
mfh, mw = opener("%s/meta_%s.csv" % (DIR, DAY), M_FIELDS)


def phase_now(hm):
    if FORCE:
        for until, interval, width, label in PHASES:
            if label == FORCE:
                return interval, width, label
    for until, interval, width, label in PHASES:
        if hm < until:
            return interval, width, label
    return 5.0, 3, "session"


def fetch(width, want_opts):
    t0 = time.time()
    url = "%s/market/tape?width=%d&options=%d" % (BASE, width, 1 if want_opts else 0)
    with urllib.request.urlopen(url, timeout=20) as r:
        d = json.load(r)
    return d, round((time.time() - t0) * 1000, 1)


last_s, last_o = {}, {}
scans = w_s = w_o = 0
print("recorder up %s  stop %s  dir %s" % (DAY, STOP_AT, DIR), flush=True)

while True:
    loop_t0 = time.time()
    hm = time.strftime("%H:%M")
    interval, width, label = phase_now(hm)
    err = ""
    try:
        # Before the chain is built the options list is empty and asking for
        # it just wastes a lock acquisition on the trading process.
        d, fetch_ms = fetch(width, True)
        meta = d.get("meta") or {}
        ts = round(time.time(), 3)

        ns = no = 0
        for r in (d.get("stocks") or []):
            k = r.get("symbol")
            sig = tuple(r.get(c) for c in S_KEY)
            if not k or last_s.get(k) == sig:
                continue
            last_s[k] = sig
            r["ts"] = ts
            sw.writerow(r)
            ns += 1
        for r in (d.get("options") or []):
            k = (r.get("symbol"), r.get("side"), r.get("strike"))
            sig = tuple(r.get(c) for c in O_KEY)
            if last_o.get(k) == sig:
                continue
            last_o[k] = sig
            r["ts"] = ts
            ow.writerow(r)
            no += 1

        if ns:
            sfh.flush()
        if no:
            ofh.flush()
        w_s += ns
        w_o += no
        scans += 1

        mw.writerow({"ts": ts, "phase": label,
                     "market_status": meta.get("market_status"),
                     "session_date": meta.get("session_date"),
                     "trading_active": meta.get("trading_active"),
                     "ws_age": meta.get("ws_age"),
                     "feed_ts": meta.get("feed_ts"),
                     "feed_lag_ms": meta.get("feed_lag_ms"),
                     "n_raw_feeds": meta.get("n_raw_feeds"),
                     "triad_ts": meta.get("triad_ts"),
                     "n_stocks": meta.get("n_stocks"),
                     "n_options": meta.get("n_options"),
                     "n_stock_written": ns, "n_opt_written": no,
                     "build_ms": meta.get("build_ms"), "fetch_ms": fetch_ms,
                     "err": meta.get("error", "")})
        mfh.flush()
    except Exception as exc:
        err = str(exc)[:90]
        try:
            mw.writerow({"ts": round(time.time(), 3), "phase": label, "err": err})
            mfh.flush()
        except Exception:
            pass

    if time.strftime("%H:%M") >= STOP_AT:
        break
    time.sleep(max(0.05, interval - (time.time() - loop_t0)))

for fh in (sfh, ofh, mfh):
    fh.close()
print("done: %d scans, %d stock rows, %d option rows" % (scans, w_s, w_o), flush=True)

# Compress in place once the session is over -- roughly 6x, and nothing else
# needs the plain file after this point. Done at the end rather than streaming
# so a killed process still leaves a readable tape.
for name in ("stk", "opt", "meta"):
    p = "%s/%s_%s.csv" % (DIR, name, DAY)
    if not os.path.exists(p):
        continue
    try:
        with open(p, "rb") as fi, gzip.open(p + ".gz", "wb", 6) as fo:
            shutil.copyfileobj(fi, fo, 1 << 20)
        os.remove(p)
        print("gzipped %s -> %.1f MB" % (p, os.path.getsize(p + ".gz") / 1e6), flush=True)
    except Exception as exc:
        print("gzip failed for %s: %s" % (p, exc), flush=True)

# Retention: the box has 12 GB free and no other cleanup covers this directory.
cutoff = time.time() - 14 * 86400
for f in os.listdir(DIR):
    p = os.path.join(DIR, f)
    try:
        if os.path.isfile(p) and os.path.getmtime(p) < cutoff:
            os.remove(p)
            print("pruned %s" % f, flush=True)
    except OSError:
        pass
