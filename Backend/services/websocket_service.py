"""
websocket_service — thread owner for the WebSocket data pipeline.

Flow:
  1. start_websocket_service: starts data processor first (creates ring buffers), then IO thread.
  2. IO thread (WS_IO) writes raw ticks to state["market_data"]["_raw_feeds"].
  3. Data processor (WS_DataProcessor) reads _raw_feeds → updates stocks, options, ring buffers.
  4. Ring buffers held as module-level ref; accessible externally via get_ring_buffers().

Functions:
  start_websocket_service     — starts data processor + IO threads; returns bool.
  stop_websocket_service      — sets is_running=False to unwind threads.
  get_ring_buffers            — returns {symbol: deque} reference for external callers.
  set_ring_buffers_ref        — called by data processor to register the buffer dict.

Notes:
  - Data processor must start before IO thread — it creates the ring buffers first.
  - Ring buffers are module-level (not in state) to avoid lock overhead on hot-path reads.
"""

import threading
import time
from typing import Dict, Any


# Module-level reference to ring buffers (maintained in data processor thread)
_ring_buffers_ref = None


def start_websocket_service(state: Dict[str, Any]) -> bool:
    """Start WebSocket data pipeline."""
    from data_management.websocket_setup import start_io_thread
    from data_management.websocket_data import start_data_processor

    # Start data processor first (creates ring buffers)
    if not start_data_processor(state):
        print("[WS] ERROR: data processor failed to start")
        return False

    time.sleep(0.5)

    if not start_io_thread(state):
        print("[WS] ERROR: IO thread failed to start")
        return False

    time.sleep(1.0)
    return True


def stop_websocket_service(state: Dict[str, Any]) -> None:
    """Stop WebSocket service."""
    state["system"]["is_running"] = False
    time.sleep(2)


def get_ring_buffers() -> Dict:
    """Get reference to ring buffers."""
    global _ring_buffers_ref
    return _ring_buffers_ref if _ring_buffers_ref else {}


def set_ring_buffers_ref(buffers: Dict) -> None:
    """Set ring buffers reference (called by data processor)."""
    global _ring_buffers_ref
    _ring_buffers_ref = buffers
