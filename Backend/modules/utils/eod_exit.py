"""
eod_exit — exit all active positions at EOD.

Paper mode: marks each ACTIVE position as CLOSED with EOD_SQUAREOFF trigger,
            uses current LTP as fill price, computes final PnL.
Live mode:  calls broker exit_all_positions API first, then runs same cleanup.
"""

import time
from datetime import datetime
from typing import Dict, Any
from zoneinfo import ZoneInfo
from loguru import logger

_IST = ZoneInfo("Asia/Kolkata")
_log = logger.bind(module="EOD")


def exit_all_positions_eod(state: Dict[str, Any]) -> int:
    """
    Exit all ACTIVE positions. Returns count of positions closed.
    Called at EOD square-off time and during graceful shutdown.
    """
    with state["locks"]["positions"]:
        active_positions = [
            p for p in state["positions"]["positions"]
            if p.get("position_details", {}).get("status") == "ACTIVE"
        ]

    has_live_active = any(
        str(p.get("position_details", {}).get("mode", "paper")).lower() == "live"
        for p in active_positions
    )

    # Live: call broker API first (only if any active live positions exist).
    if has_live_active:
        _broker_exit_all(state)

    # Close all ACTIVE positions in SSOT
    closed_count = _close_active_positions(state)

    if closed_count > 0:
        _log.info(f"Closed {closed_count} positions")

    return closed_count


def _broker_exit_all(state: Dict[str, Any]) -> None:
    """Call broker exit_all_positions API."""
    try:
        from brokers.upstox.orders import exit_all_positions

        api_cfg   = state["config"].get("api", {})
        headers   = state["config"].get("headers", {})
        api_state = state["positions"]["api_state"]

        result = exit_all_positions(api_cfg, headers, api_state)

        if result["success"]:
            _log.info(f"Broker exit_all: {result['successful']}/{result['total']} successful")
        else:
            _log.error(f"Broker exit_all failed: {result.get('error', 'unknown')}")

    except Exception as e:
        _log.error(f"Broker exit_all error: {e}")


def _close_active_positions(state: Dict[str, Any]) -> int:
    """Mark all ACTIVE positions as CLOSED with EOD_SQUAREOFF trigger."""
    from strategy.strategy_utils import calculate_paper_charges

    now     = time.time()
    now_ist = datetime.fromtimestamp(now, tz=_IST).isoformat(timespec="milliseconds")
    closed  = 0

    with state["locks"]["positions"]:
        for position in state["positions"]["positions"]:
            pd = position.get("position_details", {})
            if pd.get("status") != "ACTIVE":
                continue

            stat = position.get("position_stats", {})
            ent  = position.get("entry_details",  {})
            ext  = position.get("exit_details",   {})

            current_ltp  = stat.get("current_ltp", 0.0)
            entry_price  = ent.get("filled_price", 0.0)
            quantity     = position.get("instrument_details", {}).get("quantity", 0)
            pos_mode     = str(pd.get("mode", "paper")).lower()

            # Set exit details
            ext["trigger"]            = "EOD_SQUAREOFF"
            ext["trigger_time_epoch"] = now
            ext["trigger_time_ist"]   = now_ist
            ext["trigger_price"]      = current_ltp
            ext["filled_price"]       = current_ltp
            ext["filled_quantity"]    = quantity
            ext["fill_time_epoch"]    = now
            ext["fill_time_ist"]      = now_ist
            ext["status"]             = "FILLED"
            ext["broker_confirmed"]   = (pos_mode == "live")

            # Set position status
            pd["status"]           = "CLOSED"
            pd["closed_at_epoch"]  = now
            pd["closed_at_ist"]    = now_ist

            # Compute final PnL
            if entry_price > 0:
                pnl     = (current_ltp - entry_price) * quantity
                pnl_pct = ((current_ltp - entry_price) / entry_price) * 100
            else:
                pnl     = 0.0
                pnl_pct = 0.0

            stat["final_pnl"]     = round(pnl, 2)
            stat["final_pnl_pct"] = round(pnl_pct, 2)

            if pos_mode == "paper":
                charges = calculate_paper_charges(entry_price, current_ltp, quantity)
                stat["charges_simulated"] = round(charges, 2)
                stat["final_pnl_realistic"] = round(pnl - charges, 2)
            else:
                stat["final_pnl_realistic"] = round(
                    stat.get("broker_pnl", pnl),
                    2
                )

            # Holding time
            entry_epoch = ent.get("fill_time_epoch", now)
            stat["holding_time_seconds"] = round(now - entry_epoch, 2)

            # Outcome
            pd["outcome"] = "WIN" if pnl > 0 else ("LOSS" if pnl < 0 else "BREAKEVEN")

            # Persist position snapshot to disk immediately (crash-safe)
            try:
                try:
                    from snapshots.position_closed import save_position_closed_snapshot
                except ModuleNotFoundError:
                    from modules.snapshots.position_closed import save_position_closed_snapshot
                save_position_closed_snapshot(state, position.copy())
            except Exception:
                # Fallback: queue for snapshot service to retry
                state["snapshot_queues"]["positions_closed_pending"].append(position.copy())

            closed += 1

    # Update aggregate PnL
    if closed > 0:
        _recalc_pnl(state)

    return closed


def _recalc_pnl(state: Dict[str, Any]) -> None:
    """Recalculate aggregate PnL from all positions."""
    with state["locks"]["positions"]:
        all_pos  = state["positions"]["positions"]
        realized = sum(
            p.get("position_stats", {}).get("final_pnl", 0.0)
            for p in all_pos
            if p.get("position_details", {}).get("status") == "CLOSED"
        )
        unrealized = sum(
            p.get("position_stats", {}).get("pnl", 0.0)
            for p in all_pos
            if p.get("position_details", {}).get("status") == "ACTIVE"
        )
        state["positions"]["pnl"]["realized"]   = round(realized, 2)
        state["positions"]["pnl"]["unrealized"] = round(unrealized, 2)
        state["positions"]["pnl"]["total"]      = round(realized + unrealized, 2)
