"""
snapshot_service — thread owner for time-based and event-based snapshot writes.

Flow:
  1. monitor_snapshots loop runs continuously (daemon thread).
  2. Each cycle: check time-based triggers (pre-market 09:08, settlement 09:10, open 09:15, EOD 15:30).
  3. Each cycle: drain positions_closed_pending queue and persist each closed position to disk.
  4. During market hours: refresh live_leaderboard.csv at configured interval.
  5. Sleep dynamically: 0.5s near market open/EOD, 1.0s during trading, 5.0s off-hours.

Functions:
  start_snapshot_service          — starts the Snapshot daemon thread.
  stop_snapshot_service           — no-op; thread exits when is_running=False.
  monitor_snapshots               — main loop: time checks + queue drain + live leaderboard.
  _check_time_based_snapshots     — fires the four time-based snapshot functions in their windows.
  _process_snapshot_queues        — drains positions_closed_pending; calls save_position_closed_snapshot.
  _update_live_leaderboard        — overwrites live_leaderboard.csv with current sorted rankings.
  _is_market_hours                — True if current time is within [market_open, market_close].
  _calculate_dynamic_sleep        — returns sleep seconds based on time of day.

Notes:
  - Time windows prevent missed snapshots when the sleep cycle skips the exact trigger second.
  - snapshots_taken dict resets daily at midnight via last_reset_date comparison.
  - signals_pending queue removed; signal CSV is written directly by signal_generator.
  - live_leaderboard config reads from state["config"]["snapshots"]["live_leaderboard"].
"""

import threading
import time
import csv
from pathlib import Path
from datetime import datetime, time as dt_time
from typing import Dict, Any
from zoneinfo import ZoneInfo

_IST = ZoneInfo("Asia/Kolkata")


def start_snapshot_service(state: Dict[str, Any]) -> bool:
    """Start snapshot service thread."""
    thread = threading.Thread(
        target=monitor_snapshots,
        name="Snapshot",
        args=(state,),
        daemon=True
    )
    thread.start()
    time.sleep(0.1)
    return True


def stop_snapshot_service(state: Dict[str, Any]) -> None:
    """Stop snapshot service."""
    pass


def monitor_snapshots(state: Dict[str, Any]) -> None:
    """Watches time and event queues — triggers snapshot writes at the right moments."""
    try:
        from snapshots.pre_market_leaderboard import save_pre_market_snapshot
        from snapshots.pre_market_settlement import save_pre_market_settlement_snapshot
        from snapshots.market_open_leaderboard import save_market_open_snapshot
        from snapshots.eod_leaderboard import save_eod_snapshot
    except ModuleNotFoundError:
        # Fallback for deployments where import path is rooted at Backend package.
        from modules.snapshots.pre_market_leaderboard import save_pre_market_snapshot
        from modules.snapshots.pre_market_settlement import save_pre_market_settlement_snapshot
        from modules.snapshots.market_open_leaderboard import save_market_open_snapshot
        from modules.snapshots.eod_leaderboard import save_eod_snapshot

    # snapshot_config loaded from system_configs.json["snapshots"]
    snapshot_config = state.get("config", {}).get("snapshots", {})

    snapshots_taken = {
        "pre_market_09_08":              False,
        "pre_market_settlement_09_10":   False,
        "market_open_09_15":             False,
        "eod_15_30":                     False
    }

    last_reset_date              = datetime.now(_IST).date()
    last_live_leaderboard_update = 0.0

    live_config   = snapshot_config.get("live_leaderboard", {})
    live_enabled  = live_config.get("enabled", True)
    live_interval = live_config.get("update_interval_seconds", 1)

    while state.get("system", {}).get("is_running", False):
        try:
            state["system"]["heartbeats"]["snapshot_service"] = time.time()

            current_time = datetime.now(_IST)
            current_date = current_time.date()

            # Daily reset at midnight
            if current_date != last_reset_date:
                snapshots_taken = {k: False for k in snapshots_taken}
                last_reset_date = current_date

            # Time-based snapshots (with window support)
            _check_time_based_snapshots(
                state,
                current_time,
                snapshots_taken,
                snapshot_config,
                save_pre_market_snapshot,
                save_pre_market_settlement_snapshot,
                save_market_open_snapshot,
                save_eod_snapshot
            )

            # Event-based snapshot queues (positions only — signals removed)
            _process_snapshot_queues(state)

            # Live leaderboard — uses NSE exchange hours, not the configured trading window
            if live_enabled and _is_nse_open(current_time):
                if time.time() - last_live_leaderboard_update >= live_interval:
                    _update_live_leaderboard(state, snapshot_config)
                    last_live_leaderboard_update = time.time()

            time.sleep(_calculate_dynamic_sleep(current_time))

        except Exception as e:
            print(f"[SNAP] ERROR: {e}")
            import traceback
            traceback.print_exc()
            time.sleep(5)


def _is_nse_open(current_time: datetime) -> bool:
    """True if within actual NSE exchange hours (09:00–15:35), independent of trading window config."""
    t = current_time.time()
    return dt_time(9, 0, 0) <= t <= dt_time(15, 35, 0)


def _is_market_hours(current_time: datetime, state: Dict[str, Any]) -> bool:
    """Check if within configured trading window (market_open / market_close in system_configs)."""
    timing           = state.get("config", {}).get("timing", {})
    market_open_str  = timing.get("market_open",  "09:15:00")
    market_close_str = timing.get("market_close", "15:30:00")

    h_open,  m_open,  s_open  = map(int, market_open_str.split(":"))
    h_close, m_close, s_close = map(int, market_close_str.split(":"))

    current_t    = current_time.time()
    market_open  = dt_time(h_open,  m_open,  s_open)
    market_close = dt_time(h_close, m_close, s_close)

    return market_open <= current_t <= market_close


def _check_time_based_snapshots(
    state: Dict[str, Any],
    current_time: datetime,
    snapshots_taken: Dict[str, bool],
    snapshot_config: Dict[str, Any],
    save_pre_market_snapshot,
    save_pre_market_settlement_snapshot,
    save_market_open_snapshot,
    save_eod_snapshot
) -> None:
    # Fires each snapshot once per day if current time falls within [target, target+window_sec].
    current_t = current_time.time()

    def _in_window(target_str: str, window_sec: int) -> bool:
        # Returns True if current time is within [target, target + window_sec].
        h, m, s    = map(int, target_str.split(":"))
        target     = dt_time(h, m, s)
        total_secs = h * 3600 + m * 60 + s + window_sec
        end_h      = (total_secs // 3600) % 24
        end_m      = (total_secs % 3600) // 60
        end_s      = total_secs % 60
        window_end = dt_time(end_h, end_m, end_s)
        return target <= current_t <= window_end

    # Pre-market 09:08
    if not snapshots_taken["pre_market_09_08"]:
        cfg = snapshot_config.get("pre_market_09_08", {})
        if cfg.get("enabled", False):
            target     = cfg.get("time", "09:05:00")
            window_sec = cfg.get("window_seconds", 300)
            if _in_window(target, window_sec):
                print("[SNAP] pre_market_09_08")
                save_pre_market_snapshot(state, "09_08")
                snapshots_taken["pre_market_09_08"] = True

    # Pre-market settlement 09:10
    # Also fires immediately if service restarted after window but market is still open
    if not snapshots_taken["pre_market_settlement_09_10"]:
        cfg = snapshot_config.get("pre_market_settlement_09_10", {})
        if cfg.get("enabled", True):
            target     = cfg.get("time", "09:10:00")
            window_sec = cfg.get("window_seconds", 300)
            h, m, s    = map(int, target.split(":"))
            past_target = current_t >= dt_time(h, m, s)
            if _in_window(target, window_sec) or (past_target and _is_nse_open(current_time)):
                print("[SNAP] pre_market_settlement_09_10")
                save_pre_market_settlement_snapshot(state)
                snapshots_taken["pre_market_settlement_09_10"] = True

    # Market open 09:15
    if not snapshots_taken["market_open_09_15"]:
        cfg = snapshot_config.get("market_open_09_15", {})
        if cfg.get("enabled", True):
            target     = cfg.get("time", "09:15:10")
            window_sec = cfg.get("window_seconds", 120)
            if _in_window(target, window_sec):
                print("[SNAP] market_open_09_15")
                save_market_open_snapshot(state)
                snapshots_taken["market_open_09_15"] = True

    # EOD 15:30
    if not snapshots_taken["eod_15_30"]:
        cfg = snapshot_config.get("eod_15_30", {})
        if cfg.get("enabled", True):
            target     = cfg.get("time", "15:30:15")
            window_sec = cfg.get("window_seconds", 600)
            if _in_window(target, window_sec):
                print("[SNAP] eod_15_30")
                save_eod_snapshot(state)
                snapshots_taken["eod_15_30"] = True


def _process_snapshot_queues(state: Dict[str, Any]) -> None:
    # Drains positions_closed_pending; persists each closed position to disk.
    try:
        from snapshots.position_closed import save_position_closed_snapshot
    except ModuleNotFoundError:
        from modules.snapshots.position_closed import save_position_closed_snapshot

    locks       = state.get("locks", {})
    system_lock = locks.get("system")

    if not system_lock:
        return

    with system_lock:
        snapshot_queues   = state.get("snapshot_queues", {})
        positions_pending = snapshot_queues.get("positions_closed_pending", [])

        if not positions_pending:
            return

        to_process = positions_pending[:]
        positions_pending.clear()

    for position_data in to_process:
        try:
            save_position_closed_snapshot(state, position_data)
        except Exception as e:
            print(f"[SNAP] ERROR saving position {position_data.get('id', 'UNKNOWN')}: {e}")


def _update_live_leaderboard(
    state: Dict[str, Any],
    snapshot_config: Dict[str, Any]
) -> None:
    # Writes all stocks sorted by change_pct to live_leaderboard.csv (overwrite each time).
    try:
        paths         = state.get("config", {}).get("paths", {})
        snapshots_dir = Path(paths.get("snapshots", "data/snapshots"))
        snapshots_dir.mkdir(parents=True, exist_ok=True)

        live_config   = snapshot_config.get("live_leaderboard", {})
        live_filename = live_config.get("filename", "live_leaderboard.csv")
        filepath      = snapshots_dir / live_filename

        current_time  = time.time()
        ist_timestamp = datetime.fromtimestamp(current_time, tz=_IST).strftime(
            "%Y-%m-%d %H:%M:%S.%f"
        )[:-3]

        locks            = state.get("locks", {})
        market_data_lock = locks.get("market_data")

        if not market_data_lock:
            return

        with market_data_lock:
            stocks = state.get("market_data", {}).get("stocks", {})
            stock_data = [
                {
                    "timestamp_epoch": current_time,
                    "timestamp_ist":   ist_timestamp,
                    "symbol":          symbol,
                    "ltp":             data.get("ltp", 0),
                    "prev_close":      data.get("prev_close", 0),
                    "open":            data.get("open", 0),
                    "high":            data.get("high", 0),
                    "low":             data.get("low", 0),
                    "change_pct":      data.get("change_pct", 0),
                    "volume":          data.get("volume", 0)
                }
                for symbol, data in stocks.items()
                if data.get("ltp", 0) > 0
            ]

        stock_data.sort(key=lambda x: x["change_pct"], reverse=True)

        with open(filepath, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=[
                "timestamp_epoch", "timestamp_ist", "symbol", "ltp",
                "prev_close", "open", "high", "low", "change_pct", "volume"
            ])
            writer.writeheader()
            writer.writerows(stock_data)

    except Exception as e:
        print(f"[SNAP] ERROR updating live leaderboard: {e}")


def _calculate_dynamic_sleep(current_time: datetime) -> float:
    # Shorter near snapshot windows; longer during quiet hours.
    t = current_time.time()

    if dt_time(9, 0, 0) <= t <= dt_time(9, 20, 0):
        return 0.5   # Pre-market + open: 500ms

    if dt_time(15, 25, 0) <= t <= dt_time(15, 35, 0):
        return 0.5   # EOD window: 500ms

    if dt_time(9, 20, 0) <= t <= dt_time(15, 25, 0):
        return 1.0   # Normal trading hours: 1s

    return 5.0       # Off hours: 5s
