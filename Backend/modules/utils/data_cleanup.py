"""
data_cleanup — delete old data/{date}/ folders beyond retention_days.

Config keys (system_configs.json → data.data_cleanup):
  enabled:        bool
  retention_days: int (default 30)

Skips: data/cache/ (never deleted), today's folder, non-date folders.
"""

import shutil
from datetime import datetime, timedelta
from pathlib import Path
from typing import Dict, Any
from loguru import logger

_log = logger.bind(module="CLEANUP")


def cleanup_old_data(state: Dict[str, Any]) -> int:
    """Delete data folders older than retention_days. Returns count deleted."""
    cfg = state["config"].get("data_cleanup", {})
    if not cfg.get("enabled", False):
        return 0

    retention = cfg.get("retention_days", 30)
    root      = Path(state["config"]["paths"].get("root", "."))
    data_dir  = root / "data"

    if not data_dir.exists():
        return 0

    cutoff = datetime.now() - timedelta(days=retention)
    today  = datetime.now().strftime("%Y-%m-%d")
    deleted = 0

    for folder in data_dir.iterdir():
        if not folder.is_dir():
            continue

        name = folder.name

        # Skip cache and non-date folders
        if name == "cache":
            continue
        if name == today:
            continue

        try:
            folder_date = datetime.strptime(name, "%Y-%m-%d")
        except ValueError:
            continue  # not a date folder

        if folder_date < cutoff:
            shutil.rmtree(folder, ignore_errors=True)
            deleted += 1

    if deleted > 0:
        _log.info(f"Deleted {deleted} data folders older than {retention} days")

    return deleted
