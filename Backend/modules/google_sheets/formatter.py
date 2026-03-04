"""
formatter — transforms SSOT state into sheet value matrices.

9 builder functions, one per Google Sheet tab:
  build_summary_dashboard_rows  — key-value metrics dashboard
  build_active_positions_rows   — ACTIVE positions (trader-facing columns)
  build_closed_positions_rows   — CLOSED positions with outcome
  build_live_leaderboard_rows   — all stocks sorted by change_pct
  build_stock_snapshot_rows     — generic stock snapshot (pre/post/open/eod)
  build_overtake_logs_rows      — overtake events from signal summary

All builders use categorical position schema and unified positions list.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import Any, Dict, List


# ---------------------------------------------------------------------------
# Sheet 1: Summary Dashboard (key-value pairs)
# ---------------------------------------------------------------------------

def build_summary_dashboard_rows(state: dict) -> List[List[Any]]:
    rows: List[List[Any]] = [["Metric", "Value"]]

    cfg    = state.get("config", {})
    system = state.get("system", {})
    cap    = state.get("capital", {}).get("equity", {})
    sig    = state.get("signals", {}).get("stats", {})

    # Session info
    mode = cfg.get("strategy", {}).get("trading_mode", {}).get("mode", "paper")
    rows.append(["Session Date",  system.get("session_date", "")])
    rows.append(["Mode",          str(mode).upper()])
    rows.append(["Running",       system.get("is_running", False)])
    rows.append(["Market Status", system.get("market_status", "CLOSED")])

    started = system.get("session_started_at", 0.0)
    if started > 0:
        uptime_s = int(time.time() - started)
        rows.append(["Uptime", f"{uptime_s // 60}m {uptime_s % 60}s"])
    else:
        rows.append(["Uptime", "—"])

    # Capital
    rows.append(["", ""])
    rows.append(["— Capital —", ""])
    rows.append(["Available Margin", round(cap.get("available_margin", 0.0), 2)])
    rows.append(["Used Margin",      round(cap.get("used_margin", 0.0), 2)])

    # Positions
    with state["locks"]["positions"]:
        all_pos = list(state.get("positions", {}).get("positions", []))
        pnl     = dict(state.get("positions", {}).get("pnl", {}))
        stats   = dict(state.get("positions", {}).get("stats", {}))

    active_positions = [p for p in all_pos if p.get("position_details", {}).get("status") == "ACTIVE"]
    closed_positions = [p for p in all_pos if p.get("position_details", {}).get("status") == "CLOSED"]
    active = len(active_positions)
    closed = len(closed_positions)
    failed = sum(1 for p in all_pos if p.get("position_details", {}).get("status") == "FAILED")

    active_theoretical = round(sum(_to_float(p.get("position_stats", {}).get("pnl", 0.0))
                                   for p in active_positions), 2)
    active_actual = round(sum(_to_float(p.get("position_stats", {}).get("pnl_realistic",
                             p.get("position_stats", {}).get("pnl", 0.0)))
                            for p in active_positions), 2)
    realized_theoretical = round(_to_float(pnl.get("realized", 0.0)), 2)
    realized_actual = round(sum(_to_float(p.get("position_stats", {}).get("final_pnl_realistic",
                             p.get("position_stats", {}).get("final_pnl", 0.0)))
                             for p in closed_positions), 2)

    rows.append(["", ""])
    rows.append(["— Positions —", ""])
    rows.append(["Active",  active])
    rows.append(["Closed",  closed])
    rows.append(["Failed",  failed])

    # PnL
    rows.append(["", ""])
    rows.append(["— PnL —", ""])
    rows.append(["Theoretical Realized",   realized_theoretical])
    rows.append(["Theoretical Unrealized", active_theoretical])
    rows.append(["Theoretical Total",      round(realized_theoretical + active_theoretical, 2)])
    rows.append(["Actual Realized",        realized_actual])
    rows.append(["Actual Unrealized",      active_actual])
    rows.append(["Actual Total",           round(realized_actual + active_actual, 2)])

    # Stats
    rows.append(["", ""])
    rows.append(["— Stats —", ""])
    rows.append(["Win Rate",   f"{stats.get('win_rate', 0.0):.1f}%"])
    rows.append(["Avg Win %",  f"{stats.get('avg_win_pct', 0.0):.2f}%"])
    rows.append(["Avg Loss %", f"{stats.get('avg_loss_pct', 0.0):.2f}%"])

    # Signals
    rows.append(["", ""])
    rows.append(["— Signals —", ""])
    rows.append(["Generated", sig.get("total_generated", 0)])
    rows.append(["Rejected",  sig.get("total_rejected", 0)])

    return rows


# ---------------------------------------------------------------------------
# Sheet 2: Active Positions (trader-facing, max ~13 columns)
# ---------------------------------------------------------------------------

_ACTIVE_HEADERS = [
    "Mode", "Symbol", "Type", "Strike", "Direction", "Qty",
    "Entry", "LTP", "TheoPnL₹", "ActualPnL₹", "PnL%",
    "SL", "Target", "TSL", "HoldTime", "HoldSeconds", "EntryTime", "EntryConfirmed",
]


def build_active_positions_rows(state: dict) -> List[List[Any]]:
    with state["locks"]["positions"]:
        all_pos = list(state.get("positions", {}).get("positions", []))

    active = [p for p in all_pos if p.get("position_details", {}).get("status") == "ACTIVE"]

    rows: List[List[Any]] = [_ACTIVE_HEADERS]
    for p in active:
        inst = p.get("instrument_details", {})
        ent  = p.get("entry_details",      {})
        stat = p.get("position_stats",     {})
        pd   = p.get("position_details",   {})

        hold_s = stat.get("holding_time_seconds", 0.0)
        hold_str = f"{int(hold_s)}s" if hold_s < 60 else f"{int(hold_s // 60)}m{int(hold_s % 60)}s"

        tsl_str = f"{stat.get('trailing_sl_level', 0.0):.2f}" if stat.get("trailing_sl_active") else "—"

        rows.append([
            str(pd.get("mode", "paper")).upper(),
            inst.get("symbol", ""),
            inst.get("option_type", ""),
            inst.get("strike", 0),
            pd.get("direction", ""),
            inst.get("quantity", 0),
            round(ent.get("filled_price", 0.0), 2),
            round(stat.get("current_ltp", 0.0), 2),
            round(stat.get("pnl", 0.0), 2),
            round(stat.get("pnl_realistic", stat.get("pnl", 0.0)), 2),
            round(stat.get("pnl_pct", 0.0), 2),
            round(stat.get("stop_loss_price", 0.0), 2),
            round(stat.get("target_price", 0.0), 2),
            tsl_str,
            hold_str,
            round(_to_float(hold_s), 2),
            ent.get("fill_time_ist", ""),
            "YES" if ent.get("broker_confirmed", False) else ("SIMULATED" if str(pd.get("mode", "paper")).lower() == "paper" else "NO"),
        ])

    return rows


# ---------------------------------------------------------------------------
# Sheet 3: Closed Positions
# ---------------------------------------------------------------------------

_CLOSED_HEADERS = [
    "Mode", "Symbol", "Type", "Strike", "Direction", "Qty",
    "Entry", "Exit", "Trigger", "TriggerPrice", "HoldTime", "HoldSeconds",
    "EntryTime", "ExitTime",
    "TheoPnL₹", "ActualPnL₹", "PnL%", "Charges₹",
    "Outcome", "EntryConfirmed", "ExitConfirmed",
]


def build_closed_positions_rows(state: dict) -> List[List[Any]]:
    with state["locks"]["positions"]:
        all_pos = list(state.get("positions", {}).get("positions", []))

    closed = [p for p in all_pos if p.get("position_details", {}).get("status") == "CLOSED"]

    rows: List[List[Any]] = [_CLOSED_HEADERS]
    for p in closed:
        inst = p.get("instrument_details", {})
        ent  = p.get("entry_details",      {})
        ext  = p.get("exit_details",       {})
        stat = p.get("position_stats",     {})
        pd   = p.get("position_details",   {})

        hold_s = stat.get("holding_time_seconds", 0.0)
        hold_str = f"{int(hold_s)}s" if hold_s < 60 else f"{int(hold_s // 60)}m{int(hold_s % 60)}s"

        rows.append([
            str(pd.get("mode", "paper")).upper(),
            inst.get("symbol", ""),
            inst.get("option_type", ""),
            inst.get("strike", 0),
            pd.get("direction", ""),
            inst.get("quantity", 0),
            round(ent.get("filled_price", 0.0), 2),
            round(ext.get("filled_price", 0.0), 2),
            ext.get("trigger", ""),
            round(ext.get("trigger_price", 0.0), 2),
            hold_str,
            round(_to_float(hold_s), 2),
            ent.get("fill_time_ist", ""),
            ext.get("fill_time_ist", ""),
            round(stat.get("final_pnl", 0.0), 2),
            round(stat.get("final_pnl_realistic", 0.0), 2),
            round(stat.get("final_pnl_pct", 0.0), 2),
            round(stat.get("charges_simulated", 0.0), 2),
            pd.get("outcome", ""),
            "YES" if ent.get("broker_confirmed", False) else ("SIMULATED" if str(pd.get("mode", "paper")).lower() == "paper" else "NO"),
            "SIMULATED" if str(pd.get("mode", "paper")).lower() == "paper"
            else ("YES" if ext.get("broker_confirmed", False) else "NO"),
        ])

    return rows


# ---------------------------------------------------------------------------
# Sheet 4: Live Leaderboard (sorted by change_pct)
# ---------------------------------------------------------------------------

_STOCK_HEADERS = [
    "timestamp_ist", "symbol", "ltp", "prev_close",
    "open", "high", "low", "change_pct", "volume",
]


def build_live_leaderboard_rows(state: dict) -> List[List[Any]]:
    rows = build_stock_snapshot_rows(state, mode="live")
    if len(rows) <= 1:
        return rows
    # Filter out zero-LTP entries
    headers = rows[0]
    ltp_idx = headers.index("ltp")
    return [headers] + [r for r in rows[1:] if _to_float(r[ltp_idx]) > 0]


# ---------------------------------------------------------------------------
# Sheets 5-8: Stock snapshots (pre/post settlement, market open, EOD)
# ---------------------------------------------------------------------------

def build_stock_snapshot_rows(state: dict, mode: str = "live") -> List[List[Any]]:
    now_ist = datetime.now().strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    with state["locks"]["market_data"]:
        stocks = state.get("market_data", {}).get("stocks", {})
        items = []
        for symbol, data in stocks.items():
            open_price = _to_float(data.get("open", 0.0))
            live_ltp   = _to_float(data.get("ltp", 0.0))
            prev_close = _to_float(data.get("prev_close", 0.0))

            snap_price = (open_price if open_price > 0 else live_ltp) if mode == "market_open" else live_ltp

            change_pct = 0.0
            if prev_close > 0 and snap_price > 0:
                change_pct = round(((snap_price - prev_close) / prev_close) * 100, 2)

            items.append({
                "timestamp_ist": now_ist,
                "symbol":        symbol,
                "ltp":           snap_price,
                "prev_close":    prev_close,
                "open":          open_price,
                "high":          _to_float(data.get("high", 0.0)),
                "low":           _to_float(data.get("low", 0.0)),
                "change_pct":    change_pct,
                "volume":        _to_int(data.get("volume", 0)),
            })

    items.sort(key=lambda x: x["change_pct"], reverse=True)

    rows: List[List[Any]] = [_STOCK_HEADERS]
    for item in items:
        rows.append([item[h] for h in _STOCK_HEADERS])
    return rows


# ---------------------------------------------------------------------------
# Sheet 9: Overtake Logs
# ---------------------------------------------------------------------------

_OVERTAKE_HEADERS = [
    "signal_id", "timestamp_ist", "symbol", "category", "option_type",
    "strike", "entry_price", "old_rank", "previous_rank_1", "status",
]


def build_overtake_logs_rows(state: dict) -> List[List[Any]]:
    with state["locks"]["signals"]:
        summary = list(state.get("signals", {}).get("summary_rows", []))

    rows: List[List[Any]] = [_OVERTAKE_HEADERS]
    for item in summary:
        rows.append([item.get(k, "") for k in _OVERTAKE_HEADERS])
    return rows


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _to_float(value: Any) -> float:
    try:
        return float(value or 0.0)
    except Exception:
        return 0.0


def _to_int(value: Any) -> int:
    try:
        return int(float(value or 0))
    except Exception:
        return 0
