"""
subscription_manager — dynamic ATM-following option subscription (optional).

When enabled (config: instruments.dynamic_subscription.enabled), a background
thread keeps the broker WebSocket subscribed to only the ATM ± subscribe_range
CE/PE strikes per symbol, following the live spot. Strikes that drift out of the
window are unsubscribed; strikes that drift in are subscribed. Stocks and the
Nifty index are always kept subscribed.

Design / safety:
  - instruments_manager pre-maps the chain into the SSOT at ATM ± map_range (a
    WIDER superset than the active window), so tick routing already covers any
    strike inside that band. This module only changes what is *subscribed* — it
    never mutates the SSOT or the tick-routing map, so there is no race with the
    data processor's option_map.
  - Needs the live streamer, published to state["market_data"]["_streamer"] by
    brokers.upstox.websocket after connect.
  - Guard: never acts unless the desired set has at least `min_desired_guard`
    instruments, so a transient all-zero-spot read can never unsubscribe the world.
  - Degrades safely: any error is logged and retried next cycle; the initial
    on_open subscription stays in place if this loop never runs.

Functions:
  compute_desired_instruments — desired instrument_key set for the current spots.
  start_subscription_manager  — start the daemon thread; returns True.
"""

import time
import threading
from typing import Dict, Any, Set
from loguru import logger

_NIFTY_INDEX_KEY = "NSE_INDEX|Nifty 50"
_log = logger.bind(module="SUBMGR")


def compute_desired_instruments(state: Dict[str, Any], subscribe_range: int) -> Set[str]:
    """Instrument keys to keep subscribed: Nifty index + all stocks + per-symbol
    ATM ± subscribe_range CE/PE strikes (live spot, prev_close fallback)."""
    desired: Set[str] = {_NIFTY_INDEX_KEY}

    with state["locks"]["market_data"]:
        stocks  = state["market_data"]["stocks"]
        options = state["market_data"]["options"]

        for stock in stocks.values():
            ikey = stock.get("instrument_key")
            if ikey:
                desired.add(ikey)

        for symbol, chains in options.items():
            stock = stocks.get(symbol, {})
            spot  = stock.get("ltp") or stock.get("prev_close") or 0.0
            if spot <= 0:
                continue
            for opt_type in ("CE", "PE"):
                chain   = chains.get(opt_type, {})
                strikes = sorted(chain.keys())
                if not strikes:
                    continue
                atm_idx = min(range(len(strikes)), key=lambda i: abs(strikes[i] - spot))
                lo = max(0, atm_idx - subscribe_range)
                hi = min(len(strikes), atm_idx + subscribe_range + 1)
                for s in strikes[lo:hi]:
                    ikey = chain[s].get("instrument_key")
                    if ikey:
                        desired.add(ikey)
    return desired


def start_subscription_manager(state: Dict[str, Any]) -> bool:
    # Start the WS_SubMgr daemon thread. Returns True immediately.
    threading.Thread(
        target=_manager_loop, name="WS_SubMgr", args=(state,), daemon=True
    ).start()
    return True


def _get_streamer(state: Dict[str, Any], timeout: float = 30.0):
    # Wait (up to timeout) for brokers.upstox.websocket to publish the streamer.
    deadline = time.time() + timeout
    while time.time() < deadline and state["system"]["is_running"]:
        streamer = state["market_data"].get("_streamer")
        if streamer is not None:
            return streamer
        time.sleep(0.5)
    return state["market_data"].get("_streamer")


def _manager_loop(state: Dict[str, Any]) -> None:
    cfg       = state["config"]["instruments"].get("dynamic_subscription", {})
    sub_range = int(cfg.get("subscribe_range", 8))
    poll      = float(cfg.get("poll_interval_sec", 5))
    guard     = int(cfg.get("min_desired_guard", 20))

    streamer = _get_streamer(state)
    if streamer is None:
        _log.error("streamer never appeared — dynamic subscription inactive")
        return

    _log.info(f"Dynamic subscription active — ATM ± {sub_range} strikes, every {poll}s")

    while state["system"]["is_running"]:
        try:
            desired = compute_desired_instruments(state, sub_range)

            # Safety: if spots aren't populated yet (or a bad read), the desired set
            # collapses to ~just stocks — never let that unsubscribe the option world.
            if len(desired) < guard:
                time.sleep(poll)
                continue

            with state["locks"]["market_data"]:
                current = set(state["market_data"].get("_subscribed", set()))

            added   = desired - current
            removed = current - desired

            # Anti-mass-unsubscribe: a normal ATM shift swaps a handful of strikes.
            # Wiping out most of the book while adding nothing signals a degenerate
            # read (e.g. options momentarily missing) — skip rather than unsubscribe.
            if current and not added and len(removed) > 0.5 * len(current):
                _log.warning(f"skipping suspicious mass-unsubscribe ({len(removed)}/{len(current)})")
                time.sleep(poll)
                continue

            if added:
                streamer.subscribe(list(added), "full")
            if removed:
                streamer.unsubscribe(list(removed))

            if added or removed:
                with state["locks"]["market_data"]:
                    state["market_data"]["_subscribed"] = desired
                _log.debug(
                    f"resubscribe +{len(added)} -{len(removed)} "
                    f"→ {len(desired)} active"
                )

        except Exception as e:
            _log.error(f"subscription manager cycle error: {e}")

        time.sleep(poll)
