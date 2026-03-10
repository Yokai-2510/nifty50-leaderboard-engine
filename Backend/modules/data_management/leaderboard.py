"""
leaderboard — ranks Nifty 50 stocks by % change each cycle.

This module is data-management only: it maintains the live ranking snapshot in
state["market_data"]["leaderboard"] and calls overtake_tracker to detect and
queue rank-1 changes for the strategy pipeline.

Flow:
  1. rank_stocks loop: heartbeat → update_leaderboard each cycle.
  2. update_leaderboard: filter valid stocks → sort → slice top/bottom N → write state.
  3. Calls overtake_tracker.check_and_queue_overtakes to detect and queue rank-1 changes.

Functions:
  rank_stocks             — thread entry point; drives the update loop.
  update_leaderboard      — orchestrator: filter → sort → write leaderboard state.
  _get_valid_stocks       — filters out zero-LTP, circuit-limit, and suspended stocks.
  _sort_and_slice         — sorts by change_pct; returns (gainers, losers, most_active).
  _write_leaderboard_state — writes rankings to leaderboard dict; bounded history.

Notes:
  - Overtake detection is fully delegated to data_management.overtake_tracker.
  - leaderboard["history"] is bounded to max_history_snapshots.
  - All reads/writes to market_data run under market_data lock.
"""

import time
from datetime import datetime
from zoneinfo import ZoneInfo
from utils.utilities import is_market_active

_IST = ZoneInfo("Asia/Kolkata")


def rank_stocks(state: dict) -> None:
    # Thread entry point. Continuously ranks stocks and delegates overtake detection.
    update_interval = state["config"]["strategy"]["leaderboard"].get("update_interval_ms", 50) / 1000.0

    while state["system"]["is_running"]:
        try:
            if not state["system"].get("trading_active", True) or not is_market_active(state):
                time.sleep(max(update_interval, 0.25))
                continue

            state["system"]["heartbeats"]["signal_generation"] = time.time()
            update_leaderboard(state)
            time.sleep(update_interval)
        except Exception as e:
            print(f"[LB] LEADERBOARD ERROR: {e}")
            import traceback
            traceback.print_exc()
            time.sleep(1)


def update_leaderboard(state: dict) -> None:
    # Orchestrator: builds rankings, writes state, delegates overtake queuing.
    cfg = state["config"]["strategy"]["leaderboard"]

    if not cfg.get("enabled", True):
        return

    current_time  = time.time()
    ist_timestamp = datetime.fromtimestamp(current_time).strftime("%Y-%m-%d %H:%M:%S.%f")[:-3]

    with state["locks"]["market_data"]:
        stocks      = state["market_data"]["stocks"]
        leaderboard = state["market_data"]["leaderboard"]

        valid_stocks = _get_valid_stocks(stocks, cfg)

        if len(valid_stocks) < cfg.get("min_stocks_for_ranking", 30):
            return

        prev_gainers = leaderboard.get("top_gainers", [])
        prev_losers  = leaderboard.get("top_losers", [])

        top_n    = cfg.get("top_count", 3)
        bottom_n = cfg.get("bottom_count", 3)

        gainers, losers, most_active = _sort_and_slice(
            valid_stocks, top_n, bottom_n, current_time, ist_timestamp
        )

        _write_leaderboard_state(
            leaderboard, gainers, losers, most_active,
            current_time, cfg.get("max_history_snapshots", 100)
        )

    # Overtake detection runs outside the market_data lock
    from data_management.overtake_tracker import check_and_queue_overtakes
    check_and_queue_overtakes(
        state, prev_gainers, gainers, prev_losers, losers,
        current_time, ist_timestamp
    )


# ---------------------------------------------------------------------------
# Filter step
# ---------------------------------------------------------------------------

def _get_valid_stocks(stocks: dict, cfg: dict) -> list:
    # Filters out stocks with no LTP, circuit-limit movers, and suspended stocks.
    exclude_circuits  = cfg.get("exclude_circuit_limits", True)
    circuit_threshold = cfg.get("circuit_limit_threshold_pct", 20.0)
    exclude_suspended = cfg.get("exclude_suspended_stocks", True)

    valid = []
    for symbol, data in stocks.items():
        ltp = data.get("ltp", 0)
        if ltp <= 0:
            continue

        if exclude_circuits:
            prev_close = data.get("prev_close", 0)
            if prev_close > 0:
                change_pct = abs((ltp - prev_close) / prev_close * 100)
                if change_pct >= circuit_threshold:
                    continue

        if exclude_suspended and data.get("volume", 0) == 0:
            continue

        valid.append({
            "symbol":     symbol,
            "ltp":        ltp,
            "change_pct": data.get("change_pct", 0.0),
            "volume":     data.get("volume", 0),
            "prev_close": data.get("prev_close", 0)
        })

    return valid


# ---------------------------------------------------------------------------
# Sort and slice step
# ---------------------------------------------------------------------------

def _sort_and_slice(
    valid_stocks:    list,
    top_n:           int,
    bottom_n:        int,
    timestamp_epoch: float,
    timestamp_ist:   str
) -> tuple:
    # Pure sort. Returns (top_gainers, top_losers, most_active).
    sorted_by_change = sorted(valid_stocks, key=lambda x: x["change_pct"], reverse=True)
    sorted_by_volume = sorted(valid_stocks, key=lambda x: x["volume"],     reverse=True)

    def _with_rank(stocks, reverse_order=False):
        source = stocks[::-1] if reverse_order else stocks
        result = []
        for idx, s in enumerate(source[:top_n if not reverse_order else bottom_n], start=1):
            result.append({
                "rank":            idx,
                "symbol":          s["symbol"],
                "ltp":             s["ltp"],
                "change_pct":      s["change_pct"],
                "volume":          s["volume"],
                "prev_close":      s["prev_close"],
                "timestamp_epoch": timestamp_epoch,
                "timestamp_ist":   timestamp_ist
            })
        return result

    gainers     = _with_rank(sorted_by_change)
    losers      = _with_rank(sorted_by_change, reverse_order=True)
    most_active = sorted_by_volume[:top_n]

    return gainers, losers, most_active


# ---------------------------------------------------------------------------
# State write step
# ---------------------------------------------------------------------------

def _write_leaderboard_state(
    leaderboard:   dict,
    gainers:       list,
    losers:        list,
    most_active:   list,
    current_time:  float,
    max_snapshots: int
) -> None:
    # Writes updated rankings to the leaderboard dict (already under market_data lock).
    leaderboard["top_gainers"]  = gainers
    leaderboard["top_losers"]   = losers
    leaderboard["most_active"]  = most_active
    leaderboard["last_updated"] = current_time
