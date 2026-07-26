"""
position_evaluation — full position lifecycle for one concurrent position slot.

This module is the thread entry point for each position worker. It owns the
complete lifecycle: signal intake → gate check → entry → monitor → exit → cleanup.

Flow:
  1. evaluate_position loop: block on signal_queue → gate check → entry → monitor → cleanup.
  2. Gate: reject signal if the symbol already has an ACTIVE position.
  3. Entry: delegated to order_management.place_entry_order.
  4. Monitor: tight loop — update LTP/PnL/TSL/OHLC → check exit criteria → break on fill.
     Live mode: monitor loop reads broker_pnl from position_stats (updated by background_service).
  5. Cleanup: finalize PnL + realistic PnL, update portfolio stats, mark CLOSED, queue snapshot.

Functions:
  evaluate_position      — thread entry point; one per max_positions slot.
  _wait_for_signal       — blocks on signal_queue.get(timeout=0.5).
  _is_position_active    — True if symbol already has an ACTIVE position in unified list.
  monitor_position       — tight exit-check loop; breaks when exit triggered and filled.
  _snapshot_market_data  — single-lock acquire; returns (options_snap, stocks_snap).
  _update_position_feed  — updates LTP, PnL, peak, lowest, OHLC, holding time.
  _set_exit_trigger      — stamps exit trigger name and epoch on position dict.
  cleanup_position       — finalizes PnL, updates portfolio stats, marks CLOSED, queues snapshot.
  _finalize_pnl          — computes final_pnl, final_pnl_pct, final_pnl_realistic.
  _fill_derived_latency  — backfills missing derived latency fields.
  _update_portfolio_stats — updates realized PnL, unrealized, win_rate, avg_win/loss.

Notes:
  - N workers share one signal_queue; each pops exactly one signal and owns it until closed.
  - Paper mode: fills simulated; realistic PnL = theoretical - simulated charges.
  - Live mode: realistic PnL read from position_stats.broker_pnl (set by background_service).
  - All position key paths use the categorical schema (position_details, instrument_details, etc.).
"""

import time
import queue
from datetime import datetime
from typing import Optional

from loguru import logger as _logger

from strategy.exit_condition import evaluate_exit_criteria, update_trailing_sl, update_trailing_target
from strategy.strategy_utils import (
    epoch_to_ist,
    filter_active_positions,
    is_symbol_active,
    calculate_paper_charges,
)
from strategy import order_management
from utils.initialize_state import create_positions_stats_template
from utils.utilities import is_market_active

_log = _logger.bind(module="POSITION_WORKER")


def evaluate_position(state: dict, worker_id: int) -> None:
    # Thread entry point — one per max_positions slot. Owns the full position lifecycle.
    while state["system"]["is_running"]:
        try:
            state["system"]["heartbeats"]["position_workers"] = time.time()

            work_type, payload = _wait_for_work_item(state)
            if payload is None:
                continue

            if work_type == "resume":
                position = payload
                if not _should_resume_position(state, position):
                    continue

                position["position_details"]["worker_id"] = worker_id
                _log.info(
                    f"WORKER-{worker_id} Resuming ACTIVE position: "
                    f"{position.get('instrument_details', {}).get('symbol', '?')}"
                )

                exited = monitor_position(state, position, worker_id)
                if exited and position.get("position_details", {}).get("status") == "ACTIVE":
                    cleanup_position(state, position)
                continue

            signal = payload

            # Reject new entries when paused or outside market hours
            if not state["system"].get("trading_active", True) or not is_market_active(state):
                _log.debug(f"WORKER-{worker_id} Signal dropped (paused/market closed): {signal.get('symbol', '?')}")
                continue

            if _is_position_active(state, signal["symbol"]):
                continue

            position = order_management.place_entry_order(state, signal, worker_id)
            if position is None:
                continue

            exited = monitor_position(state, position, worker_id)
            if exited:
                cleanup_position(state, position)

        except Exception as e:
            _log.opt(exception=True).error(f"WORKER-{worker_id} ERROR: {e}")
            time.sleep(0.5)


# ---------------------------------------------------------------------------
# Signal intake
# ---------------------------------------------------------------------------

def _wait_for_work_item(state: dict) -> tuple[str, Optional[dict]]:
    # ACTIVE restored positions are always resumed before consuming new signals.
    try:
        resume_queue = state["positions"].get("resume_queue")
        if resume_queue is not None:
            try:
                return "resume", resume_queue.get_nowait()
            except queue.Empty:
                pass
    except Exception:
        pass

    try:
        return "signal", state["signals"]["signal_queue"].get(timeout=0.5)
    except queue.Empty:
        return "", None


def _should_resume_position(state: dict, position: dict) -> bool:
    # Skip stale queue items if the shared position object is no longer ACTIVE.
    pos_id = position.get("position_details", {}).get("id", "")
    if not pos_id:
        return False

    with state["locks"]["positions"]:
        for candidate in state["positions"]["positions"]:
            if candidate.get("position_details", {}).get("id") == pos_id:
                return candidate.get("position_details", {}).get("status") == "ACTIVE"
    return False


# ---------------------------------------------------------------------------
# Active position gate
# ---------------------------------------------------------------------------

def _is_position_active(state: dict, symbol: str) -> bool:
    # Returns True if the symbol already has an ACTIVE position.
    with state["locks"]["positions"]:
        return is_symbol_active(state["positions"]["positions"], symbol)


# ---------------------------------------------------------------------------
# Monitor loop
# ---------------------------------------------------------------------------

def monitor_position(state: dict, position: dict, worker_id: int) -> bool:
    # Tight loop: checks exit triggers on every iteration.
    # Exit conditions are per-strategy: each strategy block owns a full
    # exit_conditions section (global section is the fallback).
    from strategy.strategy_registry import exit_conditions_for
    strategy_id = position.get("position_details", {}).get("strategy_id", "leaderboard_overtake")
    exits_cfg  = exit_conditions_for(state, strategy_id)
    monitor_ms = state["config"]["strategy"]["positions"].get("monitor_interval_ms", 25) / 1000.0

    while state["system"]["is_running"]:
        # Externally stamped exits (MANUAL from the UI/broker sync, ND_EXIT from
        # the Net-Delta-threshold strategy) must be checked FIRST — before any
        # market data or tick guards. Otherwise positions with no ticks
        # (price_updates_count < 2) could never exit.
        trigger = position["exit_details"]["trigger"]
        if trigger in ("MANUAL", "ND_EXIT", "TRIAD_EXIT", "ODC_EXIT"):
            # External broker/manual-close detection may already carry a filled exit.
            if (position["exit_details"].get("status") == "FILLED" and
                    position["exit_details"].get("fill_time_epoch", 0.0) > 0):
                return True

            # Stamped trigger without a filled exit -> place the order now.
            _set_exit_trigger(position, trigger)
            success = order_management.place_exit_order(state, position, worker_id)
            if success:
                return True
            time.sleep(monitor_ms)
            continue

        # Snapshot market data in one lock acquire, then work lock-free.
        options_snap, stocks_snap = _snapshot_market_data(state, position["instrument_details"]["symbol"])

        if options_snap is None:
            time.sleep(monitor_ms)
            continue

        _update_position_feed(position, options_snap, stocks_snap)
        update_trailing_sl(position, exits_cfg.get("trailing_stop", {}))
        update_trailing_target(position, exits_cfg.get("trailing_target", {}))

        # Skip exit evaluation on the very first tick. At market open, ltpc.ltp may
        # carry the previous day's closing price (stale pre-market data) before any
        # real trade happens. Waiting for a second fresh tick prevents false triggers.
        if position["position_stats"]["price_updates_count"] < 2:
            time.sleep(monitor_ms)
            continue

        triggered, trigger_name = evaluate_exit_criteria(position, exits_cfg)
        if triggered:
            _set_exit_trigger(position, trigger_name)
            success = order_management.place_exit_order(state, position, worker_id)
            if success:
                return True

        time.sleep(monitor_ms)

    # Loop ended due shutdown/stop flag before a confirmed exit.
    return False


def _snapshot_market_data(state: dict, symbol: str) -> tuple:
    # Acquires the market_data lock once and extracts only what the position needs.
    with state["locks"]["market_data"]:
        try:
            options_snap = state["market_data"]["options"].get(symbol, {})
            stocks_snap  = state["market_data"]["stocks"].get(symbol, {})
            return options_snap, stocks_snap
        except Exception:
            return None, None


def _update_position_feed(position: dict, options_snap: dict, stocks_snap: dict) -> None:
    # Pure: updates LTP, PnL, peak, lowest, holding time, OHLC. No locks, no I/O.
    instr = position["instrument_details"]
    stats = position["position_stats"]

    try:
        option      = (options_snap
                       .get(instr["option_type"], {})
                       .get(instr["strike"], {}))
        current_ltp  = option.get("ltpc", {}).get("ltp", 0.0)
        bid          = float(option.get("best_bid", {}).get("price", 0.0) or 0.0)
        ask          = float(option.get("best_ask", {}).get("price", 0.0) or 0.0)
        current_spot = stocks_snap.get("ltp", 0.0)
    except (KeyError, TypeError):
        return

    if current_ltp <= 0:
        return

    now     = time.time()
    now_ist = epoch_to_ist(now)

    # Mark to MID (fair value), not LTP. Entry fills near the ask, so an
    # LTP mark shows the position several % underwater the instant it opens —
    # purely the bid-ask spread, not adverse movement — and prints in and out
    # as the LTP bounces between bid and ask. That phantom loss both misreads
    # P&L and fires spread-noise exits. MID is the honest mark and is stable;
    # it falls back to LTP only when the book is one-sided/absent.
    mark = ((bid + ask) / 2.0) if (bid > 0 and ask > 0) else current_ltp

    stats["current_ltp"]  = current_ltp
    stats["current_mark"] = round(mark, 2)
    stats["current_spot"] = current_spot

    if mark > stats["peak_price"]:
        stats["peak_price"] = mark
    if mark < stats["lowest_price"] or stats["lowest_price"] == 0.0:
        stats["lowest_price"] = mark

    entry        = position["entry_details"]["filled_price"]
    quantity     = instr["quantity"]
    pnl_per_unit = mark - entry
    stats["pnl"]     = round(pnl_per_unit * quantity, 2)
    stats["pnl_pct"] = round((pnl_per_unit / entry) * 100, 4) if entry > 0 else 0.0

    stats["holding_time_seconds"] = now - position["entry_details"]["fill_time_epoch"]

    # Paper realistic PnL: theoretical minus simulated charges
    if position["position_details"]["mode"] == "paper":
        charges = stats.get("charges_simulated", 0.0)
        stats["pnl_realistic"] = round(stats["pnl"] - charges, 2)
    # Live realistic PnL: broker_pnl is updated by background_service (1s poll)
    # stats["pnl_realistic"] is set directly there — nothing to do here

    # OHLC during holding
    ohlc = stats["holding_ohlc"]
    if ohlc["open"] == 0.0:
        ohlc["open"] = current_ltp; ohlc["open_time_epoch"] = now; ohlc["open_time_ist"] = now_ist
    if current_ltp > ohlc["high"]:
        ohlc["high"] = current_ltp; ohlc["high_time_epoch"] = now; ohlc["high_time_ist"] = now_ist
    if current_ltp < ohlc["low"] or ohlc["low"] == 0.0:
        ohlc["low"]  = current_ltp; ohlc["low_time_epoch"]  = now; ohlc["low_time_ist"]  = now_ist
    ohlc["close"] = current_ltp; ohlc["close_time_epoch"] = now; ohlc["close_time_ist"] = now_ist

    # Monitoring stats
    stats["price_updates_count"] += 1
    if stats["pnl_pct"] > stats["max_favorable_move"]:
        stats["max_favorable_move"] = stats["pnl_pct"]
    if stats["pnl_pct"] < stats["max_adverse_move"]:
        stats["max_adverse_move"] = stats["pnl_pct"]


def _set_exit_trigger(position: dict, trigger_name: str) -> None:
    trigger_epoch = time.time()
    exd           = position["exit_details"]
    lat           = position["advanced_details"]["latency"]

    # Don't overwrite if already set (e.g. MANUAL set by background_service)
    if exd["trigger"] is not None and exd["trigger"] != trigger_name:
        return

    exd["trigger"]            = trigger_name
    exd["trigger_time_epoch"] = trigger_epoch
    exd["trigger_time_ist"]   = epoch_to_ist(trigger_epoch)
    exd["trigger_price"]      = position["position_stats"]["current_ltp"]
    lat["exit_trigger_epoch"] = trigger_epoch
    lat["exit_trigger_ist"]   = epoch_to_ist(trigger_epoch)


# ---------------------------------------------------------------------------
# Cleanup
# ---------------------------------------------------------------------------

def cleanup_position(state: dict, position: dict) -> None:
    # Finalizes PnL, computes derived latency, marks CLOSED, queues for snapshot.
    _finalize_pnl(position)
    _fill_derived_latency(position)

    now = time.time()
    position["position_details"]["status"]       = "CLOSED"
    position["position_details"]["closed_at_epoch"] = now
    position["position_details"]["closed_at_ist"]   = epoch_to_ist(now)

    # Bump version counter so frontend knows to refetch
    with state["locks"]["positions"]:
        state["positions"]["version"] = state["positions"].get("version", 0) + 1

    # Update aggregates only after status transition so closed-position
    # rollups (paper capital, win/loss, counts) include this position.
    _update_portfolio_stats(state, position)

    # Persist position snapshot to disk immediately (crash-safe)
    try:
        try:
            from snapshots.position_closed import save_position_closed_snapshot
        except ModuleNotFoundError:
            from modules.snapshots.position_closed import save_position_closed_snapshot
        save_position_closed_snapshot(state, position.copy())
    except Exception as e:
        _log.error(f"Failed to save position snapshot immediately: {e}")
        # Fallback: queue for snapshot service to retry
        with state["locks"]["system"]:
            state["snapshot_queues"]["positions_closed_pending"].append(position.copy())

    stats = position["position_stats"]
    _log.info(
        f"CLOSED {position['instrument_details']['symbol']}"
        f" | PnL: \u20b9{stats['final_pnl']:.2f} ({stats['final_pnl_pct']:+.2f}%)"
        f" | realistic: \u20b9{stats['final_pnl_realistic']:.2f}"
        f" | {position['exit_details']['trigger']}"
    )


def _finalize_pnl(position: dict) -> None:
    instr       = position["instrument_details"]
    ed          = position["entry_details"]
    exd         = position["exit_details"]
    stats       = position["position_stats"]

    entry_price = ed["filled_price"]
    exit_price  = exd["filled_price"]
    quantity    = instr["quantity"]

    pnl_per_unit = exit_price - entry_price
    total_pnl    = pnl_per_unit * quantity
    pnl_pct      = (pnl_per_unit / entry_price * 100) if entry_price > 0 else 0.0

    stats["final_pnl"]     = round(total_pnl, 2)
    stats["final_pnl_pct"] = round(pnl_pct, 4)

    mode = position["position_details"]["mode"]
    if mode == "paper":
        # Realistic = theoretical - simulated charges (finalized charges set by order_management)
        charges = stats.get("charges_simulated", 0.0)
        stats["final_pnl_realistic"] = round(total_pnl - charges, 2)
    else:
        # Live: use broker_pnl as the realistic final PnL
        stats["final_pnl_realistic"] = stats.get("broker_pnl", total_pnl)

    # Outcome classification
    if total_pnl > 0:
        position["position_details"]["outcome"] = "WIN"
    elif total_pnl < 0:
        position["position_details"]["outcome"] = "LOSS"
    else:
        position["position_details"]["outcome"] = "BREAKEVEN"

    # Exit slippage vs trigger price
    trigger_price = exd.get("trigger_price", 0.0)
    if trigger_price > 0:
        position["advanced_details"].setdefault("exit_slippage",
            round(exit_price - trigger_price, 4))

    # Derive total holding latency
    lat = position["advanced_details"]["latency"]
    if ed["fill_time_epoch"] > 0 and exd["fill_time_epoch"] > 0:
        hold_sec = max(0.0, exd["fill_time_epoch"] - ed["fill_time_epoch"])
        stats["holding_time_seconds"] = hold_sec
        lat["total_holding_ms"] = hold_sec * 1000


def _fill_derived_latency(position: dict) -> None:
    lat = position["advanced_details"]["latency"]
    ed  = position["entry_details"]
    exd = position["exit_details"]

    if lat["signal_create_epoch"] > 0 and lat["entry_fill_epoch"] > 0:
        if lat["signal_to_fill_ms"] == 0.0:
            lat["signal_to_fill_ms"] = (
                (lat["entry_fill_epoch"] - lat["signal_create_epoch"]) * 1000
            )

    if lat["exit_trigger_epoch"] > 0 and lat["exit_fill_epoch"] > 0:
        if lat["trigger_to_exit_fill_ms"] == 0.0:
            lat["trigger_to_exit_fill_ms"] = (
                (lat["exit_fill_epoch"] - lat["exit_trigger_epoch"]) * 1000
            )


def _update_portfolio_stats(state: dict, position: dict) -> None:
    final_pnl = position["position_stats"]["final_pnl"]

    with state["locks"]["positions"]:
        stats_template = create_positions_stats_template()
        merged_stats = state["positions"].get("stats", {})
        if not isinstance(merged_stats, dict):
            merged_stats = {}
        coerced = stats_template
        coerced.update(merged_stats)
        state["positions"]["stats"] = coerced

        state["positions"]["pnl"]["realized"] = round(
            state["positions"]["pnl"]["realized"] + final_pnl, 2
        )

        # Unrealized = sum of PnL of all remaining ACTIVE positions
        unrealized = sum(
            p["position_stats"].get("pnl", 0)
            for p in state["positions"]["positions"]
            if (p["position_details"]["status"] == "ACTIVE" and
                p["position_details"]["id"] != position["position_details"]["id"])
        )
        state["positions"]["pnl"]["unrealized"] = round(unrealized, 2)
        state["positions"]["pnl"]["total"]       = round(
            state["positions"]["pnl"]["realized"] + unrealized, 2
        )

        state["positions"]["stats"]["total_exits_confirmed"] += 1

        # Win rate and avg win/loss across all closed positions
        closed = [p for p in state["positions"]["positions"]
                  if p["position_details"]["status"] in ("CLOSED", "FAILED")]
        wins   = [p for p in closed if p["position_details"]["outcome"] == "WIN"]
        losses = [p for p in closed if p["position_details"]["outcome"] == "LOSS"]
        total  = len(closed)

        st = state["positions"]["stats"]
        st["avg_holding_time_seconds"] = round(
            sum(p["position_stats"].get("holding_time_seconds", 0.0) for p in closed) / total,
            2,
        ) if total > 0 else 0.0
        st["win_rate"] = round((len(wins) / total * 100), 2) if total > 0 else 0.0
        st["avg_win_pct"] = 0.0
        st["avg_loss_pct"] = 0.0
        st["largest_win"] = 0.0
        st["largest_loss"] = 0.0
        if wins:
            st["avg_win_pct"] = round(
                sum(p["position_stats"]["final_pnl_pct"] for p in wins) / len(wins), 4
            )
            st["largest_win"] = round(
                max(p["position_stats"].get("final_pnl", 0.0) for p in wins), 2
            )
        if losses:
            st["avg_loss_pct"] = round(
                sum(p["position_stats"]["final_pnl_pct"] for p in losses) / len(losses), 4
            )
            st["largest_loss"] = round(
                min(p["position_stats"].get("final_pnl", 0.0) for p in losses), 2
            )

    # Update paper capital wallet (paper mode only — aggregate from all closed positions).
    # Two separate lock acquisitions to avoid deadlock (never nest positions inside capital).
    mode = position["position_details"].get("mode", "paper")
    if mode == "paper":
        try:
            # Step 1: snapshot closed positions under positions lock
            with state["locks"]["positions"]:
                all_closed = [p for p in state["positions"]["positions"]
                              if p["position_details"]["status"] in ("CLOSED", "FAILED")]
            total_gross   = sum(p["position_stats"].get("final_pnl", 0)         for p in all_closed)
            total_charges = sum(p["position_stats"].get("charges_simulated", 0) for p in all_closed)
            total_net     = sum(p["position_stats"].get("final_pnl_realistic",
                                p["position_stats"].get("final_pnl", 0))         for p in all_closed)
            n_wins   = sum(1 for p in all_closed if p["position_details"].get("outcome") == "WIN")
            n_losses = sum(1 for p in all_closed if p["position_details"].get("outcome") == "LOSS")

            # Step 2: write to capital under capital lock
            with state["locks"]["capital"]:
                pc = state["capital"].get("paper", {})
                starting = pc.get("starting_capital", 0.0)
                pc["total_pnl"]       = round(total_gross,   2)
                pc["total_charges"]   = round(total_charges, 2)
                pc["total_pnl_net"]   = round(total_net,     2)
                pc["current_capital"] = round(starting + total_net, 2)
                pc["trades_count"]    = len(all_closed)
                pc["wins"]            = n_wins
                pc["losses"]          = n_losses
        except Exception:
            pass
