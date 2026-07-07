"""
position_closed — persists a closed position to disk (JSON + summary CSV).

Flow:
  1. save_position_closed_snapshot orchestrates both outputs.
  2. _save_position_json writes the full position dict as {position_id}.json.
  3. _append_to_summary_csv appends a flat summary row to positions_summary.csv.

Notes:
  - Both outputs land in state["config"]["paths"]["orders"].
  - Position uses categorical schema: position_details, instrument_details,
    entry_details, exit_details, position_stats, advanced_details.
"""

import json
import csv
from pathlib import Path
from typing import Dict, Any
from loguru import logger

_log = logger.bind(module="SNAP")


def save_position_closed_snapshot(state: Dict[str, Any], position: Dict[str, Any]) -> None:
    try:
        _save_position_json(state, position)
        _append_to_summary_csv(state, position)

        pos_id = position.get("position_details", {}).get("id", "UNKNOWN")
        _log.info(f"position saved: {pos_id}")

    except Exception as e:
        pos_id = position.get("position_details", {}).get("id", "UNKNOWN")
        _log.error(f"ERROR saving position {pos_id}: {e}")


def _save_position_json(state: Dict[str, Any], position: Dict[str, Any]) -> None:
    # Writes full position dict to orders/positions/{id}.json.
    positions_dir = Path(state["config"]["paths"]["orders"]) / "positions"
    positions_dir.mkdir(parents=True, exist_ok=True)

    pos_id   = position.get("position_details", {}).get("id", "unknown")
    exit_det = position.get("exit_details", {})

    filepath = positions_dir / f"{pos_id}.json"

    snapshot_data = {
        "snapshot_version": "2.0",
        "saved_at_epoch":   exit_det.get("fill_time_epoch", 0.0),
        "saved_at_ist":     exit_det.get("fill_time_ist",   ""),
        "position_data":    position
    }

    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(snapshot_data, f, indent=2)


def _append_to_summary_csv(state: Dict[str, Any], position: Dict[str, Any]) -> None:
    # Appends a flat summary row to orders/positions_summary.csv.
    summary_file = Path(state["config"]["paths"]["orders"]) / "positions_summary.csv"
    file_exists  = summary_file.exists()

    pd   = position.get("position_details",   {})
    inst = position.get("instrument_details",  {})
    ent  = position.get("entry_details",       {})
    ext  = position.get("exit_details",        {})
    stat = position.get("position_stats",      {})
    adv  = position.get("advanced_details",    {})
    lat  = adv.get("latency", {})

    row = {
        # Identity
        "position_id":    pd.get("id",        ""),
        "signal_id":      pd.get("signal_id", ""),
        "strategy_id":    pd.get("strategy_id", ""),
        "mode":           pd.get("mode",      ""),
        "category":       pd.get("category",  ""),
        "direction":      pd.get("direction", ""),
        "outcome":        pd.get("outcome",   ""),

        # Instrument
        "symbol":      inst.get("symbol",      ""),
        "option_type": inst.get("option_type", ""),
        "strike":      inst.get("strike",      0),
        "quantity":    inst.get("quantity",     0),
        "lot_size":    inst.get("lot_size",     0),

        # Entry
        "entry_order_id":         ent.get("order_id",         ""),
        "entry_signal_price":     ent.get("signal_price",     0.0),
        "entry_filled_price":     ent.get("filled_price",     0.0),
        "entry_spot_price":       ent.get("spot_price",       0.0),
        "entry_signal_time_ist":  ent.get("signal_time_ist",  ""),
        "entry_fill_time_ist":    ent.get("fill_time_ist",    ""),
        "entry_status":           ent.get("status",           ""),

        # Exit
        "exit_order_id":         ext.get("order_id",          ""),
        "exit_trigger":          ext.get("trigger",           ""),
        "exit_trigger_price":    ext.get("trigger_price",     0.0),
        "exit_filled_price":     ext.get("filled_price",      0.0),
        "exit_trigger_time_ist": ext.get("trigger_time_ist",  ""),
        "exit_fill_time_ist":    ext.get("fill_time_ist",     ""),
        "exit_status":           ext.get("status",            ""),

        # Performance
        "holding_seconds":     stat.get("holding_time_seconds", 0.0),
        "pnl":                 stat.get("final_pnl",            0.0),
        "pnl_pct":             stat.get("final_pnl_pct",        0.0),
        "pnl_realistic":       stat.get("final_pnl_realistic",  0.0),
        "peak_price":          stat.get("peak_price",           0.0),
        "lowest_price":        stat.get("lowest_price",         0.0),
        "max_favorable_move":  stat.get("max_favorable_move",   0.0),
        "max_adverse_move":    stat.get("max_adverse_move",     0.0),

        # Risk
        "stop_loss_price":  stat.get("stop_loss_price", 0.0),
        "target_price":     stat.get("target_price",    0.0),

        # Latency
        "signal_to_order_ms":       lat.get("signal_to_order_ms",       0.0),
        "order_api_ms":             lat.get("order_api_ms",             0.0),
        "signal_to_fill_ms":        lat.get("signal_to_fill_ms",        0.0),
        "trigger_to_exit_order_ms": lat.get("trigger_to_exit_order_ms", 0.0),
        "exit_order_api_ms":        lat.get("exit_order_api_ms",        0.0),
        "trigger_to_exit_fill_ms":  lat.get("trigger_to_exit_fill_ms",  0.0),
    }

    with open(summary_file, "a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=row.keys())
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)
