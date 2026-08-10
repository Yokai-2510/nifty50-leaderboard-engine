"""Post-open audit of the day's tape -- runs at 09:20, writes to a log.

The recorder's field mapping cannot be fully checked before the websocket is
up, and by the time anyone looks at the tape the session is over. This runs
five minutes into the open and records what actually arrived, so a column that
silently went null -- which is exactly what happened to option volume for
three sessions -- is visible the same morning instead of a week later.
"""
import collections
import csv
import os
import time

DIR = os.environ.get("TAPE_DIR", "/home/ubuntu/tape")
DAY = time.strftime("%Y-%m-%d")


def audit(path, label):
    if not os.path.exists(path):
        print("  %-6s MISSING: %s" % (label, path))
        return
    n = 0
    fill = collections.Counter()
    cols = []
    with open(path, newline="") as fh:
        rd = csv.DictReader(fh)
        cols = rd.fieldnames or []
        for r in rd:
            n += 1
            for k, v in r.items():
                if v not in (None, "", "None"):
                    fill[k] += 1
    print("  %-6s rows=%-8d cols=%d" % (label, n, len(cols)))
    if not n:
        return
    empty = [c for c in cols if fill[c] == 0]
    thin = [(c, fill[c]) for c in cols if 0 < fill[c] < n * 0.05]
    if empty:
        print("     ALL-NULL  : %s" % ", ".join(empty))
    if thin:
        print("     <5%% filled: %s" % ", ".join("%s(%d)" % t for t in thin))
    if not empty and not thin:
        print("     every column populated")


print("=== tape audit %s %s ===" % (DAY, time.strftime("%H:%M:%S")))
audit("%s/stk_%s.csv" % (DIR, DAY), "stocks")
audit("%s/opt_%s.csv" % (DIR, DAY), "options")

# freshness: how long after the recorder started did real data appear?
m = "%s/meta_%s.csv" % (DIR, DAY)
if os.path.exists(m):
    rows = list(csv.DictReader(open(m, newline="")))
    print("  meta   scans=%d" % len(rows))
    first_live = next((r for r in rows
                       if (r.get("n_stocks") or "0").isdigit()
                       and int(r["n_stocks"]) > 0), None)
    if first_live:
        print("     first non-empty scan at %s  market=%s  ws_age=%s"
              % (time.strftime("%H:%M:%S", time.localtime(float(first_live["ts"]))),
                 first_live.get("market_status"), first_live.get("ws_age")))
    else:
        print("     NO SCAN EVER RETURNED DATA -- recorder ran blind")
    errs = [r for r in rows if r.get("err")]
    print("     scans with errors: %d%s"
          % (len(errs), ("  e.g. " + errs[0]["err"]) if errs else ""))
    opened = next((r for r in rows if r.get("market_status") == "OPEN"), None)
    if opened:
        print("     market_status went OPEN at %s"
              % time.strftime("%H:%M:%S", time.localtime(float(opened["ts"]))))
