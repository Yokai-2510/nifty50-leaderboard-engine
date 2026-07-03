"""
logging_setup — configures loguru sinks at startup.

Flow:
  1. Remove all existing handlers (including any bootstrap handler set in main).
  2. Add a stderr (console) sink at INFO level — one compact line per event.
  3. Add system.log file sink (DEBUG, all non-strategy modules).
  4. Add strategy.log file sink (DEBUG, strategy-tagged modules only).

Functions:
  setup_logging   — called once in main after paths are ready; safe to call once only.

Notes:
  - Must run after setup_runtime_schema so the logs directory already exists.
  - Strategy modules are identified by their `module` extra tag (logger.bind).
  - console shows only INFO+ to keep startup clean; files capture full DEBUG detail.
  - Default module tag "SYS" is set globally via logger.configure so every record
    has {extra[module]} even when called without logger.bind(module=...).
"""

import sys
from pathlib import Path
from typing import Dict, Any
from zoneinfo import ZoneInfo

from loguru import logger

_IST = ZoneInfo("Asia/Kolkata")


# Modules whose logs are routed to strategy.log; everything else → system.log
_STRATEGY_MODULES = {
    "SIGNAL", "STRATEGY", "POSITION", "ENTRY", "EXIT",
    "POSITION_WORKER", "BIAS", "DIRECTION", "LEADERBOARD", "FILTER",
}

_CONSOLE_FMT = (
    "<green>{time:HH:mm:ss}</green> | "
    "<level>{level:<7}</level> | "
    "<cyan>{extra[module]:<12}</cyan> — {message}"
)

_FILE_FMT = (
    "{time:YYYY-MM-DD HH:mm:ss.SSS} | {level:<8} | "
    "{extra[module]:<18} | {name}:{line} — {message}"
)


def setup_logging(state: Dict[str, Any]) -> None:
    # Remove all handlers (including bootstrap) and configure proper sinks.
    logs_dir = Path(state["config"]["paths"]["logs"])
    logs_dir.mkdir(parents=True, exist_ok=True)

    log_cfg   = state["config"].get("logging", {})
    rotation  = f"{log_cfg.get('rotation_size_mb', 10)} MB"
    retention = f"{log_cfg.get('retention_days', 7)} days"

    logger.remove()  # Drop bootstrap handler added at top of main.py
    # extra= keeps the default "module" tag so {extra[module]} never KeyErrors for
    # any record logged without an explicit logger.bind(module=...).
    logger.configure(
        extra={"module": "SYS"},
        patcher=lambda record: record.update(time=record["time"].astimezone(_IST)),
    )

    # Console — INFO and above, compact one-line format
    logger.add(
        sys.stderr,
        level    = "INFO",
        format   = _CONSOLE_FMT,
        colorize = True,
    )

    # System log — DEBUG and above, all non-strategy modules
    logger.add(
        str(logs_dir / "system.log"),
        level     = "DEBUG",
        format    = _FILE_FMT,
        rotation  = rotation,
        retention = retention,
        filter    = lambda r: r["extra"].get("module", "SYS") not in _STRATEGY_MODULES,
        encoding  = "utf-8",
    )

    # Strategy log — DEBUG and above, strategy modules only
    logger.add(
        str(logs_dir / "strategy.log"),
        level     = "DEBUG",
        format    = _FILE_FMT,
        rotation  = rotation,
        retention = retention,
        filter    = lambda r: r["extra"].get("module", "SYS") in _STRATEGY_MODULES,
        encoding  = "utf-8",
    )

    logger.bind(module="SETUP").success(
        f"Logging configured → {logs_dir}/{{system,strategy}}.log"
    )
