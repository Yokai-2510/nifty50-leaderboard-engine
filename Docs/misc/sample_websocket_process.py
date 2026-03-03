"""
WebSocket Processing Module
===========================

Responsibility:
- Consume raw WebSocket messages
- Parse & normalize ticks
- Update ring buffers (T-N history)
- Update live_feed (current truth)

Hard rules:
- NO WebSocket code
- NO Pandas
- NO sleeps
- Single writer to buffers & live_feed
"""

from datetime import datetime
from typing import Dict
import time

from loguru import logger


# ==============================
# GLOBAL STATE (OWNED HERE)
# ==============================

_RING_BUFFERS: Dict[str, "RingBuffer"] = {}
_LIVE_FEED: Dict[str, Dict] = {}
_ACTIVE: bool = False


# ==============================
# PUBLIC ENTRY
# ==============================

def start_ws_processor(*, raw_queue, instruments: Dict, config: Dict):
    """
    Blocking, tick-driven processor loop.
    Intended to run in a dedicated thread.
    """
    global _ACTIVE
    if _ACTIVE:
        logger.warning("WS processor already running")
        return

    _initialize_ring_buffers(instruments, config)
    _ACTIVE = True
    logger.success("WS processor started")

    while _ACTIVE:
        ts, message = raw_queue.get()      # blocks, no sleep
        _process_raw_message(ts, message)


def stop_ws_processor():
    global _ACTIVE
    _ACTIVE = False
    logger.info("WS processor stopped")


# ==============================
# CORE LOGIC
# ==============================

def _process_raw_message(ts: datetime, message: Dict):
    feeds = message.get("feeds")
    if not feeds:
        return

    now_wall = time.time()

    for instrument_key, payload in feeds.items():
        ltpc = payload.get("ltpc")
        if not ltpc:
            continue

        try:
            ltp = float(ltpc.get("ltp", 0.0))
            if ltp <= 0:
                continue

            close = float(ltpc.get("cp", 0.0))
            ltt = int(ltpc.get("ltt", 0))
            tick_ts = datetime.fromtimestamp(ltt / 1000) if ltt else ts

            _update_ring_buffer(instrument_key, ltp, tick_ts)
            _update_live_feed(instrument_key, ltp, close, tick_ts, now_wall)

        except Exception:
            continue   # malformed tick, ignore silently


# ==============================
# LIVE FEED (NOW)
# ==============================

def _update_live_feed(key: str, ltp: float, close: float, tick_ts: datetime, wall_ts: float):
    _LIVE_FEED[key] = {
        "ltp": ltp,
        "close": close,
        "timestamp": tick_ts,
        "updated_at": wall_ts,
    }


def get_live_feed() -> Dict[str, Dict]:
    """
    Read-only accessor.
    """
    return _LIVE_FEED


# ==============================
# RING BUFFERS (THEN)
# ==============================

class RingBuffer:
    __slots__ = ("size", "buffer")

    def __init__(self, size: int):
        self.size = size
        self.buffer = [None] * size

    def write(self, ts: datetime, ltp: float):
        idx = int(ts.timestamp()) % self.size
        self.buffer[idx] = (ts, ltp)

    def read_at(self, target_ts: datetime, scan: int):
        base = int(target_ts.timestamp())
        for offset in range(scan + 1):
            for sign in (0, -1, 1):
                idx = (base + sign * offset) % self.size
                slot = self.buffer[idx]
                if slot:
                    return slot
        return None, None


def _initialize_ring_buffers(instruments: Dict, config: Dict):
    size = int(config["buffer"]["window_seconds"] / config["buffer"]["resolution_seconds"])
    for key in instruments:
        _RING_BUFFERS[key] = RingBuffer(size)
    logger.success(f"Allocated {len(_RING_BUFFERS)} ring buffers")


def _update_ring_buffer(key: str, ltp: float, ts: datetime):
    rb = _RING_BUFFERS.get(key)
    if rb:
        rb.write(ts, ltp)


def get_ring_buffers() -> Dict[str, RingBuffer]:
    """
    Read-only accessor.
    """
    return _RING_BUFFERS
