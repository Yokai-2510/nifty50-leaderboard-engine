"""
strategy_service — thread orchestrator for the strategy pipeline.

Flow:
  1. Starts Leaderboard thread      → rank_stocks (ranks Nifty 50 each cycle).
  2. Starts SignalGenerator thread  → generate_signals (consumes evaluation_queue, emits signals).
  3. Starts N × PositionEvaluation threads → evaluate_position (one per max_positions slot).
  4. Optionally starts BrokerSync thread → poll_broker_orders (when manual_detection_enabled).

Functions:
  start_strategy_service      — starts all threads; returns bool.
  stop_strategy_service       — sets is_running=False.
  get_strategy_status         — returns read-only snapshot of leaderboard/signals/positions.

Notes:
  - N = strategy_configs["positions"]["max_positions"]; each worker shares the signal queue.
  - No business logic here — each module owns its loop, error handling, and state writes.
  - get_strategy_status is called by the main monitor loop (read-only, minimal locking).
"""

import threading
import time
from typing import Dict, Any
from loguru import logger

from data_management import leaderboard, option_flow
from strategy        import signal_generator, position_evaluation

_log = logger.bind(module="SYS")


def start_strategy_service(state: Dict[str, Any]) -> bool:
    # Leaderboard thread (data_management — pure ranking)
    threading.Thread(target=leaderboard.rank_stocks,name="Leaderboard",args=(state,),daemon=True).start()

    # Option-flow analytics thread (data_management — ND/DV/DA/FR + volume overtakes)
    threading.Thread(target=option_flow.track_option_flow,name="OptionFlow",args=(state,),daemon=True).start()

    # Signal generator thread
    threading.Thread(target=signal_generator.generate_signals,name="SignalGenerator",args=(state,),daemon=True).start()

    # Per-position evaluation threads (one per max_positions slot)
    max_positions = state["config"]["strategy"]["positions"]["max_positions"]
    for i in range(max_positions):
        threading.Thread(target=position_evaluation.evaluate_position,name=f"PositionEval-{i}",args=(state, i),daemon=True).start()

    # Note: manual close detection handled by LivePositions thread in background_service (live mode).

    time.sleep(0.2)
    trading_mode_cfg = state["config"]["strategy"]["trading_mode"]
    mode_label = trading_mode_cfg.get("mode", "paper").upper()
    _log.info(f"Strategy started — Leaderboard + SignalGen + {max_positions}x PosEval | Mode: {mode_label}")
    return True


def stop_strategy_service(state: Dict[str, Any]) -> None:
    state["system"]["is_running"] = False
    time.sleep(2)


def get_strategy_status(state: Dict[str, Any]) -> Dict[str, Any]:
    # Read-only snapshot of key strategy state for periodic status display in main.
    with state["locks"]["market_data"]:
        lb         = state["market_data"]["leaderboard"]
        top_gainer = lb["top_gainers"][0] if lb.get("top_gainers") else None
        top_loser  = lb["top_losers"][0]  if lb.get("top_losers")  else None

    with state["locks"]["signals"]:
        total_generated = state["signals"]["stats"]["total_generated"]
        queue_size      = state["signals"]["signal_queue"].qsize()

    with state["locks"]["positions"]:
        all_positions    = state["positions"]["positions"]
        active_count     = sum(1 for p in all_positions if p["position_details"]["status"] == "ACTIVE")
        closed_count     = sum(1 for p in all_positions if p["position_details"]["status"] == "CLOSED")
        failed_count     = sum(1 for p in all_positions if p["position_details"]["status"] == "FAILED")
        pnl              = state["positions"]["pnl"].copy()

    return {
        "leaderboard": {
            "top_gainer": top_gainer,
            "top_loser":  top_loser
        },
        "signals": {
            "queue_pending": queue_size,
            "generated":     total_generated
        },
        "positions": {
            "active":  active_count,
            "closed":  closed_count,
            "failed":  failed_count,
            "pnl":     pnl
        }
    }
