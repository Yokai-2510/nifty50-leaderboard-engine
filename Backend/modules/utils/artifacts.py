"""
artifacts — prepare end-of-session downloadable files for frontend/cloud retrieval.

Outputs (under data/{date}/strategies/{strategy_id}/analysis/artifacts):
  - positions_full_{date}.json      : complete positions + pnl/stats snapshot
  - positions_summary_{date}.csv    : flattened rows for quick review
  - positions_summary_{date}.xlsx   : Excel export (if pandas+engine available)
  - artifacts_{date}.json           : manifest with generated file names/status
"""

from __future__ import annotations

import csv
import json
import time
from pathlib import Path
from datetime import datetime
from typing import Any, Dict, List
from zoneinfo import ZoneInfo

_IST = ZoneInfo("Asia/Kolkata")


def prepare_session_artifacts(state: Dict[str, Any], reason: str = "shutdown") -> Dict[str, Any]:
    """
    Generate session artifacts from current SSOT positions snapshot.
    Safe to call multiple times; files are overwritten for the same date.
    """
    artifacts_dir = _artifacts_dir(state)
    session_date = state.get("system", {}).get("session_date", datetime.now().strftime("%Y-%m-%d"))
    generated_at = datetime.now(_IST).isoformat(timespec="seconds")

    with state["locks"]["positions"]:
        positions = list(state.get("positions", {}).get("positions", []))
        pnl = dict(state.get("positions", {}).get("pnl", {}))
        stats = dict(state.get("positions", {}).get("stats", {}))

    mode = (
        state.get("config", {})
        .get("strategy", {})
        .get("trading_mode", {})
        .get("mode", "paper")
    )

    # 1) Full JSON snapshot
    full_json_name = f"positions_full_{session_date}.json"
    full_json_path = artifacts_dir / full_json_name
    full_payload = {
        "session_date": session_date,
        "generated_at": generated_at,
        "reason": reason,
        "mode": mode,
        "pnl": pnl,
        "stats": stats,
        "positions": positions,
    }
    full_json_path.write_text(json.dumps(full_payload, indent=2), encoding="utf-8")

    # 2) Flat tabular summary rows
    rows = [_position_row(p) for p in positions]
    csv_name = f"positions_summary_{session_date}.csv"
    csv_path = artifacts_dir / csv_name
    _write_csv(csv_path, rows)

    # 3) Optional Excel export (best effort)
    xlsx_name = f"positions_summary_{session_date}.xlsx"
    xlsx_path = artifacts_dir / xlsx_name
    excel_ready = False
    excel_error = None
    try:
        import pandas as pd

        df = pd.DataFrame(rows if rows else [_empty_row()])
        df.to_excel(xlsx_path, index=False)
        excel_ready = True
    except Exception as e:
        excel_error = str(e)

    manifest = {
        "session_date": session_date,
        "generated_at": generated_at,
        "reason": reason,
        "mode": mode,
        "files": {
            "positions_full_json": full_json_name,
            "positions_summary_csv": csv_name,
            "positions_summary_xlsx": xlsx_name if excel_ready else None,
        },
        "excel_ready": excel_ready,
        "excel_error": excel_error,
    }
    manifest_name = f"artifacts_{session_date}.json"
    manifest_path = artifacts_dir / manifest_name
    manifest_path.write_text(json.dumps(manifest, indent=2), encoding="utf-8")

    return {
        "artifacts_dir": str(artifacts_dir),
        "manifest": manifest_name,
        "positions_full_json": full_json_name,
        "positions_summary_csv": csv_name,
        "positions_summary_xlsx": (xlsx_name if excel_ready else None),
        "excel_ready": excel_ready,
    }


def _artifacts_dir(state: Dict[str, Any]) -> Path:
    analysis = Path(state.get("config", {}).get("paths", {}).get("analysis", "data/analysis"))
    out = analysis / "artifacts"
    out.mkdir(parents=True, exist_ok=True)
    return out


def _write_csv(path: Path, rows: List[Dict[str, Any]]) -> None:
    data = rows if rows else [_empty_row()]
    fieldnames = list(data[0].keys())
    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(data)


def _position_row(position: Dict[str, Any]) -> Dict[str, Any]:
    pd = position.get("position_details", {})
    inst = position.get("instrument_details", {})
    ent = position.get("entry_details", {})
    ext = position.get("exit_details", {})
    stat = position.get("position_stats", {})

    is_closed = pd.get("status") == "CLOSED"
    pnl_theoretical = stat.get("final_pnl", 0.0) if is_closed else stat.get("pnl", 0.0)
    pnl_actual = stat.get("final_pnl_realistic", pnl_theoretical) if is_closed else stat.get("pnl_realistic", pnl_theoretical)
    pnl_pct = stat.get("final_pnl_pct", 0.0) if is_closed else stat.get("pnl_pct", 0.0)

    return {
        "position_id": pd.get("id", ""),
        "signal_id": pd.get("signal_id", ""),
        "mode": pd.get("mode", "paper"),
        "status": pd.get("status", ""),
        "outcome": pd.get("outcome", ""),
        "symbol": inst.get("symbol", ""),
        "option_type": inst.get("option_type", ""),
        "strike": inst.get("strike", 0),
        "quantity": inst.get("quantity", 0),
        "entry_price": ent.get("filled_price", 0.0),
        "exit_price": ext.get("filled_price", 0.0),
        "trigger": ext.get("trigger", ""),
        "pnl_theoretical": pnl_theoretical,
        "pnl_actual": pnl_actual,
        "pnl_pct": pnl_pct,
        "charges_simulated": stat.get("charges_simulated", 0.0),
        "broker_confirmed_entry": ent.get("broker_confirmed", False),
        "broker_confirmed_exit": ext.get("broker_confirmed", False),
        "entry_time_ist": ent.get("fill_time_ist", ""),
        "exit_time_ist": ext.get("fill_time_ist", ""),
        "holding_seconds": stat.get("holding_time_seconds", 0.0),
    }


def _empty_row() -> Dict[str, Any]:
    return {
        "position_id": "",
        "signal_id": "",
        "mode": "",
        "status": "",
        "outcome": "",
        "symbol": "",
        "option_type": "",
        "strike": 0,
        "quantity": 0,
        "entry_price": 0.0,
        "exit_price": 0.0,
        "trigger": "",
        "pnl_theoretical": 0.0,
        "pnl_actual": 0.0,
        "pnl_pct": 0.0,
        "charges_simulated": 0.0,
        "broker_confirmed_entry": False,
        "broker_confirmed_exit": False,
        "entry_time_ist": "",
        "exit_time_ist": "",
        "holding_seconds": 0.0,
    }
