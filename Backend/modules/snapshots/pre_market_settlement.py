"""
pre_market_settlement — saves stock leaderboard after pre-market settlement (09:09).

Flow:
  1. Resolve snapshot directory from state["config"]["paths"]["snapshots"].
  2. Collect all stocks from state["market_data"]["stocks"] under market_data lock.
  3. Sort by change_pct descending.
  4. Write to pre_market_settlement_09_10.csv (overwrite each time).
  5. Write option premiums (CE/PE LTPs per symbol) to state["market_data"]["pre_settlement_option_premiums"].
  6. Write leaderboard thresholds to state["market_data"]["pre_settlement_leaderboard"].

Functions:
  save_pre_market_settlement_snapshot — builds and writes the CSV; called by snapshot_service.

Notes:
  - Triggered when current time is in [09:09:00, 09:09:00 + window_seconds] (configurable).
  - Captures post-settlement prices which differ from the 09:08 pre-settlement snapshot.
  - pre_settlement_option_premiums is used by direction_prediction mode "post_settlement_bias".
  - pre_settlement_leaderboard is used by entry_filters change_pct_threshold "auto_premarket" mode.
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


def save_pre_market_settlement_snapshot(state: Dict[str, Any]) -> None:
    """Save pre-market settlement snapshot at 09:09."""
    try:
        snapshots_dir = Path(state["config"]["paths"]["snapshots"])
        snapshots_dir.mkdir(parents=True, exist_ok=True)

        filename = "pre_market_settlement_09_10.csv"
        filepath = snapshots_dir / filename

        current_time  = time.time()
        ist_timestamp = datetime.fromtimestamp(current_time, tz=_IST).isoformat(timespec="milliseconds")

        with state["locks"]["market_data"]:
            stocks  = state["market_data"]["stocks"]
            options = state["market_data"]["options"]

            # Build complete stock list
            stock_data = []
            for symbol, data in stocks.items():
                stock_data.append({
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
                })

            stock_data.sort(key=lambda x: x["change_pct"], reverse=True)

            # Snapshot option premiums for direction_prediction post_settlement_bias mode.
            # Structure: {symbol: {"CE": {strike: ltp}, "PE": {strike: ltp}}}
            option_premiums = {}
            for symbol, sym_options in options.items():
                ce_chain = sym_options.get("CE", {})
                pe_chain = sym_options.get("PE", {})
                if not ce_chain and not pe_chain:
                    continue
                option_premiums[symbol] = {
                    "CE": {strike: opt.get("ltpc", {}).get("ltp", 0.0) for strike, opt in ce_chain.items()},
                    "PE": {strike: opt.get("ltpc", {}).get("ltp", 0.0) for strike, opt in pe_chain.items()}
                }

            # Leaderboard thresholds for change_pct_threshold auto_premarket mode.
            top_gainer_pct = stock_data[0]["change_pct"]  if stock_data else 0.0
            top_loser_pct  = abs(stock_data[-1]["change_pct"]) if stock_data else 0.0

            # Write in-memory state for strategy modules to use (under same lock)
            state["market_data"]["pre_settlement_option_premiums"] = option_premiums
            state["market_data"]["pre_settlement_leaderboard"] = {
                "top_gainer_pct": top_gainer_pct,
                "top_loser_pct":  top_loser_pct,
                "timestamp_epoch": current_time,
                "timestamp_ist":   ist_timestamp
            }

        # Write CSV
        with open(filepath, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=[
                "timestamp_epoch", "timestamp_ist", "symbol", "ltp", "prev_close",
                "open", "high", "low", "change_pct", "volume"
            ])
            writer.writeheader()
            writer.writerows(stock_data)

        # Persist option premiums to JSON for crash recovery and audit trail
        premiums_path = snapshots_dir / "pre_market_option_premiums.json"
        import json
        premiums_payload = {
            "metadata": {
                "timestamp_epoch": current_time,
                "timestamp_ist": ist_timestamp,
                "symbols_count": len(option_premiums),
            },
            "leaderboard_thresholds": {
                "top_gainer_pct": top_gainer_pct,
                "top_loser_pct": top_loser_pct,
            },
            "premiums": {sym: {ot: {str(k): v for k, v in strikes.items()}
                               for ot, strikes in data.items()}
                         for sym, data in option_premiums.items()},
        }
        with open(premiums_path, "w", encoding="utf-8") as f:
            json.dump(premiums_payload, f, indent=2)

        _log.info(f"pre_market_settlement saved: {filepath.name} "
                  f"| gainer_pct={top_gainer_pct:+.2f}% loser_pct={top_loser_pct:.2f}% "
                  f"| option_premiums={len(option_premiums)} symbols (JSON persisted)")

    except Exception as e:
        _log.opt(exception=True).error(f"ERROR saving pre-market settlement snapshot: {e}")