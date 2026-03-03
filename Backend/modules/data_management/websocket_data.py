"""
websocket_data — data processor thread: _raw_feeds → stocks, options, smart snapshots.

Flow:
  1. Build stock_map (instrument_key → symbol) and option_map (instrument_key → (symbol, type, strike)).
  2. Create smart snapshot dicts for stocks, options, nifty, and volume.
  3. Register all snapshot dicts as module-level references for external access.
  4. Each 1ms cycle: update stocks/options SSOT → update current in snapshots → if
     capture_interval has elapsed, save to history, update lookback, recompute metrics.

Smart Snapshot structure per instrument:
  current    — latest tick data (updated every 1ms cycle).
  lookback   — data from ~lookback_seconds ago (updated each capture).
  _history   — small periodic deque (maxlen = lookback_seconds / capture_interval + 1).
  _last_cap  — epoch of the last history capture.
  metrics    — pre-computed indicators updated each capture interval:
               velocity_pct, iv_delta, depth_pressure, composite_score, valid.

Functions:
  start_data_processor          — starts WS_DataProcessor daemon thread; returns True.
  get_ring_buffers_ref          — returns the module-level _STOCK_SNAPSHOTS dict.
  get_option_ring_buffers_ref   — returns the module-level _OPTION_SNAPSHOTS dict.
  get_nifty_ring_buffer_ref     — returns the module-level _NIFTY_SNAPSHOT dict.
  get_stock_volume_buffers_ref  — returns the module-level _STOCK_VOLUME_SNAPSHOTS dict.

Notes:
  - Memory: ~31 small dicts per option instrument vs ~10 000 raw tuples previously.
  - No linear scan at signal time — velocity and other metrics are always pre-computed.
  - All option_snapshot lookups use instrument_key (not symbol) as key.
  - Consumers check snapshot["metrics"]["valid"] before reading metrics.
  - prev_close is read from ltpc.cp (previous-day close), not from OHLC.
"""

import time
import threading
from collections import deque

_NIFTY_INSTRUMENT_KEY = "NSE_INDEX|Nifty 50"

_STOCK_SNAPSHOTS       = None   # {symbol: SmartSnapshot}
_OPTION_SNAPSHOTS      = None   # {instrument_key: SmartSnapshot}
_NIFTY_SNAPSHOT        = None   # single SmartSnapshot dict
_STOCK_VOLUME_SNAPSHOTS = None  # {symbol: SmartSnapshot}


def start_data_processor(state):
    """Start data processor thread."""
    thread = threading.Thread(
        target=_process_loop,
        name="WS_DataProcessor",
        args=(state,),
        daemon=True
    )
    thread.start()
    time.sleep(0.1)
    return True


def get_ring_buffers_ref():
    """Get reference to stock smart snapshots {symbol: SmartSnapshot}."""
    return _STOCK_SNAPSHOTS


def get_option_ring_buffers_ref():
    """Get reference to option smart snapshots {instrument_key: SmartSnapshot}."""
    return _OPTION_SNAPSHOTS


def get_nifty_ring_buffer_ref():
    """Get reference to Nifty 50 smart snapshot dict."""
    return _NIFTY_SNAPSHOT


def get_stock_volume_buffers_ref():
    """Get reference to stock volume smart snapshots {symbol: SmartSnapshot}."""
    return _STOCK_VOLUME_SNAPSHOTS


# ---------------------------------------------------------------------------
# Main processing loop
# ---------------------------------------------------------------------------

def _process_loop(state):
    """Data processor loop."""
    global _STOCK_SNAPSHOTS, _OPTION_SNAPSHOTS, _NIFTY_SNAPSHOT, _STOCK_VOLUME_SNAPSHOTS

    from data_management.websocket_utils import build_stock_token_map, build_option_token_map
    stock_map  = build_stock_token_map(state)
    option_map = build_option_token_map(state)

    # Smart buffer config
    sb_cfg           = state["config"]["websocket"].get("smart_buffer", {})
    lookback_sec     = sb_cfg.get("lookback_seconds", 30)
    capture_interval = sb_cfg.get("capture_interval_seconds", 1)
    weights          = sb_cfg.get("composite_weights", {
        "velocity": 0.5, "iv_delta": 0.25, "depth_pressure": 0.25
    })
    history_maxlen   = int(lookback_sec / max(capture_interval, 0.1)) + 1

    # Initialise smart snapshot dicts
    stock_snapshots = {
        symbol: _make_stock_snapshot(history_maxlen)
        for symbol in state["market_data"]["stocks"].keys()
    }
    _STOCK_SNAPSHOTS = stock_snapshots

    option_snapshots = {
        ikey: _make_option_snapshot(history_maxlen)
        for ikey in option_map.keys()
    }
    _OPTION_SNAPSHOTS = option_snapshots

    nifty_snapshot = _make_stock_snapshot(history_maxlen)
    _NIFTY_SNAPSHOT = nifty_snapshot

    volume_snapshots = {
        symbol: _make_volume_snapshot(history_maxlen)
        for symbol in state["market_data"]["stocks"].keys()
    }
    _STOCK_VOLUME_SNAPSHOTS = volume_snapshots

    print(
        f"[WS] Data processor ready — {len(stock_map)} stocks | {len(option_map)} options | "
        f"smart buffer: {lookback_sec}s lookback / {capture_interval}s capture"
    )

    while state["system"]["is_running"]:
        try:
            _update_stocks(state, stock_map)
            _update_options(state, option_map)
            _update_stock_snapshots(state, stock_snapshots, capture_interval, weights)
            _update_nifty_snapshot(state, nifty_snapshot, capture_interval, weights)
            _update_option_snapshots(state, option_map, option_snapshots, capture_interval, weights)
            _update_volume_snapshots(state, volume_snapshots, capture_interval, weights)
            state["system"]["heartbeats"]["websocket_processor"] = time.time()
            time.sleep(0.001)

        except Exception as e:
            print(f"[WS] DATA ERROR: {e}")
            time.sleep(0.1)


# ---------------------------------------------------------------------------
# Smart snapshot factories
# ---------------------------------------------------------------------------

def _make_option_snapshot(history_maxlen: int) -> dict:
    return {
        "current":   {"ts": 0.0, "ltp": 0.0, "iv": 0.0, "depth_imbalance": 0.0},
        "lookback":  {"ts": 0.0, "ltp": 0.0, "iv": 0.0, "depth_imbalance": 0.0},
        "_history":  deque(maxlen=history_maxlen),
        "_last_cap": 0.0,
        "metrics": {
            "velocity_pct":    0.0,
            "iv_delta":        0.0,
            "depth_pressure":  0.0,
            "composite_score": 0.0,
            "valid":           False,
            "last_updated":    0.0,
        },
    }


def _make_stock_snapshot(history_maxlen: int) -> dict:
    return {
        "current":   {"ts": 0.0, "ltp": 0.0},
        "lookback":  {"ts": 0.0, "ltp": 0.0},
        "_history":  deque(maxlen=history_maxlen),
        "_last_cap": 0.0,
        "metrics": {
            "velocity_pct": 0.0,
            "valid":        False,
            "last_updated": 0.0,
        },
    }


def _make_volume_snapshot(history_maxlen: int) -> dict:
    return {
        "current":   {"ts": 0.0, "volume": 0},
        "lookback":  {"ts": 0.0, "volume": 0},
        "_history":  deque(maxlen=history_maxlen),
        "_last_cap": 0.0,
        "metrics": {
            "volume_delta": 0,
            "valid":        False,
            "last_updated": 0.0,
        },
    }


# ---------------------------------------------------------------------------
# SSOT update functions (stocks + options → state["market_data"])
# These are unchanged from the original implementation.
# ---------------------------------------------------------------------------

def _update_stocks(state, stock_map):
    """Update stock data from _raw_feeds."""
    with state["locks"]["market_data"]:
        raw_feeds = state["market_data"]["_raw_feeds"]
        stocks    = state["market_data"]["stocks"]

        for instrument_key, symbol in stock_map.items():
            feed = raw_feeds.get(instrument_key)
            if not feed:
                continue

            stock = stocks.get(symbol)
            if not stock:
                continue

            try:
                ff   = feed['fullFeed']['marketFF']
                ltpc = ff.get('ltpc', {})
                ltp  = float(ltpc.get('ltp', 0))

                if ltp > 0:
                    stock["ltp"]    = ltp
                    stock["volume"] = int(ff.get('vtt', 0))
                    stock["ltt"]    = int(ltpc.get('ltt', 0))

                    prev_close = float(ltpc.get('cp', 0))
                    if prev_close > 0:
                        stock["prev_close"] = prev_close

                    ohlc_list = ff.get('marketOHLC', {}).get('ohlc', [])
                    if ohlc_list:
                        daily = ohlc_list[0] if len(ohlc_list) > 0 else {}
                        stock["open"] = float(daily.get('open', 0))
                        stock["high"] = float(daily.get('high', 0))
                        stock["low"]  = float(daily.get('low', 0))

                    if stock["prev_close"] > 0:
                        pct = ((ltp - stock["prev_close"]) / stock["prev_close"]) * 100
                        stock["change_pct"] = round(pct, 2)

            except Exception:
                continue


def _update_options(state, option_map):
    """Update option chain data from _raw_feeds."""
    with state["locks"]["market_data"]:
        raw_feeds = state["market_data"]["_raw_feeds"]
        options   = state["market_data"]["options"]

        for instrument_key, (symbol, opt_type, strike) in option_map.items():
            feed = raw_feeds.get(instrument_key)
            if not feed:
                continue

            option_dict = options.get(symbol, {}).get(opt_type, {}).get(strike)
            if not option_dict:
                continue

            try:
                ff = feed['fullFeed']['marketFF']

                ltpc = ff.get('ltpc', {})
                option_dict["ltpc"]["ltp"] = float(ltpc.get('ltp', 0))
                option_dict["ltpc"]["ltt"] = str(ltpc.get('ltt', ''))
                option_dict["ltpc"]["ltq"] = str(ltpc.get('ltq', ''))
                option_dict["ltpc"]["cp"]  = float(ltpc.get('cp', 0))

                bid_ask = ff.get('marketLevel', {}).get('bidAskQuote', [])
                if bid_ask and len(bid_ask) > 0:
                    best = bid_ask[0]
                    option_dict["best_bid"]["price"]    = float(best.get('bidP', 0))
                    option_dict["best_bid"]["quantity"] = int(best.get('bidQ', 0))
                    option_dict["best_ask"]["price"]    = float(best.get('askP', 0))
                    option_dict["best_ask"]["quantity"] = int(best.get('askQ', 0))

                greeks = ff.get('optionGreeks', {})
                if greeks:
                    option_dict["greeks"]["delta"] = float(greeks.get('delta', 0))
                    option_dict["greeks"]["theta"] = float(greeks.get('theta', 0))
                    option_dict["greeks"]["gamma"] = float(greeks.get('gamma', 0))
                    option_dict["greeks"]["vega"]  = float(greeks.get('vega', 0))
                    option_dict["greeks"]["rho"]   = float(greeks.get('rho', 0))

                ohlc_list = ff.get('marketOHLC', {}).get('ohlc', [])
                if len(ohlc_list) >= 1:
                    daily = ohlc_list[0]
                    option_dict["ohlc"]["daily"]["open"]      = float(daily.get('open', 0))
                    option_dict["ohlc"]["daily"]["high"]      = float(daily.get('high', 0))
                    option_dict["ohlc"]["daily"]["low"]       = float(daily.get('low', 0))
                    option_dict["ohlc"]["daily"]["close"]     = float(daily.get('close', 0))
                    option_dict["ohlc"]["daily"]["volume"]    = int(daily.get('vol', 0))
                    option_dict["ohlc"]["daily"]["timestamp"] = str(daily.get('ts', ''))

                if len(ohlc_list) >= 2:
                    interval = ohlc_list[1]
                    option_dict["ohlc"]["interval_1min"]["open"]      = float(interval.get('open', 0))
                    option_dict["ohlc"]["interval_1min"]["high"]      = float(interval.get('high', 0))
                    option_dict["ohlc"]["interval_1min"]["low"]       = float(interval.get('low', 0))
                    option_dict["ohlc"]["interval_1min"]["close"]     = float(interval.get('close', 0))
                    option_dict["ohlc"]["interval_1min"]["volume"]    = int(interval.get('vol', 0))
                    option_dict["ohlc"]["interval_1min"]["timestamp"] = str(interval.get('ts', ''))

                option_dict["atp"] = float(ff.get('atp', 0))
                option_dict["vtt"] = str(ff.get('vtt', ''))
                option_dict["oi"]  = int(ff.get('oi', 0))
                option_dict["iv"]  = float(ff.get('iv', 0))
                option_dict["tbq"] = int(ff.get('tbq', 0))
                option_dict["tsq"] = int(ff.get('tsq', 0))

            except Exception:
                continue


# ---------------------------------------------------------------------------
# Smart snapshot update functions
# ---------------------------------------------------------------------------

def _update_stock_snapshots(state, stock_snapshots, capture_interval, weights):
    """Update stock smart snapshots from SSOT stocks dict."""
    current_time = time.time()

    with state["locks"]["market_data"]:
        stocks = state["market_data"]["stocks"]

        for symbol, snap in stock_snapshots.items():
            stock = stocks.get(symbol)
            if not stock:
                continue
            ltp = stock.get("ltp", 0.0)
            if ltp <= 0:
                continue

            snap["current"]["ts"]  = current_time
            snap["current"]["ltp"] = ltp

            if current_time - snap["_last_cap"] >= capture_interval:
                _capture_and_compute_stock(snap, current_time, weights)


def _update_nifty_snapshot(state, nifty_snapshot, capture_interval, weights):
    """Read Nifty 50 index feed → nifty_index SSOT and nifty_snapshot."""
    current_time = time.time()

    with state["locks"]["market_data"]:
        feed = state["market_data"]["_raw_feeds"].get(_NIFTY_INSTRUMENT_KEY)
        if not feed:
            return

        try:
            full_feed = feed.get("fullFeed", {})
            ff = full_feed.get("indexFF") or full_feed.get("marketFF", {})

            ltpc = ff.get("ltpc", {})
            ltp  = float(ltpc.get("ltp", 0))

            if ltp > 0:
                nifty = state["market_data"]["nifty_index"]
                nifty["ltp"] = ltp

                prev_close = float(ltpc.get("cp", 0))
                if prev_close > 0:
                    nifty["prev_close"] = prev_close
                    nifty["change_pct"] = round(((ltp - prev_close) / prev_close) * 100, 2)

                ohlc_list = ff.get("marketOHLC", {}).get("ohlc", [])
                if ohlc_list:
                    daily = ohlc_list[0]
                    nifty["open"] = float(daily.get("open", 0))
                    nifty["high"] = float(daily.get("high", 0))
                    nifty["low"]  = float(daily.get("low", 0))

                nifty_snapshot["current"]["ts"]  = current_time
                nifty_snapshot["current"]["ltp"] = ltp

                if current_time - nifty_snapshot["_last_cap"] >= capture_interval:
                    _capture_and_compute_stock(nifty_snapshot, current_time, weights)

        except Exception:
            pass


def _update_option_snapshots(state, option_map, option_snapshots, capture_interval, weights):
    """Update option smart snapshots from SSOT options dict."""
    current_time = time.time()

    with state["locks"]["market_data"]:
        options = state["market_data"]["options"]

        for instrument_key, (symbol, opt_type, strike) in option_map.items():
            opt = options.get(symbol, {}).get(opt_type, {}).get(strike)
            if not opt:
                continue

            ltp = opt["ltpc"]["ltp"]
            if ltp <= 0:
                continue

            iv  = opt.get("iv", 0.0)
            tbq = opt.get("tbq", 0)
            tsq = opt.get("tsq", 0)
            depth_imbalance = (tbq - tsq) / (tbq + tsq) if (tbq + tsq) > 0 else 0.0

            snap = option_snapshots.get(instrument_key)
            if snap is None:
                continue

            snap["current"]["ts"]              = current_time
            snap["current"]["ltp"]             = ltp
            snap["current"]["iv"]              = iv
            snap["current"]["depth_imbalance"] = depth_imbalance

            if current_time - snap["_last_cap"] >= capture_interval:
                _capture_and_compute_option(snap, current_time, weights)


def _update_volume_snapshots(state, volume_snapshots, capture_interval, weights):
    """Update stock volume smart snapshots from SSOT stocks dict."""
    current_time = time.time()

    with state["locks"]["market_data"]:
        stocks = state["market_data"]["stocks"]

        for symbol, snap in volume_snapshots.items():
            stock = stocks.get(symbol)
            if not stock:
                continue
            volume = stock.get("volume", 0)
            if volume <= 0:
                continue

            snap["current"]["ts"]     = current_time
            snap["current"]["volume"] = volume

            if current_time - snap["_last_cap"] >= capture_interval:
                _capture_and_compute_volume(snap, current_time, weights)


# ---------------------------------------------------------------------------
# Capture + metric computation helpers
# ---------------------------------------------------------------------------

def _capture_and_compute_stock(snap: dict, current_time: float, weights: dict) -> None:
    """Save current data to history; update lookback; recompute stock velocity."""
    snap["_history"].append(dict(snap["current"]))
    snap["_last_cap"] = current_time

    hist = snap["_history"]
    if len(hist) < 2:
        return

    lookback = hist[0]
    snap["lookback"] = dict(lookback)

    ref_ltp = lookback.get("ltp", 0.0)
    cur_ltp = snap["current"]["ltp"]
    if ref_ltp <= 0 or cur_ltp <= 0:
        snap["metrics"]["valid"] = False
        return

    snap["metrics"]["velocity_pct"] = round(((cur_ltp - ref_ltp) / ref_ltp) * 100, 4)
    snap["metrics"]["valid"]        = True
    snap["metrics"]["last_updated"] = current_time


def _capture_and_compute_option(snap: dict, current_time: float, weights: dict) -> None:
    """Save current data to history; update lookback; recompute option metrics."""
    snap["_history"].append(dict(snap["current"]))
    snap["_last_cap"] = current_time

    hist = snap["_history"]
    if len(hist) < 2:
        return

    lookback = hist[0]
    snap["lookback"] = dict(lookback)

    ref_ltp = lookback.get("ltp", 0.0)
    cur_ltp = snap["current"]["ltp"]
    if ref_ltp <= 0 or cur_ltp <= 0:
        snap["metrics"]["valid"] = False
        return

    velocity_pct   = round(((cur_ltp - ref_ltp) / ref_ltp) * 100, 4)
    iv_delta       = round(snap["current"]["iv"] - lookback.get("iv", 0.0), 4)
    depth_pressure = round(snap["current"]["depth_imbalance"], 4)

    vel_w   = weights.get("velocity",      0.5)
    iv_w    = weights.get("iv_delta",      0.25)
    depth_w = weights.get("depth_pressure", 0.25)

    composite = round(
        velocity_pct * vel_w + iv_delta * iv_w + depth_pressure * depth_w, 4
    )

    snap["metrics"]["velocity_pct"]    = velocity_pct
    snap["metrics"]["iv_delta"]        = iv_delta
    snap["metrics"]["depth_pressure"]  = depth_pressure
    snap["metrics"]["composite_score"] = composite
    snap["metrics"]["valid"]           = True
    snap["metrics"]["last_updated"]    = current_time


def _capture_and_compute_volume(snap: dict, current_time: float, weights: dict) -> None:
    """Save current volume to history; compute volume delta."""
    snap["_history"].append(dict(snap["current"]))
    snap["_last_cap"] = current_time

    hist = snap["_history"]
    if len(hist) < 2:
        return

    lookback = hist[0]
    snap["lookback"] = dict(lookback)

    snap["metrics"]["volume_delta"] = snap["current"]["volume"] - lookback.get("volume", 0)
    snap["metrics"]["valid"]        = True
    snap["metrics"]["last_updated"] = current_time
