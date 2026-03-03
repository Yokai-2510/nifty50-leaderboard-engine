"""
google_sheets_service — periodic SSOT → Google Sheets sync thread.

9 tabs:
  Live (updated every cycle): Dashboard, Active Positions, Closed Positions,
                               Live Leaderboard, Overtake Logs
  One-time (snapshot-triggered): Pre Settlement, Post Settlement, Market Open, EOD

Crash recovery: on startup checks each one-time tab for existing data; skips if written.
Time-windowed clearing: clear_sheet_on_startup only runs within configured time window.
"""

from __future__ import annotations

import time
import threading
from datetime import datetime, time as dt_time
from typing import Dict, Any

from google_sheets.formatter import (
    build_summary_dashboard_rows,
    build_active_positions_rows,
    build_closed_positions_rows,
    build_live_leaderboard_rows,
    build_stock_snapshot_rows,
    build_overtake_logs_rows,
)
from google_sheets.gsheets_setup import (
    setup_workspace,
    clear_all_sheet_values,
    check_existing_tab_data,
    is_within_clear_window,
)
from google_sheets.gsheets_utils import parse_hms
from google_sheets.writer import batch_write_values


def start_google_sheets_service(state: Dict[str, Any]) -> bool:
    cfg = state.get("config", {}).get("google_sheets", {})
    if not cfg.get("enabled", False):
        print("[GS] Disabled")
        return False

    threading.Thread(
        target=_sync_loop,
        name="GoogleSheets",
        args=(state,),
        daemon=True,
    ).start()
    return True


def _sync_loop(state: Dict[str, Any]) -> None:
    cfg             = state.get("config", {}).get("google_sheets", {})
    interval        = float(cfg.get("update_interval_seconds", 2.0))
    reconnect_retry = float(cfg.get("reconnect_retry_seconds", 5.0))

    sheets         = None
    spreadsheet_id = ""
    tabs: Dict[str, str] = {}
    row_counts: Dict[str, int] = {}

    one_time_written = {
        "pre_settlement":  False,
        "post_settlement": False,
        "market_open":     False,
        "eod":             False,
    }

    cleared_on_startup = False

    while state.get("system", {}).get("is_running", False):
        try:
            # --- Connect ---
            if sheets is None:
                try:
                    sheets, spreadsheet_id, tabs, _ = setup_workspace(state)
                    print(f"[GS] Connected: {spreadsheet_id}")

                    # Crash recovery: check one-time tabs for existing data
                    for key in one_time_written:
                        tab_title = tabs.get(key, "")
                        if tab_title and check_existing_tab_data(sheets, spreadsheet_id, tab_title) > 1:
                            one_time_written[key] = True

                    # Seed row_counts from live tabs so padding clears stale rows on reconnect
                    for key in ("summary_dashboard", "active_positions", "closed_positions",
                                "live_leaderboard", "overtake_logs"):
                        tab_title = tabs.get(key, "")
                        if tab_title:
                            existing = check_existing_tab_data(sheets, spreadsheet_id, tab_title)
                            if existing > 0:
                                row_counts[tab_title] = existing

                except Exception as e:
                    print(f"[GS] Setup failed (retry {reconnect_retry}s): {e}")
                    time.sleep(reconnect_retry)
                    continue

            # --- Clear on startup (with time window) ---
            if cfg.get("clear_sheet_on_startup", False) and not cleared_on_startup:
                if is_within_clear_window(cfg):
                    clear_all_sheet_values(sheets, spreadsheet_id)
                    row_counts = {}
                    one_time_written = {k: False for k in one_time_written}
                    print("[GS] Cleared sheets on startup")
                else:
                    print("[GS] Outside clear time window — skipping clear")
                cleared_on_startup = True

            # --- Heartbeat ---
            state["system"]["heartbeats"]["google_sheets"] = time.time()

            now = datetime.now().time()
            payload: Dict[str, list] = {}

            # --- One-time snapshot tabs ---
            _maybe_one_time(payload, one_time_written, "pre_settlement",  tabs, now, state, "pre_market_09_08",            "live")
            _maybe_one_time(payload, one_time_written, "post_settlement", tabs, now, state, "pre_market_settlement_09_10", "live")
            _maybe_one_time(payload, one_time_written, "market_open",     tabs, now, state, "market_open_09_15",           "market_open")
            _maybe_one_time(payload, one_time_written, "eod",             tabs, now, state, "eod_15_30",                   "live")

            # --- Live tabs (every cycle) ---
            payload[tabs["summary_dashboard"]] = build_summary_dashboard_rows(state)
            payload[tabs["active_positions"]]  = build_active_positions_rows(state)
            payload[tabs["closed_positions"]]  = build_closed_positions_rows(state)
            payload[tabs["live_leaderboard"]]  = build_live_leaderboard_rows(state)
            payload[tabs["overtake_logs"]]     = build_overtake_logs_rows(state)

            row_counts = batch_write_values(sheets, spreadsheet_id, payload, row_counts)

        except Exception as e:
            print(f"[GS] Sync error: {e}")
            sheets = None
            time.sleep(reconnect_retry)
            continue

        time.sleep(interval)


def _maybe_one_time(
    payload:          Dict[str, list],
    one_time_written: Dict[str, bool],
    key:              str,
    tabs:             Dict[str, str],
    now:              dt_time,
    state:            Dict[str, Any],
    snapshot_key:     str,
    mode:             str,
) -> None:
    if one_time_written.get(key, False):
        return

    snap_cfg   = state.get("config", {}).get("snapshots", {}).get(snapshot_key, {})
    target_str = snap_cfg.get("time")

    if not target_str:
        payload[tabs[key]] = build_stock_snapshot_rows(state, mode=mode)
        one_time_written[key] = True
        return

    target = parse_hms(target_str, dt_time(0, 0, 0))
    if now >= target:
        payload[tabs[key]] = build_stock_snapshot_rows(state, mode=mode)
        one_time_written[key] = True
