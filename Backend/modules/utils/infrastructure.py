"""
infrastructure — session directory factory.

Flow:
  1. Resolve today's IST date.
  2. Create data/{date}/{orders,logs,snapshots} directory tree.
  3. Inject absolute path strings into state["session"]["paths"].

Functions:
  setup_daily_session     — creates session directories and updates state paths.

Notes:
  - Only called once at startup, before any threads start.
  - Uses exist_ok=True so re-running on the same day is safe.
  - state["session"] references the legacy path structure; current modules read from state["config"]["paths"].
"""

import os
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo
from loguru import logger

_log = logger.bind(module="SYS")

IST = ZoneInfo("Asia/Kolkata")

def setup_daily_session(state: dict):
    """
    Creates the folder structure for the current trading session.
    Updates 'state' with specific file paths for logs, orders, and reports.
    
    Structure Created:
    data/
      └── YYYY-MM-DD/
          ├── orders/          (JSON dumps of API responses)
          ├── logs/            (System and Strategy logs)
          ├── snapshots/       (CSV Reports)
    """
    try:
        # 1. Determine Date (IST)
        now = datetime.now(IST)
        today_str = now.strftime("%Y-%m-%d")
        
        # 2. Define Base Paths
        base_data_path = Path("data")
        session_dir = base_data_path / today_str
        
        orders_dir = session_dir / "orders"
        logs_dir = session_dir / "logs"
        snaps_dir = session_dir / "snapshots"

        # 3. Create Directories (Safe: exist_ok=True)
        # parents=True allows creating 'data/' if it doesn't exist
        session_dir.mkdir(parents=True, exist_ok=True)
        orders_dir.mkdir(parents=True, exist_ok=True)
        logs_dir.mkdir(parents=True, exist_ok=True)
        snaps_dir.mkdir(parents=True, exist_ok=True)
        
        # 4. Inject Paths into System State
        # We store string paths for compatibility with file I/O functions
        paths = state["session"]["paths"]
        
        paths["root"] = str(session_dir)
        paths["orders"] = str(orders_dir)
        
        # Log Paths
        paths["logs"]["sys"] = str(logs_dir / "system.log")
        paths["logs"]["strat"] = str(logs_dir / "strategy.log")
        
        # Report Paths
        paths["reports"]["pre_open"] = str(snaps_dir / "snapshot_0910.csv")
        paths["reports"]["market_open"] = str(snaps_dir / "snapshot_0915.csv")
        
        # Update Session Meta
        state["session"]["date"] = today_str
        
        return True

    except Exception as e:
        _log.error(f"ERROR creating session dir: {e}")
        return False