"""
tick_recorder — taps the live websocket and writes what it delivers.

Runs as one daemon thread beside the trading threads and shares the existing
broker connection. It does not open a second socket, does not poll, and holds
no lock the trading path needs.

Why a tap and not a poller
--------------------------
on_message stores each frame as _raw_feeds[key] = data, a last-value overwrite
with no queue, and the data processor sweeps that map every ~9 ms. Anything
reading the map on a timer can therefore only ever see the latest value, never
the sequence. Hooking the callback itself is the only way to see every frame.

Safety
------
offer() is called from the websocket hot path. It does a non-blocking put on a
bounded queue and swallows every exception. If the queue is full the frame is
dropped and counted -- the recorder degrades, the feed never does. All parsing
and disk I/O happen on the writer thread.

What it writes, into config["tick_recorder"]["directory"]:
    snap_<name>_<date>.csv   one row per instrument at each snapshot time
    ticks_<date>.csv         every frame inside the full-tick window
    recmeta_<date>.csv       per-10s counters: received, written, dropped, lag
"""

import csv
import os
import queue
import threading
import time
from datetime import datetime, time as dt_time

from loguru import logger

_log = logger.bind(module="TICKREC")

_Q: "queue.Queue" = None          # type: ignore[assignment]
_STATE = None
_STATS = {"recv": 0, "written": 0, "dropped": 0, "lag_sum": 0.0, "lag_n": 0}

DEFAULTS = {
    "enabled": True,
    "directory": "/home/ubuntu/tape",
    "snapshots": [{"name": "pre_open", "at": "08:55:00"},
                  {"name": "post_settlement", "at": "09:09:00"}],
    "tick_window": {"start": "09:15:00", "end": "09:25:00"},
    "queue_maxsize": 200000,
}

FIELDS = [
    "recv_ts", "packet_ts", "instrument_key", "symbol", "kind", "strike",
    "ltp", "ltt", "ltq", "prev_close", "atp", "volume", "oi", "iv",
    "tbq", "tsq",
    "bid1", "bid_qty1", "ask1", "ask_qty1",
    "bid2", "bid_qty2", "ask2", "ask_qty2",
    "bid3", "bid_qty3", "ask3", "ask_qty3",
    "bid4", "bid_qty4", "ask4", "ask_qty4",
    "bid5", "bid_qty5", "ask5", "ask_qty5",
    "delta", "gamma", "theta", "vega", "rho",
    "d_open", "d_high", "d_low", "d_close", "d_volume",
    "m_open", "m_high", "m_low", "m_close", "m_volume",
]
META_FIELDS = ["ts", "recv", "written", "dropped", "qdepth", "mean_lag_ms",
               "n_raw_feeds", "phase"]


# ---------------------------------------------------------------------------
# hot path
# ---------------------------------------------------------------------------

def offer(msg):
    """Called from the websocket callback. Must never raise and never block."""
    q = _Q
    if q is None:
        return
    try:
        q.put_nowait((time.time(), msg))
    except queue.Full:
        _STATS["dropped"] += 1
    except Exception:
        pass


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------

def _f(v):
    try:
        x = float(v)
        return x if x == x else None
    except (TypeError, ValueError):
        return None


def _i(v):
    """int or None. Empty string and 0-length values are None, never 0 --
    ltt is stored as '' before an instrument's first trade, and a zero there
    would read as a 1970 timestamp and pass any staleness check."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return int(x) if x else None


def _parse_hms(s, fallback):
    try:
        h, m, sec = (int(x) for x in str(s).split(":"))
        return dt_time(h, m, sec)
    except Exception:
        return fallback


def _cfg(state):
    """Read our own block straight from source/system_configs.json.

    config_loader maps that file through _load_categorical_system_config, which
    copies known sections only, so an unrecognised key is not guaranteed to
    reach state["config"]. Reading the file removes the coupling entirely.
    """
    c = dict(DEFAULTS)
    try:
        import json
        from pathlib import Path
        p = Path(__file__).resolve().parent.parent.parent / "source" / "system_configs.json"
        user = (json.loads(p.read_text(encoding="utf-8")) or {}).get("tick_recorder") or {}
        c.update({k: v for k, v in user.items()
                  if v is not None and not k.startswith("_")})
    except Exception as exc:
        _log.warning(f"config read failed, using defaults: {exc}")
    return c


def _maps(state):
    """instrument_key -> (symbol, kind, strike)"""
    out = {}
    try:
        from data_management.websocket_utils import (build_stock_token_map,
                                                     build_option_token_map)
        for key, sym in (build_stock_token_map(state) or {}).items():
            out[key] = (sym, "EQ", None)
        for key, v in (build_option_token_map(state) or {}).items():
            sym, typ, strike = v
            out[key] = (sym, typ, strike)
    except Exception as exc:
        _log.warning(f"instrument maps unavailable: {exc}")
    return out


def _row(key, data, recv_ts, packet_ts, imap):
    """Flatten one instrument's frame. Returns None for shapes we don't record."""
    ff = (data.get("fullFeed") or {})
    mf = ff.get("marketFF") or ff.get("indexFF")
    if not mf:
        return None

    sym, kind, strike = imap.get(key, (key, "UNKNOWN", None))
    lp = mf.get("ltpc") or {}
    gk = mf.get("optionGreeks") or {}
    depth = ((mf.get("marketLevel") or {}).get("bidAskQuote")) or []
    ohlc = ((mf.get("marketOHLC") or {}).get("ohlc")) or []
    day = ohlc[0] if len(ohlc) > 0 else {}
    minute = ohlc[1] if len(ohlc) > 1 else {}

    r = {
        "recv_ts": round(recv_ts, 3), "packet_ts": packet_ts,
        "instrument_key": key, "symbol": sym, "kind": kind, "strike": strike,
        "ltp": _f(lp.get("ltp")), "ltt": _i(lp.get("ltt")),
        "ltq": _i(lp.get("ltq")), "prev_close": _f(lp.get("cp")),
        "atp": _f(mf.get("atp")), "volume": _i(mf.get("vtt")),
        "oi": _i(mf.get("oi")), "iv": _f(mf.get("iv")),
        "tbq": _i(mf.get("tbq")), "tsq": _i(mf.get("tsq")),
        "delta": _f(gk.get("delta")), "gamma": _f(gk.get("gamma")),
        "theta": _f(gk.get("theta")), "vega": _f(gk.get("vega")),
        "rho": _f(gk.get("rho")),
        "d_open": _f(day.get("open")), "d_high": _f(day.get("high")),
        "d_low": _f(day.get("low")), "d_close": _f(day.get("close")),
        "d_volume": _i(day.get("vol")),
        "m_open": _f(minute.get("open")), "m_high": _f(minute.get("high")),
        "m_low": _f(minute.get("low")), "m_close": _f(minute.get("close")),
        "m_volume": _i(minute.get("vol")),
    }
    # all five depth levels: level 1 alone hides the size behind the quote,
    # which is what separates a real move from a thin print
    for n in range(5):
        q = depth[n] if n < len(depth) else {}
        r["bid%d" % (n + 1)] = _f(q.get("bidP"))
        r["bid_qty%d" % (n + 1)] = _i(q.get("bidQ"))
        r["ask%d" % (n + 1)] = _f(q.get("askP"))
        r["ask_qty%d" % (n + 1)] = _i(q.get("askQ"))
    return r


def _writer(path, fields):
    new = not os.path.exists(path)
    fh = open(path, "a", newline="")
    w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
    if new:
        w.writeheader()
        fh.flush()
    return fh, w


# ---------------------------------------------------------------------------
# writer thread
# ---------------------------------------------------------------------------

def _loop(state, cfg):
    day = time.strftime("%Y-%m-%d")
    directory = cfg["directory"]
    os.makedirs(directory, exist_ok=True)

    imap = _maps(state)
    _log.info(f"recorder ready — {len(imap)} instruments mapped | dir={directory}")

    t_start = _parse_hms(cfg["tick_window"]["start"], dt_time(9, 15, 0))
    t_end = _parse_hms(cfg["tick_window"]["end"], dt_time(9, 25, 0))
    snaps = [(s.get("name", "snap"), _parse_hms(s.get("at"), dt_time(8, 55, 0)))
             for s in (cfg.get("snapshots") or [])]
    done_snaps = set()

    tfh = tw = None
    mfh, mw = _writer("%s/recmeta_%s.csv" % (directory, day), META_FIELDS)
    last_meta = 0.0

    while state["system"].get("is_running", False):
        try:
            now = datetime.now()
            now_t = now.time()
            in_window = t_start <= now_t <= t_end

            # ---- snapshots: a last-value picture is exactly what a snapshot is
            for name, at in snaps:
                if name in done_snaps or now_t < at:
                    continue
                done_snaps.add(name)
                if not imap:
                    imap = _maps(state)
                _snapshot(state, directory, day, name, imap)

            # ---- drain whatever the socket delivered
            batch = []
            try:
                item = _Q.get(timeout=0.5)
                batch.append(item)
                while len(batch) < 5000:
                    batch.append(_Q.get_nowait())
            except queue.Empty:
                pass

            if batch:
                _STATS["recv"] += len(batch)

            if in_window and batch:
                if tw is None:
                    if not imap:
                        imap = _maps(state)
                    tfh, tw = _writer("%s/ticks_%s.csv" % (directory, day), FIELDS)
                    _log.info("tick window open — recording every frame")
                n = 0
                for recv_ts, msg in batch:
                    pts = msg.get("currentTs")
                    try:
                        pts = int(pts) if pts else None
                    except (TypeError, ValueError):
                        pts = None
                    if pts:
                        _STATS["lag_sum"] += recv_ts * 1000.0 - pts
                        _STATS["lag_n"] += 1
                    for key, data in (msg.get("feeds") or {}).items():
                        r = _row(key, data, recv_ts, pts, imap)
                        if r:
                            tw.writerow(r)
                            n += 1
                if n:
                    tfh.flush()
                    _STATS["written"] += n

            if tw is not None and now_t > t_end:
                tfh.close()
                tw = None
                _log.success(f"tick window closed — {_STATS['written']} rows, "
                             f"{_STATS['dropped']} dropped")

            # ---- counters every 10s, so a silent recorder is visible
            if time.time() - last_meta >= 10:
                last_meta = time.time()
                lag = (_STATS["lag_sum"] / _STATS["lag_n"]) if _STATS["lag_n"] else None
                try:
                    nraw = len(state["market_data"].get("_raw_feeds") or {})
                except Exception:
                    nraw = None
                mw.writerow({"ts": round(time.time(), 3), "recv": _STATS["recv"],
                             "written": _STATS["written"],
                             "dropped": _STATS["dropped"],
                             "qdepth": _Q.qsize() if _Q else 0,
                             "mean_lag_ms": round(lag, 1) if lag is not None else None,
                             "n_raw_feeds": nraw,
                             "phase": "window" if in_window else "idle"})
                mfh.flush()
                _STATS["lag_sum"], _STATS["lag_n"] = 0.0, 0

        except Exception as exc:
            _log.error(f"recorder loop: {exc}")
            time.sleep(1.0)

    for fh in (tfh, mfh):
        try:
            if fh:
                fh.close()
        except Exception:
            pass


def _snapshot(state, directory, day, name, imap):
    """One row per instrument from the current _raw_feeds."""
    path = "%s/snap_%s_%s.csv" % (directory, name, day)
    try:
        with state["locks"]["market_data"]:
            feeds = dict(state["market_data"].get("_raw_feeds") or {})
        ts = time.time()
        fh, w = _writer(path, FIELDS)
        n = 0
        for key, data in feeds.items():
            r = _row(key, data, ts, None, imap)
            if r:
                w.writerow(r)
                n += 1
        fh.flush()
        fh.close()
        _log.success(f"snapshot '{name}' — {n} instruments -> {path}")
    except Exception as exc:
        _log.error(f"snapshot '{name}' failed: {exc}")


# ---------------------------------------------------------------------------
# entry point
# ---------------------------------------------------------------------------

def start(state):
    """Start the recorder thread. Returns True if it was started."""
    global _Q, _STATE
    cfg = _cfg(state)
    if not cfg.get("enabled", True):
        _log.info("disabled by config")
        return False
    if _Q is not None:
        _log.info("already running")
        return True

    _STATE = state
    _Q = queue.Queue(maxsize=int(cfg.get("queue_maxsize", 200000)))
    threading.Thread(target=_loop, name="TickRecorder", args=(state, cfg),
                     daemon=True).start()
    _log.success(f"started | snapshots={[s['name'] for s in cfg['snapshots']]} "
                 f"| window={cfg['tick_window']['start']}-{cfg['tick_window']['end']}")
    return True
