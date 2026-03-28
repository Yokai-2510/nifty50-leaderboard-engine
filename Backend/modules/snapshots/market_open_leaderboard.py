"""
market_open_leaderboard — saves stock leaderboard at market open (09:15:10).

Flow:
  1. Resolve snapshot directory from state["config"]["paths"]["snapshots"].
  2. Collect all stocks from state["market_data"]["stocks"] under market_data lock.
  3. Sort by change_pct descending.
  4. Write to market_open_09_15.csv (overwrite each time).

Functions:
  save_market_open_snapshot   — builds and writes the CSV; called by snapshot_service.

Notes:
  - Triggered when current time is in [09:15:10, 09:15:10 + window_seconds].
  - 10s after open to let initial prices settle before capturing.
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


def save_market_open_snapshot(state: Dict[str, Any]) -> None:
    """Save market open leaderboard snapshot."""
    try:
        snapshots_dir = Path(state["config"]["paths"]["snapshots"])
        snapshots_dir.mkdir(parents=True, exist_ok=True)
        
        filename = "market_open_09_15.csv"
        filepath = snapshots_dir / filename
        
        current_time = time.time()
        ist_timestamp = datetime.fromtimestamp(current_time, tz=_IST).isoformat(timespec="milliseconds")
        
        # Get all stocks with complete data
        with state["locks"]["market_data"]:
            stocks = state["market_data"]["stocks"]
            
            # Build complete stock list
            stock_data = []
            for symbol, data in stocks.items():
                open_price  = float(data.get("open", 0) or 0)
                live_ltp    = float(data.get("ltp", 0) or 0)
                prev_close  = float(data.get("prev_close", 0) or 0)
                snap_price  = open_price if open_price > 0 else live_ltp
                change_pct  = round(((snap_price - prev_close) / prev_close) * 100, 2) if prev_close > 0 and snap_price > 0 else 0

                stock_data.append({
                    "timestamp_epoch": current_time,
                    "timestamp_ist": ist_timestamp,
                    "symbol": symbol,
                    "ltp": snap_price,
                    "prev_close": prev_close,
                    "open": open_price,
                    "high": data.get("high", 0),
                    "low": data.get("low", 0),
                    "change_pct": change_pct,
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
        
        _log.info(f"market_open saved: {filepath.name}")

    except Exception as e:
        _log.opt(exception=True).error(f"ERROR saving market open snapshot: {e}")
