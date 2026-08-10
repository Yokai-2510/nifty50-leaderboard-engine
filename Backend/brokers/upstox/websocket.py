"""
brokers.upstox.websocket — Upstox WebSocket IO thread (HOT PATH).

Responsibility: connect to Upstox MarketDataStreamerV3 and dump raw feed
messages directly into state["market_data"]["_raw_feeds"].
That is the only state mutation performed here.

This module does NOT process feeds, build ring buffers, or build instrument
maps — that all lives in data_management/.

─────────────────────────────────────────────────────────────────────────────
WebSocket Protocol (Upstox MarketDataStreamerV3 — binary protobuf over WSS)
─────────────────────────────────────────────────────────────────────────────
  Connection: wss://api.upstox.com/v2/feed/market-data-feed
  Auth:       Bearer token via upstox_client.Configuration.access_token
  SDK:        upstox-python-sdk  MarketDataStreamerV3

  Subscribe request (sent on_open):
    streamer.subscribe(instrument_keys: List[str], mode: "full" | "quote" | "ltpc")

  Inbound message dict (SDK-decoded from protobuf):
    {
      "feeds": {
        "<instrument_key>": {
          "fullFeed": {
            "marketFF": {               # equity / derivatives
              "ltpc":        { "ltp": float, "ltt": int, "ltq": str, "cp": float },
              "marketLevel": { "bidAskQuote": [{ "bidP": float, "bidQ": int,
                                                 "askP": float, "askQ": int }] },
              "optionGreeks":{ "delta": float, "theta": float, "gamma": float,
                               "vega": float, "rho": float },
              "marketOHLC":  { "ohlc": [{ "open": float, "high": float, "low": float,
                                          "close": float, "vol": int, "ts": str }] },
              "atp": float, "vtt": int, "oi": int, "iv": float, "tbq": int, "tsq": int
            },
            "indexFF": {                # index instruments (Nifty 50 etc.)
              "ltpc":       { "ltp": float, "ltt": int, "cp": float },
              "marketOHLC": { "ohlc": [...] }
            }
          }
        }
      }
    }

State access (the ONLY state reads/writes in this module):
  READ  : state["config"]["headers"]["Authorization"]  — to extract Bearer token
  READ  : state["config"]["websocket"]                 — for heartbeat_interval
  READ  : state["system"]["is_running"]                — loop exit condition
  WRITE : state["market_data"]["_raw_feeds"]           — raw feed dump (under lock)
  WRITE : state["market_data"]["_feed_ts"]             — broker packet time, ms (under lock)
  WRITE : state["system"]["heartbeats"]["websocket_io"] — heartbeat timestamp

Auto-reconnect: enabled (10 attempts, 5 s interval).

Functions:
  start_io_thread — start WS_IO daemon thread; returns True.
"""

import time
import threading

try:
    import upstox_client
except ImportError:
    upstox_client = None


try:
    from data_management.tick_recorder import offer as _tick_offer
except Exception:            # recorder absent or broken -> feed is unaffected
    def _tick_offer(_msg):
        return None


def start_io_thread(state: dict) -> bool:
    """Start the WS_IO daemon thread. Returns True immediately."""
    threading.Thread(
        target=_run_io,
        name="WS_IO",
        args=(state,),
        daemon=True,
    ).start()
    return True


def _run_io(state: dict) -> None:
    """
    IO loop — HOT PATH.
    Connects to Upstox MarketDataStreamerV3 and writes every feed message
    directly to state["market_data"]["_raw_feeds"] under the market_data lock.
    """
    try:
        token = state["config"]["headers"]["Authorization"].split(" ")[1]
    except Exception as e:
        print(f"[WS] ERROR extracting token: {e}")
        return

    if upstox_client is None:
        print("[WS] ERROR: upstox_client SDK not installed")
        return

    config              = upstox_client.Configuration()
    config.access_token = token
    api_client          = upstox_client.ApiClient(config)

    # Build instrument list via data_management layer (avoids circular import;
    # websocket_utils is a pure helper that only reads state["market_data"])
    from data_management.websocket_utils import build_instrument_list
    instruments = build_instrument_list(state)

    message_count    = [0]
    connection_start = [0]
    last_log         = [time.time()]

    dyn_cfg    = state["config"]["instruments"].get("dynamic_subscription", {})
    dynamic_on = dyn_cfg.get("enabled", False)

    def on_open():
        connection_start[0] = time.time()
        if dynamic_on:
            from data_management.subscription_manager import compute_desired_instruments
            sub_range = int(dyn_cfg.get("subscribe_range", 8))
            guard     = int(dyn_cfg.get("min_desired_guard", 20))
            initial   = compute_desired_instruments(state, sub_range)
            if len(initial) < guard:
                initial = set(instruments)   # spots not ready yet — subscribe full mapped set
            streamer.subscribe(list(initial), "full")
            with state["locks"]["market_data"]:
                state["market_data"]["_subscribed"] = set(initial)
            print(
                f"[WS] Connected — {len(initial)} instruments (dynamic ATM±{sub_range}) subscribed"
                f" at {time.strftime('%H:%M:%S')}"
            )
        else:
            streamer.subscribe(instruments, "full")
            print(
                f"[WS] Connected — {len(instruments)} instruments subscribed"
                f" at {time.strftime('%H:%M:%S')}"
            )

    def on_message(msg):
        # HOT PATH — write raw feeds under lock; no processing here
        message_count[0] += 1
        feeds = msg.get("feeds", {})
        if feeds:
            cur_ts = msg.get("currentTs")   # broker-clock packet time (epoch ms, str)
            with state["locks"]["market_data"]:
                if cur_ts:
                    try:
                        state["market_data"]["_feed_ts"] = int(cur_ts)
                    except (TypeError, ValueError):
                        pass
                for key, data in feeds.items():
                    state["market_data"]["_raw_feeds"][key] = data
        # Recorder tap. _raw_feeds is a last-value overwrite, so the frame
        # SEQUENCE only exists here — anything reading the map afterwards can
        # never see more than its own sample rate. Non-blocking, swallows
        # everything, and runs after the feed write so it cannot affect it.
        _tick_offer(msg)

    def on_error(err):
        print(f"[WS] ERROR: {err}")

    def on_close(code, reason):
        print(f"[WS] CLOSED — {code}: {reason}")

    streamer = upstox_client.MarketDataStreamerV3(api_client, [], "full")
    state["market_data"]["_streamer"] = streamer   # published for the dynamic subscription manager
    streamer.on("open",    on_open)
    streamer.on("message", on_message)
    streamer.on("error",   on_error)
    streamer.on("close",   on_close)
    streamer.auto_reconnect(True, 10, 5)
    streamer.connect()

    heartbeat_interval = state["config"]["websocket"].get("heartbeat_interval_seconds", 30)
    while state["system"]["is_running"]:
        if connection_start[0] > 0 and time.time() - last_log[0] >= heartbeat_interval:
            uptime = int(time.time() - connection_start[0])
            print(f"[WS] {uptime // 60}m{uptime % 60}s | msgs: {message_count[0]}")
            state["system"]["heartbeats"]["websocket_io"] = time.time()
            last_log[0] = time.time()
        time.sleep(1)
