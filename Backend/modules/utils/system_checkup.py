"""
system_checkup — health checks and pre-trade validation run after data warmup.

Flow:
  1. run_system_checkup: runs all checks sequentially; logs PASS/WARN per check.
  2. If close_positions_on_startup is true, fetches open broker positions and
     places market exit orders for each before strategy starts.
  3. Does NOT abort on check failure — surfaces warnings for operator review.

Checks:
  1. Market data flowing       — at least 10 stocks with ltp > 0.
  2. Nifty index available     — ltp > 0 in market_data["nifty_index"].
  3. Instruments populated     — options map is non-empty.
  4. WebSocket heartbeat fresh — WS_IO heartbeat within the last 60 seconds.
  5. Config sanity             — strategy config key fields are present.

Functions:
  run_system_checkup    — entry point; runs checks + optional position close.

Config keys (system_configs.json → resume):
  close_positions_on_startup — if true, all open broker positions are exited
                               via market orders before strategy starts.
"""

import time
import requests
from typing import Dict, Any

from loguru import logger


def run_system_checkup(state: Dict[str, Any]) -> None:
    log = logger.bind(module="CHECKUP")

    results = [
        ("Market data",     _check_market_data(state)),
        ("Nifty index",     _check_nifty_index(state)),
        ("Instruments",     _check_instruments(state)),
        ("WS heartbeat",    _check_ws_heartbeat(state)),
        ("Strategy config", _check_strategy_config(state)),
    ]

    passed = sum(1 for _, ok in results if ok)
    total  = len(results)
    parts  = [f"{'OK' if ok else 'WARN'} {name}" for name, ok in results]
    summary = " | ".join(parts)

    if passed == total:
        log.success(f"System checkup {passed}/{total} — {summary}")
    else:
        log.warning(f"System checkup {passed}/{total} — {summary}")

    # Optional: close all open broker positions before strategy starts
    resume_cfg = state["config"].get("resume", {})
    if resume_cfg.get("close_positions_on_startup", False):
        _close_broker_positions(state)


# ---------------------------------------------------------------------------
# Broker position close at startup
# ---------------------------------------------------------------------------

def _close_broker_positions(state: Dict[str, Any]) -> None:
    # Fetches broker positions and places MARKET exit orders for any open ones.
    log = logger.bind(module="CHECKUP")
    log.info("close_positions_on_startup enabled — scanning broker positions")

    try:
        positions_url = state["config"]["background_service"]["positions_url"]
        headers       = state["config"].get("headers", {})

        resp = requests.get(positions_url, headers=headers, timeout=10)
        resp.raise_for_status()

        data      = resp.json().get("data", [])
        open_ones = [p for p in data if p.get("quantity", 0) != 0]

        if not open_ones:
            log.info("No open broker positions found")
            return

        log.warning(f"{len(open_ones)} open broker position(s) found — sending exit orders")

        order_url = state["config"]["api"].get("order_place_url", "")
        placed    = 0

        for pos in open_ones:
            try:
                qty  = abs(pos.get("quantity", 0))
                side = "SELL" if pos.get("quantity", 0) > 0 else "BUY"
                sym  = pos.get("trading_symbol", pos.get("instrument_token", "?"))

                payload = {
                    "quantity":           qty,
                    "product":            pos.get("product", "D"),
                    "validity":           "DAY",
                    "price":              0,
                    "tag":                "CLOSE_ON_START",
                    "instrument_token":   pos.get("instrument_token", ""),
                    "order_type":         "MARKET",
                    "transaction_type":   side,
                    "disclosed_quantity": 0,
                    "trigger_price":      0,
                    "is_amo":             False,
                }

                r = requests.post(order_url, json=payload, headers=headers, timeout=10)
                r.raise_for_status()
                placed += 1
                log.info(f"  Closed {sym} qty={qty} ({side})")

            except Exception as e:
                log.error(f"  Failed to close {sym}: {e}")

        log.success(f"Startup close complete — {placed}/{len(open_ones)} positions exited")

    except Exception as e:
        log.error(f"Could not scan/close broker positions: {e}")


# ---------------------------------------------------------------------------
# Individual health checks — each returns True (pass) or False (warn)
# ---------------------------------------------------------------------------

def _check_market_data(state: Dict[str, Any]) -> bool:
    try:
        with state["locks"]["market_data"]:
            stocks     = state["market_data"]["stocks"]
            live_count = sum(1 for s in stocks.values() if s.get("ltp", 0) > 0)
        return live_count >= 10
    except Exception:
        return False


def _check_nifty_index(state: Dict[str, Any]) -> bool:
    try:
        with state["locks"]["market_data"]:
            ltp = state["market_data"]["nifty_index"].get("ltp", 0.0)
        return ltp > 0
    except Exception:
        return False


def _check_instruments(state: Dict[str, Any]) -> bool:
    try:
        with state["locks"]["market_data"]:
            options = state["market_data"]["options"]
        return len(options) > 0
    except Exception:
        return False


def _check_ws_heartbeat(state: Dict[str, Any]) -> bool:
    try:
        last = state["system"]["heartbeats"].get("websocket_io", 0.0)
        return (time.time() - last) < 60
    except Exception:
        return False


def _check_strategy_config(state: Dict[str, Any]) -> bool:
    required = ["positions", "order_details", "trading_mode"]
    try:
        cfg = state["config"]["strategy"]
        return all(k in cfg for k in required)
    except Exception:
        return False
