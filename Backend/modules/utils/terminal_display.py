"""
terminal_display — minimal live dashboard for the terminal.

Sections toggled by display.sections config. Shows uptime, leaderboard, signals,
positions, PnL, and optionally capital/heartbeats. Respects ignore_market_hours.
"""

import threading
import time
from datetime import datetime
from typing import Dict, Any


_W = 64


def start_display_service(state: Dict[str, Any]) -> None:
    threading.Thread(target=_loop, name="Display", args=(state,), daemon=True).start()


def _loop(state: Dict[str, Any]) -> None:
    start_time = state["system"].get("session_started_at") or time.time()

    while state.get("system", {}).get("is_running", False):
        try:
            cfg      = state.get("config", {}).get("display", {})
            interval = cfg.get("interval_seconds", 3)
            secs     = cfg.get("sections", {})

            lines = _header()

            if secs.get("system", True):
                lines += _section_system(state, start_time)

            if secs.get("capital", False):
                lines += _section("CAPITAL", _capital(state))

            if secs.get("leaderboard", True):
                lines += _section("LEADERBOARD", _leaderboard(state))

            if secs.get("signals", True):
                lines += _section("SIGNALS", _signals(state))

            if secs.get("positions", True):
                lines += _section("POSITIONS", _positions(state))

            if secs.get("pnl", True):
                lines += _section("PnL", _pnl(state))

            if secs.get("heartbeats", False):
                lines += _section("SERVICES", _heartbeats(state))

            lines += _footer(interval)

            if cfg.get("clear_screen", True):
                print("\033[2J\033[H", end="", flush=True)

            print("\n".join(lines), flush=True)

        except Exception as e:
            print(f"[Display] {e}", flush=True)

        time.sleep(state.get("config", {}).get("display", {}).get("interval_seconds", 3))


# ---------------------------------------------------------------------------
# Layout helpers
# ---------------------------------------------------------------------------

def _header() -> list:
    return ["=" * _W, "  VIJAY TRADING SYSTEM".center(_W), "=" * _W]


def _footer(interval: float) -> list:
    ts = datetime.now().strftime("%H:%M:%S")
    return ["", f"  {ts}  |  refresh {interval}s", "=" * _W]


def _section(title: str, body: list) -> list:
    sep = f"  -- {title} " + "-" * max(0, _W - len(title) - 6)
    return ["", sep] + body


def _section_system(state: Dict[str, Any], start_time: float) -> list:
    try:
        uptime    = int(time.time() - start_time)
        market_st = state["system"].get("market_status", "CLOSED")
        mode      = state["config"].get("strategy", {}).get("trading_mode", {}).get("mode", "?").upper()
        ignore_mh = state["config"].get("ignore_market_hours", False)
        mh_tag    = "  [hours bypassed]" if ignore_mh else ""
        with state["locks"]["market_data"]:
            live_ct = sum(1 for s in state["market_data"]["stocks"].values() if s.get("ltp", 0) > 0)
        return [f"  {uptime // 60}m{uptime % 60:02d}s  |  {mode}  |  {market_st}  |  {live_ct} live{mh_tag}"]
    except Exception:
        return ["  system unavailable"]


def _capital(state: Dict[str, Any]) -> list:
    try:
        with state["locks"]["capital"]:
            eq    = state["capital"]["equity"]
            avail = eq.get("available_margin", 0.0)
            used  = eq.get("used_margin", 0.0)
            age   = int(time.time() - state["capital"].get("last_updated", time.time()))
        return [f"  Avail Rs{avail:>10,.0f}   Used Rs{used:>10,.0f}   ({age}s ago)"]
    except Exception:
        return ["  unavailable"]


def _leaderboard(state: Dict[str, Any]) -> list:
    try:
        with state["locks"]["market_data"]:
            lb     = state["market_data"]["leaderboard"]
            gainer = lb["top_gainers"][0] if lb.get("top_gainers") else None
            loser  = lb["top_losers"][0]  if lb.get("top_losers")  else None

        def fmt(entry, label):
            if not entry:
                return f"  {label:<8} --"
            sym = entry.get("symbol", "?")
            pct = entry.get("change_pct", 0.0)
            ltp = entry.get("ltp", 0.0)
            return f"  {label:<8} {sym:<12}  {pct:>+7.2f}%   LTP {ltp:>8.2f}"

        return [fmt(gainer, "Gainer"), fmt(loser, "Loser")]
    except Exception:
        return ["  unavailable"]


def _signals(state: Dict[str, Any]) -> list:
    try:
        with state["locks"]["signals"]:
            gen = state["signals"]["stats"]["total_generated"]
            rej = state["signals"]["stats"]["total_rejected"]
        return [f"  Generated {gen}   Rejected {rej}"]
    except Exception:
        return ["  unavailable"]


def _positions(state: Dict[str, Any]) -> list:
    try:
        with state["locks"]["positions"]:
            all_pos = state["positions"]["positions"]
            active  = [p for p in all_pos if p["position_details"]["status"] == "ACTIVE"]
            closed  = sum(1 for p in all_pos if p["position_details"]["status"] == "CLOSED")

        lines = [f"  Active {len(active)}   Closed {closed}"]

        if active:
            lines.append(f"  {'Symbol':<10} {'Opt'} {'Strike':>6}  {'Entry':>7}  {'LTP':>7}  {'PnL%':>7}")
            for pos in active:
                inst = pos.get("instrument_details", {})
                stat = pos.get("position_stats",     {})
                ent  = pos.get("entry_details",      {})
                sym  = inst.get("symbol",      "?")[:10]
                opt  = inst.get("option_type", "?")
                strk = inst.get("strike",      0)
                ep   = ent.get("filled_price", 0.0)
                ltp  = stat.get("current_ltp", 0.0)
                pct  = stat.get("pnl_pct",     0.0)
                lines.append(f"  {sym:<10} {opt:<3} {strk:>6}  {ep:>7.1f}  {ltp:>7.1f}  {pct:>+6.1f}%")

        return lines
    except Exception:
        return ["  unavailable"]


def _pnl(state: Dict[str, Any]) -> list:
    try:
        with state["locks"]["positions"]:
            pnl = state["positions"]["pnl"]
            tot = pnl.get("total",      0.0)
            rlz = pnl.get("realized",   0.0)
            unr = pnl.get("unrealized", 0.0)
        return [f"  Total Rs{tot:>10,.0f}   Realized Rs{rlz:>10,.0f}   Unrealized Rs{unr:>10,.0f}"]
    except Exception:
        return ["  unavailable"]


def _heartbeats(state: Dict[str, Any]) -> list:
    _THRESH = {
        "websocket_io": 60, "websocket_processor": 60,
        "signal_generation": 120, "snapshot_service": 300,
        "background": 120, "google_sheets": 120,
        "schedule": 120,
    }
    try:
        now   = time.time()
        beats = state["system"]["heartbeats"]
        rows  = []
        for key, thresh in _THRESH.items():
            last = beats.get(key, 0.0)
            age  = int(now - last) if last > 0 else None
            tag  = "IDLE" if last == 0.0 else (f"OK {age}s" if age < thresh else f"DEAD {age}s")
            label = key.replace("websocket", "WS").replace("_", " ").title()
            rows.append(f"  {label:<24}: {tag}")
        return rows
    except Exception:
        return ["  unavailable"]
