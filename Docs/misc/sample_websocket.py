"""
WebSocket IO Module (Upstox-specific)
====================================

Responsibility:
- Own WebSocket lifecycle
- Receive raw messages
- Attach precise timestamps
- Push into raw message queue

Hard rules:
- NO parsing
- NO loops over instruments
- NO buffers
- NO DataFrames
- NO sleeps
"""

import threading
from datetime import datetime
from typing import Dict, List, Optional

import upstox_client
from loguru import logger


# ==============================
# GLOBAL STATE (OWNED HERE)
# ==============================

_STREAMER: Optional[upstox_client.MarketDataStreamerV3] = None
_WS_ACTIVE: bool = False


# ==============================
# PUBLIC ENTRY
# ==============================

def start_websocket_io(*, access_token: str, subscriptions: List[str], raw_queue, config: Dict):
    """
    Starts the WebSocket IO thread.
    """
    global _WS_ACTIVE
    if _WS_ACTIVE:
        logger.warning("WebSocket IO already running")
        return

    _WS_ACTIVE = True
    threading.Thread(
        target=_run_socket_loop,
        name="WebSocket_IO",
        daemon=True,
        args=(access_token, subscriptions, raw_queue, config),
    ).start()

    logger.success("WebSocket IO started")


def stop_websocket_io():
    """
    Gracefully stop WebSocket IO.
    """
    global _WS_ACTIVE, _STREAMER
    _WS_ACTIVE = False

    if _STREAMER:
        try: _STREAMER.disconnect()
        except Exception as e: logger.error(f"WebSocket disconnect error: {e}")

    logger.info("WebSocket IO stopped")


# ==============================
# INTERNALS
# ==============================

def _run_socket_loop(access_token: str, subscriptions: List[str], raw_queue, config: Dict):
    """
    Owns socket lifecycle. Runs in dedicated thread.
    """
    global _STREAMER

    api_client = _build_api_client(access_token)

    def on_open():
        logger.success(f"WebSocket connected | subscribing {len(subscriptions)} instruments")
        _STREAMER.subscribe(subscriptions, config["ws"]["mode"])

    def on_message(message: Dict):
        """
        HOT PATH — must stay O(1)
        """
        ts = datetime.utcnow()
        raw_queue.put((ts, message))

    def on_error(error):
        logger.error(f"WebSocket error: {error}")

    def on_close(code, reason):
        logger.warning(f"WebSocket closed | {code} | {reason}")

    _STREAMER = upstox_client.MarketDataStreamerV3(
        api_client,
        instrumentKeys=subscriptions,
        mode=config["ws"]["mode"],
    )

    _STREAMER.on("open", on_open)
    _STREAMER.on("message", on_message)
    _STREAMER.on("error", on_error)
    _STREAMER.on("close", on_close)

    _STREAMER.auto_reconnect(
        enable=config["ws"]["reconnect_enabled"],
        max_retry_count=config["ws"]["reconnect_max_attempts"],
        retry_interval=config["ws"]["reconnect_interval_sec"],
    )

    logger.info("Connecting WebSocket...")
    _STREAMER.connect()


def _build_api_client(access_token: str) -> upstox_client.ApiClient:
    cfg = upstox_client.Configuration()
    cfg.access_token = access_token
    return upstox_client.ApiClient(cfg)
