"""
portfolio_stream_service — live order/trade updates over the Upstox portfolio
websocket (wss portfolio-stream-feed). Ported from the PCR Momentum infra.

What it does (cache-only by default — deliberately non-invasive):
  * Connects to the Upstox portfolio stream with update_types=order.
  * Every JSON update (order placed / filled / cancelled / rejected) is
    appended to state["orders_stream"]["updates"] (bounded deque) and the
    per-order latest snapshot map state["orders_stream"]["by_order_id"].
  * The frontend /ws "orders" topic streams these to the UI in real time.
  * Order CONFIRMATION still uses the proven REST polling path; this feed is
    an additive, observability-first port. (A later flag can wire it into
    confirm_entry/confirm_exit once it has soaked in production.)

Config (system_configs.json → services.portfolio_stream):
  enabled          — default true (cache + UI stream only; no trading impact)
  reconnect_min_s  — reconnect backoff floor (default 2s)
  reconnect_max_s  — backoff ceiling (default 60s)

Failure model: everything is wrapped; if the `websockets` package is missing
or the feed keeps failing, the thread logs and idles — the trading pipeline
never notices.
"""

import json
import threading
import time
from collections import deque
from typing import Any, Dict

from loguru import logger

_log = logger.bind(module="PORTFOLIO_WS")

_FEED_URL = ("wss://api.upstox.com/v2/feed/portfolio-stream-feed"
             "?update_types=order")


def start_portfolio_stream(state: Dict[str, Any]) -> bool:
    cfg = state.get("config", {}).get("portfolio_stream", {})
    if not cfg.get("enabled", True):
        _log.info("Disabled by config")
        return False

    state.setdefault("orders_stream", {
        "updates":      deque(maxlen=500),
        "by_order_id":  {},
        "connected":    False,
        "last_message": 0.0,
    })

    threading.Thread(target=_stream_loop, name="PortfolioStream",
                     args=(state,), daemon=True).start()
    _log.info("Started (cache-only order update stream)")
    return True


def _stream_loop(state: Dict[str, Any]) -> None:
    cfg     = state.get("config", {}).get("portfolio_stream", {})
    min_b   = float(cfg.get("reconnect_min_s", 2.0))
    max_b   = float(cfg.get("reconnect_max_s", 60.0))
    backoff = min_b

    try:
        import asyncio
        import websockets
    except ImportError:
        _log.warning("websockets package not installed — portfolio stream disabled")
        return

    async def _run_once() -> None:
        token = (state.get("config", {}).get("headers", {})
                 .get("Authorization", "").replace("Bearer ", ""))
        if not token:
            raise RuntimeError("no access token yet")

        headers = {"Authorization": f"Bearer {token}"}
        # websockets>=12 renamed extra_headers → additional_headers
        try:
            conn = websockets.connect(_FEED_URL, additional_headers=headers,
                                      ping_interval=20, ping_timeout=20)
        except TypeError:
            conn = websockets.connect(_FEED_URL, extra_headers=headers,
                                      ping_interval=20, ping_timeout=20)
        async with conn as ws:
            state["orders_stream"]["connected"] = True
            _log.info("Portfolio stream connected")
            async for raw in ws:
                _handle_message(state, raw)

    while state["system"]["is_running"]:
        try:
            state["system"]["heartbeats"]["portfolio_stream"] = time.time()
            asyncio.run(_run_once())
            backoff = min_b   # clean close → quick reconnect
        except Exception as e:
            state["orders_stream"]["connected"] = False
            _log.debug(f"portfolio stream disconnected: {e} — retry in {backoff:.0f}s")
            time.sleep(backoff)
            backoff = min(backoff * 2, max_b)


def _handle_message(state: Dict[str, Any], raw: Any) -> None:
    try:
        update = json.loads(raw) if isinstance(raw, (str, bytes)) else raw
        if not isinstance(update, dict):
            return
        update["_received_at"] = time.time()
        stream = state["orders_stream"]
        stream["updates"].append(update)
        stream["last_message"] = update["_received_at"]
        order_id = str(update.get("order_id", "") or update.get("orderId", ""))
        if order_id:
            stream["by_order_id"][order_id] = update
            # bound the per-order map
            if len(stream["by_order_id"]) > 500:
                for k in list(stream["by_order_id"])[:100]:
                    stream["by_order_id"].pop(k, None)
        status = update.get("status", update.get("order_status", ""))
        _log.info(f"ORDER UPDATE {order_id} → {status}")
    except Exception as e:
        _log.debug(f"portfolio stream message parse failed: {e}")
