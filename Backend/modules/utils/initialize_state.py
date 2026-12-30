"""
initialize_state — SSOT factory: creates the runtime state dictionary.

Flow:
  1. initialize_state: builds full state dict with all sections and runtime objects.
  2. create_position_template: returns a blank position dict for position_evaluation.

Functions:
  initialize_state          — creates full SSOT dict (config, system, market_data,
                              strategy, signals, positions, snapshot_flags,
                              snapshot_queues, locks).
  create_positions_stats_template — returns a fresh default positions.stats dict.
  create_position_template  — returns blank position dict with categorical schema.
  start_session             — sets is_running=True and records session start time.

Position schema (categorical):
  position_details   — mode, status, category, direction, outcome, worker_id, timestamps.
  instrument_details — symbol, option_type, strike, tokens, lot_size, lots, quantity.
  entry_details      — signal/order/fill data for entry leg.
  exit_details       — trigger/order/fill data for exit leg.
  position_stats     — risk levels, live PnL (theoretical + realistic), OHLC, broker PnL.
  advanced_details   — overtake evidence, direction evidence, filter results, latency, API responses.

Notes:
  - Called once at startup before any threads start.
  - Locks (RLock) and queues (Queue) are runtime-only — never persisted to disk.
  - JSON values come from config files loaded separately by config_loader.
  - pre_settlement_option_premiums and pre_settlement_leaderboard are populated at 09:10 AM
    by snapshots/pre_market_settlement.py for direction_prediction mode 2 (post_settlement_bias)
    and for entry_filters change_pct_threshold auto_premarket mode.
  - All positions live in one unified list state["positions"]["positions"].
    Filter by position_details.status: ACTIVE | CLOSED | FAILED.
"""

import queue
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Dict, Any

_IST = ZoneInfo("Asia/Kolkata")


def create_positions_stats_template() -> Dict[str, Any]:
    # Returns a fresh positions.stats schema used everywhere in runtime resets / restores.
    return {
        "total_entries_attempted":  0,
        "total_entries_confirmed":  0,
        "total_entries_rejected":   0,
        "total_exits_attempted":    0,
        "total_exits_confirmed":    0,
        "total_exits_failed":       0,
        "avg_holding_time_seconds": 0.0,
        "win_rate":                 0.0,
        "avg_win_pct":              0.0,
        "avg_loss_pct":             0.0,
        "largest_win":              0.0,
        "largest_loss":             0.0,
        "consecutive_wins":         0,
        "consecutive_losses":       0,
    }


def initialize_state() -> Dict[str, Any]:
    # Creates and returns the Single Source of Truth state dictionary.

    state = {
        "config": {},

        "system": {
            "app_id":             f"NiftyLeaderboard_{int(time.time())}",
            "session_date":       datetime.now(_IST).strftime("%Y-%m-%d"),
            "session_started_at": 0.0,
            "is_running":         False,
            # trading_active: controls whether new signals are accepted.
            # False = infrastructure stays up but no new entries (pause mode).
            # Controlled by schedule_service and by POST /control/start|stop.
            # is_running=False triggers full graceful shutdown (SIGTERM / /control/shutdown).
            "trading_active":     True,
            "manual_pause":       False,
            "market_status":      "CLOSED",
            "scheduler_phase":              "N/A",
            "preflight_result":            None,
            "explicit_shutdown_requested": False,

            "heartbeats": {
                "websocket_io":        0.0,
                "websocket_processor": 0.0,
                "leaderboard":         0.0,
                "option_flow":         0.0,
                "signal_generator":    0.0,
                "position_workers":    0.0,
                "snapshot_service":    0.0,
                "broker_sync":         0.0,
                "background":          0.0,
                "schedule":            0.0
            },

            "metrics": {
                "total_signals_generated": 0,
                "total_trades_executed":   0,
                "total_api_calls":         0,
                "total_api_errors":        0,
                "avg_api_latency_ms":      0.0
            },

            "risk_state": {
                "daily_pnl":          0.0,
                "daily_trades_count": 0,
                "consecutive_wins":   0,
                "consecutive_losses": 0,
                "is_halted":          False,
                "halt_reason":        None
            },

            # Populated by utils/market_calendar.py after authentication.
            # Stable for the calendar day — fetched once at startup.
            "market_day": {
                "is_trading_day": True,
                "reason":         "UNKNOWN",
                "open_time":      "09:15:00",
                "close_time":     "15:30:00",
                "holiday_name":   None,
                "api_used":       False,
                "fetched_at":     0.0,
            }
        },

        "market_data": {
            "_raw_feeds": {},
            "stocks":     {},
            "options":    {},

            "nifty_index": {
                "ltp":        0.0,
                "prev_close": 0.0,
                "open":       0.0,
                "high":       0.0,
                "low":        0.0,
                "change_pct": 0.0
            },

            "leaderboard": {
                "top_gainers":  [],
                "top_losers":   [],
                "most_active":  [],
                "last_updated": 0.0,
                "history":      []
            },

            # Option order-flow analytics (data_management/option_flow.py):
            # per-symbol ND/DV/DA/FR rows + FR leaderboard + volume overtakes.
            "option_flow": {
                "rows":             {},
                "bullish_ranking":  [],
                "bearish_ranking":  [],
                "overtake_history": [],
                "last_updated":     0.0
            },

            # Populated at 09:10 AM by snapshots/pre_market_settlement.py
            "pre_settlement_option_premiums": {},  # {symbol: {"CE": {strike: ltp}, "PE": {strike: ltp}}}
            "pre_settlement_leaderboard":     {}   # {"top_gainer_pct": float, "top_loser_pct": float}
        },

        "strategy": {
            "evaluation_queue": [],

            "market_metrics": {
                "symbol_metrics": {}
            },

            "state": {
                "market_open_bootstrap_done": False,
                "overtake_churn_tracker": {
                    "last_by_category": {},
                    "last_pair_ts":     {},
                    "last_symbol_ts":   {}
                }
            }
        },

        "signals": {
            # signal_queue is a runtime object — not JSON-serializable.
            # signal_generator puts() signals here; position_evaluation workers block on get().
            "signal_queue": queue.Queue(),
            "summary_rows": [],

            "stats": {
                "total_generated": 0,
                "total_rejected":  0
            }
        },

        "capital": {
            "equity": {
                "available_margin": 0.0,
                "used_margin":      0.0,
                "payin_amount":     0.0,
                "span_margin":      0.0,
                "adhoc_margin":     0.0,
                "notional_cash":    0.0,
                "exposure_margin":  0.0
            },
            "commodity": {
                "available_margin": 0.0,
                "used_margin":      0.0
            },
            # Paper trading virtual wallet.
            # starting_capital is seeded from config at startup (main.py or background_service).
            # current_capital = starting_capital + total_pnl_realistic (net of charges).
            "paper": {
                "starting_capital": 500000.0,  # overwritten from config after load
                "current_capital":  500000.0,
                "total_pnl":        0.0,   # gross PnL (before charges)
                "total_charges":    0.0,   # cumulative simulated charges
                "total_pnl_net":    0.0,   # net PnL after charges
                "trades_count":     0,
                "wins":             0,
                "losses":           0
            },
            "last_updated": 0.0
        },

        "positions": {
            # Unified position list — all positions regardless of status.
            # Filter by position_details.status: "ACTIVE" | "CLOSED" | "FAILED"
            "positions": [],

            # Runtime-only queue used on same-day restore so ACTIVE positions are
            # immediately reattached to a monitoring worker before new signals.
            "resume_queue": queue.Queue(),

            # Monotonic counter — incremented on every position mutation (add, status change, PnL update).
            # Frontend compares this to skip unnecessary full-list fetches.
            "version": 0,

            "pnl": {
                "realized":   0.0,
                "unrealized": 0.0,
                "total":      0.0
            },

            "stats": create_positions_stats_template(),

            "api_state": {
                "last_request_second":           0,
                "order_requests_this_second":    0,
                "position_requests_this_second": 0,
                "last_position_sync":            0.0,
                "last_order_place":              0.0
            }
        },

        "snapshot_flags": {
            "pre_market_settlement_09_10": {
                "enabled":   True,
                "triggered": False,
                "timestamp": None
            },
            "market_open_09_15": {
                "enabled":   True,
                "triggered": False,
                "timestamp": None
            },
            "eod_15_30": {
                "enabled":   True,
                "triggered": False,
                "timestamp": None
            }
        },

        "snapshot_queues": {
            "positions_closed_pending": []
        },

        "locks": {
            "config":      threading.RLock(),
            "system":      threading.RLock(),
            "market_data": threading.RLock(),
            "strategy":    threading.RLock(),
            "signals":     threading.RLock(),
            "positions":   threading.RLock(),
            "capital":     threading.RLock()
        }
    }

    return state


def start_session(state: Dict[str, Any]) -> None:
    # Sets is_running and records session start time. Called once after all init is complete.
    state["system"]["is_running"]         = True
    state["system"]["session_started_at"] = time.time()


def create_position_template() -> Dict[str, Any]:
    """
    Returns a blank position dict with categorical schema.
    Called by position_evaluation (via order_management) when building a new position.

    Schema categories:
      position_details   — identity, mode, status, category, direction, outcome.
      instrument_details — underlying symbol, option type, strike, tokens, sizing.
      entry_details      — signal context + order placement + fill confirmation.
      exit_details       — exit trigger + order placement + fill confirmation.
      position_stats     — risk levels, live tracking, PnL (theoretical + realistic), OHLC.
      advanced_details   — evidence, filter results, latency milestones, API responses.
    """
    return {

        # ─── Position Details ─────────────────────────────────────────────────
        "position_details": {
            "id":               "",       # unique position ID (POS_{ms}_{symbol})
            "signal_id":        "",       # signal that triggered this position
            "mode":             "paper",  # "paper" | "live"
            "status":           "ACTIVE", # "ACTIVE" | "CLOSED" | "FAILED"
            "category":         "",       # "GAINER" | "LOSER"
            "direction":        "",       # "BULLISH" | "BEARISH" | "NEUTRAL"
            "outcome":          None,     # "WIN" | "LOSS" | "BREAKEVEN" — set on close
            "worker_id":        0,        # which PositionEval thread handled this
            "created_at_epoch": 0.0,
            "created_at_ist":   "",
            "closed_at_epoch":  0.0,
            "closed_at_ist":    ""
        },

        # ─── Instrument Details ───────────────────────────────────────────────
        "instrument_details": {
            "symbol":           "",   # Nifty 50 underlying (e.g. "RELIANCE")
            "option_type":      "",   # "CE" | "PE"
            "strike":           0,    # strike price
            "instrument_token": "",   # broker token e.g. "NSE_FO|52618"
            "instrument_key":   "",   # websocket key for ring buffer lookup
            "trading_symbol":   "",   # e.g. "RELIANCE24JAN1400CE"
            "lot_size":         0,    # contracts per lot (from option data)
            "lots":             1,    # position_size_lots from config
            "quantity":         0     # lots × lot_size = total contracts
        },

        # ─── Entry Details ────────────────────────────────────────────────────
        "entry_details": {
            "signal_price":          0.0,     # option LTP at signal creation
            "signal_time_epoch":     0.0,
            "signal_time_ist":       "",
            "spot_price":            0.0,     # underlying LTP at entry time

            "order_id":              None,    # broker order ID (None for paper)
            "order_type":            "LIMIT",
            "order_price":           0.0,     # limit price placed
            "order_placed":          False,
            "order_time_epoch":      0.0,
            "order_time_ist":        "",

            "filled_price":          0.0,     # actual fill price
            "filled_quantity":       0,
            "fill_time_epoch":       0.0,
            "fill_time_ist":         "",

            "status":                "PENDING",  # "PENDING"|"PLACED"|"FILLED"|"REJECTED"|"TIMEOUT"
            "broker_confirmed":      False,
            "rejection_reason":      None,
            "confirmation_attempts": 0,
            "confirmation_timeout":  False
        },

        # ─── Exit Details ─────────────────────────────────────────────────────
        "exit_details": {
            "trigger":               None,    # "STOP_LOSS"|"TARGET"|"TRAILING_TARGET"|"TRAILING_SL"|"TIME_EXIT"|"EOD_SQUAREOFF"|"MANUAL"|"DYNAMIC"
            "trigger_time_epoch":    0.0,
            "trigger_time_ist":      "",
            "trigger_price":         0.0,     # option LTP when trigger fired

            "order_id":              None,    # broker order ID (None for paper)
            "order_type":            "LIMIT",
            "order_price":           0.0,     # limit price placed
            "order_placed":          False,
            "order_time_epoch":      0.0,
            "order_time_ist":        "",

            "filled_price":          0.0,
            "filled_quantity":       0,
            "fill_time_epoch":       0.0,
            "fill_time_ist":         "",

            "status":                None,    # "PENDING"|"PLACED"|"FILLED"|"FAILED"|"TIMEOUT"
            "rejection_reason":      None,
            "confirmation_attempts": 0,
            "confirmation_timeout":  False,
            "broker_confirmed":      False,
            "retry_count":           0,
            "manual_source":         None,    # "gui_single"|"gui_bulk"|"broker_sync"|None
            "manual_already_closed": False    # True when broker already closed externally
        },

        # ─── Position Stats ───────────────────────────────────────────────────
        "position_stats": {
            # Risk levels — set at entry, TSL updated dynamically during monitoring
            "stop_loss_price":    0.0,
            "target_price":       0.0,
            "trailing_sl_active":     False,
            "trailing_sl_level":      0.0,
            "trailing_sl_peak":       0.0,   # highest LTP seen since TSL armed
            "trailing_target_active": False,
            "trailing_target_level":  0.0,
            "trailing_target_peak":   0.0,   # highest LTP seen since trailing target armed

            # Live price tracking (updated every monitor tick)
            "current_ltp":        0.0,
            "current_spot":       0.0,
            "peak_price":         0.0,   # highest option LTP seen since entry
            "lowest_price":       0.0,   # lowest option LTP seen since entry

            # PnL — theoretical (LTP-based, before charges)
            "pnl":                0.0,   # ₹ theoretical unrealized
            "pnl_pct":            0.0,   # % theoretical unrealized

            # PnL — realistic (paper: after simulated charges; live: from broker positions API)
            "pnl_realistic":      0.0,

            # Final PnL (set on close)
            "final_pnl":          0.0,
            "final_pnl_pct":      0.0,
            "final_pnl_realistic": 0.0,
            "charges_simulated":  0.0,   # total simulated charges (paper) or 0 (live uses broker PnL)

            # Holding duration
            "holding_time_seconds": 0.0,

            # OHLC of option premium during hold period
            "holding_ohlc": {
                "open":  0.0, "open_time_epoch":  0.0, "open_time_ist":  "",
                "high":  0.0, "high_time_epoch":  0.0, "high_time_ist":  "",
                "low":   0.0, "low_time_epoch":   0.0, "low_time_ist":   "",
                "close": 0.0, "close_time_epoch": 0.0, "close_time_ist": ""
            },

            # Monitoring stats
            "price_updates_count": 0,
            "max_favorable_move":  0.0,  # best pnl_pct seen during hold
            "max_adverse_move":    0.0,  # worst pnl_pct seen during hold

            # Broker API PnL (live mode only — updated by background_service 1s poll)
            "broker_pnl":          0.0,
            "broker_unrealised":   0.0,
            "broker_realised":     0.0,
            "broker_last_price":   0.0
        },

        # ─── Advanced Details ─────────────────────────────────────────────────
        "advanced_details": {
            # Signal evidence — captured at entry for audit trail
            "overtake_event":    {},   # raw overtake dict from overtake_tracker
            "option_snapshot":   {},   # full option data dict at signal time

            # Direction prediction evidence
            "direction_mode":         "",   # which mode was active
            "direction_raw":          "",   # raw prediction before smoothing
            "direction_bias_history": [],   # last N bias readings

            # Entry filter decisions (key: filter_name, value: "PASS"|"FAIL:reason")
            "filter_results": {},

            # Latency milestones (epoch + IST string at each key event)
            "latency": {
                "overtake_detect_epoch":        0.0, "overtake_detect_ist":         "",
                "signal_create_epoch":          0.0, "signal_create_ist":           "",
                "order_place_start_epoch":      0.0, "order_place_start_ist":       "",
                "order_place_end_epoch":        0.0, "order_place_end_ist":         "",
                "entry_fill_epoch":             0.0, "entry_fill_ist":              "",
                "exit_trigger_epoch":           0.0, "exit_trigger_ist":            "",
                "exit_order_place_start_epoch": 0.0, "exit_order_place_start_ist":  "",
                "exit_order_place_end_epoch":   0.0, "exit_order_place_end_ist":    "",
                "exit_fill_epoch":              0.0, "exit_fill_ist":               "",

                # Derived durations (ms) — computed at cleanup
                "signal_to_order_ms":           0.0,
                "order_api_ms":                 0.0,
                "signal_to_fill_ms":            0.0,
                "trigger_to_exit_order_ms":     0.0,
                "exit_order_api_ms":            0.0,
                "trigger_to_exit_fill_ms":      0.0,
                "total_holding_ms":             0.0
            },

            # Raw broker API responses
            "entry_api_response":       {},
            "exit_api_response":        {},

            # Matching broker position at close time (for live reconciliation)
            "broker_position_data":     {},

            # Strategy config snapshot at time of entry (for post-analysis)
            "strategy_config_snapshot": {}
        }
    }
