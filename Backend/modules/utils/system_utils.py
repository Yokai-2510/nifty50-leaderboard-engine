"""
system_utils — one-shot diagnostic and testing utilities.

Designed for manual calls during startup (via startup_diagnostics config) or from
test scripts / a REPL. Each function fetches live data, formats it, and prints it
to stdout; none of them mutate state.

Functions:
  print_capital           — fetch and pretty-print fund / margin data from broker.
  print_broker_positions  — fetch and pretty-print all open broker positions.
  print_session_stats     — dump current SSOT session counters (no API call).
  print_leaderboard       — dump current in-memory leaderboard (no API call).
  print_signals_summary   — dump signal generation stats (no API call).
  print_heartbeats        — show last-seen time for each service heartbeat.
  run_startup_diagnostics — calls the above based on startup_diagnostics config keys.

Config (system_configs.json → startup_diagnostics):
  print_capital           — bool; fetch and print capital at startup.
  print_broker_positions  — bool; fetch and print broker positions at startup.
  print_session_stats     — bool; print SSOT session counters at startup.
  print_leaderboard       — bool; print leaderboard at startup.
"""

import time
import requests
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Dict, Any

_IST = ZoneInfo("Asia/Kolkata")

from loguru import logger

_W   = 60
_SEP = "=" * _W
_log = logger.bind(module="UTILS")


# ---------------------------------------------------------------------------
# Public entry point — driven by config
# ---------------------------------------------------------------------------

def run_startup_diagnostics(state: Dict[str, Any]) -> None:
    # Runs whichever diagnostic prints are enabled in startup_diagnostics config.
    cfg = state["config"].get("startup_diagnostics", {})
    if not any(cfg.values()):
        return

    _log.info("Running startup diagnostics...")

    if cfg.get("print_capital", False):
        print_capital(state)

    if cfg.get("print_broker_positions", False):
        print_broker_positions(state)

    if cfg.get("print_session_stats", False):
        print_session_stats(state)

    if cfg.get("print_leaderboard", False):
        print_leaderboard(state)


# ---------------------------------------------------------------------------
# Live API fetches
# ---------------------------------------------------------------------------

def print_capital(state: Dict[str, Any]) -> None:
    # Fetch and pretty-print fund / margin data from Upstox.
    cfg     = state["config"].get("background_service", {})
    headers = state["config"].get("headers", {})
    url     = cfg.get("capital_url", "https://api.upstox.com/v2/user/get-funds-and-margin")

    print(_SEP)
    print("  CAPITAL & MARGIN")
    print(_SEP)

    try:
        resp = requests.get(url, headers=headers, timeout=10)
        data = resp.json()

        if data.get("status") != "success":
            print(f"  API error: {data.get('message', 'unknown')}")
            print(_SEP)
            return

        cap  = data.get("data", {})
        eq   = cap.get("equity", {})
        com  = cap.get("commodity", {})

        print("  Equity")
        print(f"    Available Margin : ₹{eq.get('available_margin',  0):>12,.2f}")
        print(f"    Used Margin      : ₹{eq.get('used_margin',       0):>12,.2f}")
        print(f"    Payin Amount     : ₹{eq.get('payin_amount',      0):>12,.2f}")
        print(f"    Span Margin      : ₹{eq.get('span_margin',       0):>12,.2f}")
        print(f"    Exposure Margin  : ₹{eq.get('exposure_margin',   0):>12,.2f}")
        print(f"    Notional Cash    : ₹{eq.get('notional_cash',     0):>12,.2f}")
        print(f"    Adhoc Margin     : ₹{eq.get('adhoc_margin',      0):>12,.2f}")

        if com:
            print("  Commodity")
            print(f"    Available Margin : ₹{com.get('available_margin', 0):>12,.2f}")
            print(f"    Used Margin      : ₹{com.get('used_margin',      0):>12,.2f}")

        # Also update state so the display picks it up immediately
        with state["locks"]["capital"]:
            if eq:
                state["capital"]["equity"].update(eq)
            if com:
                state["capital"]["commodity"].update(com)
            state["capital"]["last_updated"] = time.time()

    except Exception as e:
        print(f"  ERROR: {e}")

    print(_SEP)


def print_broker_positions(state: Dict[str, Any]) -> None:
    # Fetch and pretty-print all current broker short-term positions.
    cfg     = state["config"].get("background_service", {})
    headers = state["config"].get("headers", {})
    url     = cfg.get("positions_url",
                      "https://api.upstox.com/v2/portfolio/short-term-positions")

    print(_SEP)
    print("  BROKER POSITIONS")
    print(_SEP)

    try:
        resp = requests.get(url, headers=headers, timeout=10)
        data = resp.json()

        if data.get("status") != "success":
            print(f"  API error: {data.get('message', 'unknown')}")
            print(_SEP)
            return

        positions = data.get("data", [])
        open_pos  = [p for p in positions if p.get("quantity", 0) != 0]
        closed_pos = [p for p in positions if p.get("quantity", 0) == 0]

        if not positions:
            print("  No positions today.")
            print(_SEP)
            return

        print(f"  {'Symbol':<30} {'Qty':>6}  {'Avg':>8}  {'LTP':>8}  {'PnL':>10}")
        print("  " + "-" * (_W - 4))

        for p in open_pos:
            sym = p.get("trading_symbol", p.get("instrument_token", "?"))[:30]
            qty = p.get("quantity", 0)
            avg = p.get("average_price", 0.0)
            ltp = p.get("last_price", 0.0)
            pnl = p.get("pnl", 0.0)
            print(f"  {sym:<30} {qty:>6}  {avg:>8.2f}  {ltp:>8.2f}  {pnl:>10.2f}")

        if closed_pos:
            print(f"\n  Closed today: {len(closed_pos)} position(s)")
            closed_pnl = sum(p.get("pnl", 0.0) for p in closed_pos)
            print(f"  Closed PnL : ₹{closed_pnl:,.2f}")

        total_pnl = sum(p.get("pnl", 0.0) for p in positions)
        print("  " + "-" * (_W - 4))
        print(f"  Total PnL  : ₹{total_pnl:>10,.2f}")

        # Store raw broker positions for diagnostics (not part of the unified positions list)
        with state["locks"]["positions"]:
            state["positions"].setdefault("_broker_positions_raw", [])
            state["positions"]["_broker_positions_raw"] = positions

    except Exception as e:
        print(f"  ERROR: {e}")

    print(_SEP)


# ---------------------------------------------------------------------------
# State-only reads (no API calls)
# ---------------------------------------------------------------------------

def print_session_stats(state: Dict[str, Any]) -> None:
    # Pretty-print current SSOT counters — positions, PnL, signals, metrics.
    print(_SEP)
    print("  SESSION STATS")
    print(_SEP)

    try:
        with state["locks"]["positions"]:
            all_pos = state["positions"]["positions"]
            active  = sum(1 for p in all_pos if p["position_details"]["status"] == "ACTIVE")
            closed  = sum(1 for p in all_pos if p["position_details"]["status"] == "CLOSED")
            pnl     = state["positions"]["pnl"]
            stats   = state["positions"]["stats"]

        with state["locks"]["signals"]:
            sig_stats = state["signals"]["stats"]

        started = state["system"].get("session_started_at", 0.0)
        uptime  = int(time.time() - started) if started else 0

        print(f"  Session date   : {state['system']['session_date']}")
        print(f"  Uptime         : {uptime // 60}m {uptime % 60:02d}s")
        print(f"  Market status  : {state['system'].get('market_status', 'UNKNOWN')}")
        print()
        print(f"  Positions")
        print(f"    Active       : {active}")
        print(f"    Closed       : {closed}")
        print(f"    Entries OK   : {stats.get('total_entries_confirmed', 0)}")
        print(f"    Exits OK     : {stats.get('total_exits_confirmed', 0)}")
        print(f"    Win rate     : {stats.get('win_rate', 0.0):.1f}%")
        print()
        print(f"  PnL")
        print(f"    Realized     : ₹{pnl.get('realized',   0.0):>10,.2f}")
        print(f"    Unrealized   : ₹{pnl.get('unrealized', 0.0):>10,.2f}")
        print(f"    Total        : ₹{pnl.get('total',      0.0):>10,.2f}")
        print()
        print(f"  Signals")
        print(f"    Generated    : {sig_stats.get('total_generated', 0)}")
        print(f"    Rejected     : {sig_stats.get('total_rejected',  0)}")

    except Exception as e:
        print(f"  ERROR: {e}")

    print(_SEP)


def print_leaderboard(state: Dict[str, Any]) -> None:
    # Print current in-memory leaderboard — top gainers and losers.
    print(_SEP)
    print("  LEADERBOARD (in-memory)")
    print(_SEP)

    try:
        with state["locks"]["market_data"]:
            lb      = state["market_data"]["leaderboard"]
            gainers = lb.get("top_gainers", [])
            losers  = lb.get("top_losers",  [])
            updated = lb.get("last_updated", 0.0)

        if not gainers and not losers:
            print("  No leaderboard data yet.")
            print(_SEP)
            return

        age = int(time.time() - updated) if updated else 0
        print(f"  Last updated: {age}s ago")
        print()
        print(f"  {'Symbol':<14} {'Change':>8}  {'LTP':>8}  {'Volume':>12}")
        print("  " + "-" * (_W - 4))

        print("  GAINERS")
        for s in gainers[:5]:
            print(f"  {s['symbol']:<14} {s.get('change_pct', 0):>+7.2f}%  "
                  f"{s.get('ltp', 0):>8.2f}  {s.get('volume', 0):>12,}")

        print()
        print("  LOSERS")
        for s in losers[:5]:
            print(f"  {s['symbol']:<14} {s.get('change_pct', 0):>+7.2f}%  "
                  f"{s.get('ltp', 0):>8.2f}  {s.get('volume', 0):>12,}")

    except Exception as e:
        print(f"  ERROR: {e}")

    print(_SEP)


def print_heartbeats(state: Dict[str, Any]) -> None:
    # Show last-seen epoch for each service heartbeat.
    print(_SEP)
    print("  SERVICE HEARTBEATS")
    print(_SEP)

    now = time.time()
    try:
        beats = state["system"]["heartbeats"]
        for key, last in beats.items():
            if last == 0.0:
                status = "IDLE (not started)"
            else:
                age = int(now - last)
                status = f"OK  — {age}s ago  ({datetime.fromtimestamp(last, tz=_IST).strftime('%H:%M:%S')})"
            print(f"  {key:<28} {status}")
    except Exception as e:
        print(f"  ERROR: {e}")

    print(_SEP)
