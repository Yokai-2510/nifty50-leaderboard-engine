"""
pre_market_leaderboard — saves complete stock leaderboard at pre-market time (09:08).

Flow:
  1. Resolve snapshot directory from state["config"]["paths"]["snapshots"].
  2. Collect all stocks from state["market_data"]["stocks"] under market_data lock.
  3. Sort by change_pct descending.
  4. Write to pre_market_{time_marker}.csv (overwrite each time).

Functions:
  save_pre_market_snapshot    — builds and writes the CSV; called by snapshot_service.

Notes:
  - Triggered by monitor_snapshots when current time is in [09:08:00, 09:08:00 + window_seconds].
  - time_marker (e.g. "09_08") is passed by caller to allow multiple pre-market shots if needed.
"""

import csv
import time
from pathlib import Path
from typing import Dict, Any
from datetime import datetime
from zoneinfo import ZoneInfo
from loguru import logger

_IST = ZoneInfo("Asia/Kolkata")
_log = logger.bind(module="SNAP")


def save_pre_market_snapshot(state: Dict[str, Any], time_marker: str) -> None:
    try:
        snapshots_dir = Path(state["config"]["paths"]["snapshots"])
        snapshots_dir.mkdir(parents=True, exist_ok=True)
        
        filename = f"pre_market_{time_marker}.csv"
        filepath = snapshots_dir / filename
        
        current_time = time.time()
        ist_timestamp = datetime.fromtimestamp(current_time, tz=_IST).isoformat(timespec="milliseconds")
        
        # Get all stocks with complete data
        with state["locks"]["market_data"]:
            stocks = state["market_data"]["stocks"]
            
            # Build complete stock list
            stock_data = []
            for symbol, data in stocks.items():
                stock_data.append({
                    "timestamp_epoch": current_time,
                    "timestamp_ist": ist_timestamp,
                    "symbol": symbol,
                    "ltp": data.get("ltp", 0),
                    "prev_close": data.get("prev_close", 0),
                    "open": data.get("open", 0),
                    "high": data.get("high", 0),
                    "low": data.get("low", 0),
                    "change_pct": data.get("change_pct", 0),
                    "volume": data.get("volume", 0)
                })
            
            # Sort by change_pct descending
            stock_data.sort(key=lambda x: x["change_pct"], reverse=True)
        
        # Write CSV
        with open(filepath, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=[
                "timestamp_epoch", "timestamp_ist", "symbol", "ltp", "prev_close", 
                "open", "high", "low", "change_pct", "volume"
            ])
            writer.writeheader()
            writer.writerows(stock_data)
        
        _log.info(f"pre_market saved: {filepath.name}")

    except Exception as e:
        _log.opt(exception=True).error(f"ERROR saving pre-market snapshot: {e}")