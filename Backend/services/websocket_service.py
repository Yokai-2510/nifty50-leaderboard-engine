"""
websocket_service — thread owner for the WebSocket data pipeline.

Flow:
  1. start_websocket_service: starts data processor first, then IO thread.
  2. IO thread (WS_IO) writes raw ticks to state["market_data"]["_raw_feeds"].
  3. Data processor (WS_DataProcessor) reads _raw_feeds -> updates stocks, options, nifty_index.

Functions:
  start_websocket_service     — starts data processor + IO threads; returns bool.
  stop_websocket_service      — sets is_running=False to unwind threads.

Notes:
  - Data processor must start before IO thread.
"""

import time
from typing import Dict, Any
from loguru import logger

_log = logger.bind(module="WS")


def start_websocket_service(state: Dict[str, Any]) -> bool:
    """Start WebSocket data pipeline."""
    from data_management.websocket_setup import start_io_thread
    from data_management.websocket_data import start_data_processor

    # Start data processor first
    if not start_data_processor(state):
        _log.error("data processor failed to start")
        return False

    time.sleep(0.5)

    if not start_io_thread(state):
        _log.error("IO thread failed to start")
        return False

    time.sleep(1.0)

    if state["config"]["instruments"].get("dynamic_subscription", {}).get("enabled", False):
        from data_management.subscription_manager import start_subscription_manager
        start_subscription_manager(state)
        _log.info("dynamic subscription manager started")

    return True


def stop_websocket_service(state: Dict[str, Any]) -> None:
    """Stop WebSocket service."""
    state["system"]["is_running"] = False
    time.sleep(2)
