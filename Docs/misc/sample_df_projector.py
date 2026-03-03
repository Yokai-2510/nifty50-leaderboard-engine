"""
DataFrame Projector Module
==========================

Responsibility:
- Update Equity DataFrame (LTP, Change_%)
- Resolve T-30 from ring buffers
- Update Option DataFrame (ltp_t_minus_30, net_delta)
- Single writer to all DataFrames

Hard rules:
- NO WebSocket
- NO sleeps in hot path
- Pandas lives ONLY here
"""

from datetime import datetime, timedelta
from typing import Dict
import pandas as pd
from loguru import logger

# read-only accessors from processor
from ws_processor import get_live_feed, get_ring_buffers


# ==============================
# GLOBAL STATE (OWNED HERE)
# ==============================

_ACTIVE: bool = False


# ==============================
# PUBLIC ENTRY
# ==============================

def start_df_projector(*, state: Dict, config: Dict):
    """
    Blocking, tick-driven projector loop.
    Must run in exactly ONE thread.
    """
    global _ACTIVE
    if _ACTIVE:
        logger.warning("DF projector already running")
        return

    _ACTIVE = True
    logger.success("DF projector started")

    while _ACTIVE:
        _project_equity_df(state)
        _project_option_df(state, config)


def stop_df_projector():
    global _ACTIVE
    _ACTIVE = False
    logger.info("DF projector stopped")


# ==============================
# EQUITY DF
# ==============================

def _project_equity_df(state: Dict):
    live = get_live_feed()
    df: pd.DataFrame = state["equity_df"]
    now = datetime.utcnow()

    for i, row in df.iterrows():
        key = row["Symbol"]
        tick = live.get(key)
        if not tick:
            continue

        ltp = tick["ltp"]
        close = tick["close"]

        df.at[i, "LTP"] = ltp
        df.at[i, "Timestamp"] = now

        if close > 0:
            df.at[i, "Change_%"] = round(((ltp - close) / close) * 100, 2)


# ==============================
# OPTION DF (T-30 CORE)
# ==============================

def _project_option_df(state: Dict, config: Dict):
    live = get_live_feed()
    buffers = get_ring_buffers()
    df: pd.DataFrame = state["option_df"]

    lookback = config["t30"]["seconds"]
    scan = config["t30"]["scan_radius"]

    now = datetime.utcnow()
    target_ts = now - timedelta(seconds=lookback)

    for i, row in df.iterrows():
        key = row["Instrument_Key"]

        tick = live.get(key)
        rb = buffers.get(key)
        if not tick or not rb:
            continue

        ltp_now = tick["ltp"]
        df.at[i, "LTP"] = ltp_now
        df.at[i, "ref_timestamp"] = tick["timestamp"]

        ts_30, ltp_30 = _resolve_t_minus(rb, target_ts, scan)
        if ltp_30 is None:
            continue

        df.at[i, "ltp_t_minus_30"] = ltp_30
        df.at[i, "timestamp_30s"] = ts_30
        df.at[i, "net_delta"] = round(ltp_now - ltp_30, 2)


# ==============================
# T-30 RESOLUTION
# ==============================

def _resolve_t_minus(rb, target_ts: datetime, scan: int):
    """
    Bounded O(1) lookup.
    """
    base = int(target_ts.timestamp())

    for offset in range(scan + 1):
        for sign in (0, -1, 1):
            idx = (base + sign * offset) % rb.size
            slot = rb.buffer[idx]
            if slot:
                return slot[0], slot[1]

    return None, None
