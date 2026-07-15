"""
websocket_data — data processor thread: _raw_feeds -> stocks, options, nifty_index SSOT.

Flow:
  1. Build stock_map (instrument_key -> symbol) and option_map (instrument_key -> (symbol, type, strike)).
  2. Each 1ms cycle: update stocks/options/nifty SSOT from _raw_feeds.

Functions:
  start_data_processor          — starts WS_DataProcessor daemon thread; returns True.

Notes:
  - All option lookups use instrument_key (not symbol) as key.
  - prev_close is read from ltpc.cp (previous-day close), not from OHLC.
"""

import time
import threading
from loguru import logger

_NIFTY_INSTRUMENT_KEY = "NSE_INDEX|Nifty 50"
_log = logger.bind(module="WS")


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


# ---------------------------------------------------------------------------
# Main processing loop
# ---------------------------------------------------------------------------

def _process_loop(state):
    """Data processor loop."""
    from data_management.websocket_utils import build_stock_token_map, build_option_token_map
    stock_map  = build_stock_token_map(state)
    option_map = build_option_token_map(state)

    _log.info(
        f"Data processor ready — {len(stock_map)} stocks | {len(option_map)} options"
    )

    while state["system"]["is_running"]:
        try:
            _update_stocks(state, stock_map)
            _update_options(state, option_map)
            _update_nifty(state)
            state["system"]["heartbeats"]["websocket_processor"] = time.time()
            time.sleep(0.001)

        except Exception as e:
            _log.error(f"DATA ERROR: {e}")
            time.sleep(0.1)


# ---------------------------------------------------------------------------
# SSOT update functions (stocks + options + nifty -> state["market_data"])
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
                    vtt_now = int(ff.get('vtt', 0))
                    # Session VWAP, accumulated from per-tick incremental volume:
                    #   VWAP = Σ(ltp · Δvtt) / Σ(Δvtt)
                    # Parameter-free session anchor used by TRIAD (S1: spot vs VWAP).
                    prev_vtt = stock.get("_vwap_prev_vtt")
                    dv = (vtt_now - prev_vtt) if (prev_vtt is not None and vtt_now >= prev_vtt) else 0
                    if dv > 0:
                        stock["_vwap_pv"]  = stock.get("_vwap_pv", 0.0)  + ltp * dv
                        stock["_vwap_vol"] = stock.get("_vwap_vol", 0.0) + dv
                    stock["_vwap_prev_vtt"] = vtt_now
                    if stock.get("_vwap_vol", 0.0) > 0:
                        stock["vwap"] = round(stock["_vwap_pv"] / stock["_vwap_vol"], 4)

                    stock["ltp"]    = ltp
                    stock["volume"] = vtt_now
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

                # ── Order-flow accumulation (executed buy vs sell volume) ──────
                # Upstox does not expose aggressor side, so we classify each
                # volume increment (Δvtt) with the quote rule (Lee-Ready):
                #   trade price >= best ask  -> buyer-initiated  (buy volume)
                #   trade price <= best bid  -> seller-initiated (sell volume)
                #   otherwise                -> tick rule, then midpoint tie-break
                # Using Δvtt (not ltq) makes this robust to our sampling cadence:
                # it captures all traded volume even if individual ticks are missed.
                # Accumulators live on the option_dict and reset naturally each day
                # when the chain is rebuilt at pre-market.
                _accumulate_option_flow(
                    option_dict,
                    vtt_now=int(ff.get('vtt', 0) or 0),
                    ltp=float(ltpc.get('ltp', 0) or 0),
                    bid=option_dict["best_bid"]["price"],
                    ask=option_dict["best_ask"]["price"],
                )

            except Exception:
                continue


def _accumulate_option_flow(option_dict, vtt_now: int, ltp: float, bid: float, ask: float) -> None:
    """Classify the volume traded since the last tick into buy/sell buckets.

    Stores running totals under option_dict["flow"]:
      buy_vol, sell_vol  — session-cumulative aggressor-classified volume
      _prev_vtt, _prev_ltp — internal state for delta + tick-rule fallback
    """
    flow = option_dict.get("flow")
    if flow is None:
        flow = {"buy_vol": 0, "sell_vol": 0, "_prev_vtt": None, "_prev_ltp": None}
        option_dict["flow"] = flow

    prev_vtt = flow["_prev_vtt"]
    if prev_vtt is None:
        # First tick of the session for this strike — set a baseline so we never
        # mis-classify the pre-existing cumulative volume backlog.
        flow["_prev_vtt"] = vtt_now
        flow["_prev_ltp"] = ltp
        return

    dvol = vtt_now - prev_vtt
    if dvol <= 0:
        # No new trades (==0) or a counter reset/rollover (<0): just re-baseline.
        if dvol < 0:
            flow["_prev_vtt"] = vtt_now
            flow["_prev_ltp"] = ltp
        return

    if ask > 0 and ltp >= ask:
        flow["buy_vol"] += dvol
    elif bid > 0 and ltp <= bid:
        flow["sell_vol"] += dvol
    else:
        prev_ltp = flow["_prev_ltp"] or ltp
        if ltp > prev_ltp:
            flow["buy_vol"] += dvol
        elif ltp < prev_ltp:
            flow["sell_vol"] += dvol
        else:
            mid = (bid + ask) / 2 if (bid > 0 and ask > 0) else ltp
            if ltp >= mid:
                flow["buy_vol"] += dvol
            else:
                flow["sell_vol"] += dvol

    flow["_prev_vtt"] = vtt_now
    flow["_prev_ltp"] = ltp


def _update_nifty(state):
    """Read Nifty 50 index feed -> nifty_index SSOT."""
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

        except Exception:
            pass
