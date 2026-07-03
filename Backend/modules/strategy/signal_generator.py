"""
signal_generator — converts leaderboard overtakes into actionable signals.

Flow:
  1. generate_signals loop: update direction metrics → try bootstrap → process overtake queue.
  2. Bootstrap (once): at/after market open, evaluate top_gainers[0] and top_losers[0].
  3. Overtake queue: drain all PENDING items, evaluate each via entry_filters, emit signals.
  4. Accepted signals go to state["signals"]["signal_queue"] for position_evaluation workers.
  5. Both accepted and rejected signals are appended to signals_summary.csv.

Functions:
  generate_signals            — thread entry point; drives evaluation each cycle.
  _try_bootstrap              — fires once at/after market open to seed initial positions.
  _process_overtake_queue     — drains PENDING evaluation_queue items; emits valid signals.
  _build_signal               — constructs the full signal dict from decision + overtake context.
  _emit_signal                — puts signal on queue; increments total_generated counter.
  _write_signal_csv           — appends accepted signal row to signals_summary.csv.
  _write_rejected_csv         — appends rejected signal row to signals_summary.csv.
  _cleanup_evaluation_queue   — removes PROCESSED/REJECTED items every 10s.

Notes:
  - Active position gate lives in position_evaluation — signal_generator stays unaware of positions.
  - bootstrap_done flag in state["strategy"]["state"]["market_open_bootstrap_done"].
  - Direction metrics updated each cycle by direction_prediction.update_direction_metrics.
"""

import time
import csv
from pathlib import Path
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Optional

_IST = ZoneInfo("Asia/Kolkata")

from loguru import logger as _logger

from strategy.entry_filters        import evaluate_entry, evaluate_bootstrap_entry
from strategy.direction_prediction import update_direction_metrics
from strategy.strategy_utils        import entry_data_is_valid
from utils.utilities               import is_market_active

_log = _logger.bind(module="SIGNAL")


def generate_signals(state: dict) -> None:
    # Thread entry point. Processes overtake queue and emits signals each cycle.
    update_interval = state["config"]["strategy"]["leaderboard"].get("update_interval_ms", 50) / 1000.0
    last_cleanup    = time.time()

    while state["system"]["is_running"]:
        try:
            state["system"]["heartbeats"]["signal_generator"] = time.time()

            if state["system"].get("trading_active", True) and _is_market_open(state):
                update_direction_metrics(state)
                _try_bootstrap(state)
                _process_overtake_queue(state)

            if time.time() - last_cleanup >= 10.0:
                _cleanup_evaluation_queue(state)
                last_cleanup = time.time()

            time.sleep(update_interval)

        except Exception as e:
            _log.opt(exception=True).error(f"SIGNAL_GEN ERROR: {e}")
            time.sleep(1)


# ---------------------------------------------------------------------------
# Market hours gate
# ---------------------------------------------------------------------------

def _is_market_open(state: dict) -> bool:
    # Single source of truth for day + time guards.
    return is_market_active(state)


# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------

def _tick_is_fresh(ltt_value, since_epoch: float) -> bool:
    # True if the instrument's last-trade-time is at/after market open, i.e. a
    # real post-open tick has arrived. Guards against entering on a stale
    # pre-open / post-settlement LTP (which would record a wrong entry price).
    try:
        ltt = float(ltt_value)
    except (TypeError, ValueError):
        return False
    if ltt <= 0:
        return False
    if ltt > 1e12:          # epoch milliseconds -> seconds
        ltt /= 1000.0
    return ltt >= since_epoch


def _try_bootstrap(state: dict) -> None:
    # Fires once at market open (9:15) to enter the top gainer and top loser.
    # Only allowed within the first 60 seconds after market open — prevents
    # re-firing on mid-day service restarts.
    if state["strategy"]["state"].get("market_open_bootstrap_done", False):
        return

    bootstrap_cfg = state["config"]["strategy"]["entry_filters"].get("bootstrap_orders", {})
    if not bootstrap_cfg.get("enabled", False):
        state["strategy"]["state"]["market_open_bootstrap_done"] = True
        return

    # Time guard: only fire within 60 seconds of market open (default 09:15:00)
    now_ist = datetime.now(_IST)
    market_open_str = state.get("config", {}).get("market", {}).get("market_open", "09:15:00")
    try:
        h, m, s = (int(x) for x in market_open_str.split(":"))
        market_open_time = now_ist.replace(hour=h, minute=m, second=s, microsecond=0)
    except Exception:
        market_open_time = now_ist.replace(hour=9, minute=15, second=0, microsecond=0)
    seconds_since_open = (now_ist - market_open_time).total_seconds()
    if seconds_since_open < 0 or seconds_since_open > 60:
        _log.info(f"BOOTSTRAP skipped: {seconds_since_open:.0f}s from market open (only allowed within 60s)")
        state["strategy"]["state"]["market_open_bootstrap_done"] = True
        return

    if bootstrap_cfg.get("wait_for_first_tick", True):
        with state["locks"]["market_data"]:
            if state["market_data"]["leaderboard"].get("last_updated", 0.0) == 0.0:
                return

    with state["locks"]["market_data"]:
        gainers = state["market_data"]["leaderboard"].get("top_gainers", [])
        losers  = state["market_data"]["leaderboard"].get("top_losers",  [])

    if not gainers or not losers:
        return

    detect_epoch = time.time()
    snapshots_path = state["config"]["paths"]["snapshots"]
    market_open_epoch = market_open_time.timestamp()
    entered = state["strategy"]["state"].setdefault("bootstrap_entered", [])

    for entry_data, category in [(gainers[0], "GAINER"), (losers[0], "LOSER")]:
        if category in entered:
            continue
        symbol = entry_data["symbol"]

        # Gate 1: the underlying stock must have a live post-open tick, so the
        # ATM/spot used for selection is real (not the pre-open value).
        with state["locks"]["market_data"]:
            stock_ltt = state["market_data"]["stocks"].get(symbol, {}).get("ltt", 0)
        if not _tick_is_fresh(stock_ltt, market_open_epoch):
            continue  # no live stock tick yet — retry next cycle (within 60s window)

        decision = evaluate_bootstrap_entry(state, symbol, category)

        change_pct = entry_data.get("change_pct", 0.0)
        dir_mode   = state["config"]["strategy"]["direction_prediction"].get("mode", "basic")
        bias_data  = {
            "direction": decision.direction,
            "mode":      dir_mode,
            "change_pct": change_pct,
            "strength":   abs(change_pct),
            "bias_calculation": decision.bias_details,
        }

        if decision.passed:
            # Gate 2: the selected option must have a fresh, sane live quote,
            # else entry would record a stale pre-open / settlement print.
            guard_cfg = state["config"]["strategy"].get("entry_filters", {}).get("stale_tick_guard", {})
            with state["locks"]["market_data"]:
                feed_ts  = state["market_data"].get("_feed_ts", 0)
                stock_md = dict(state["market_data"]["stocks"].get(symbol, {}))
            ok, reason, _ = entry_data_is_valid(decision.option, stock_md, feed_ts, guard_cfg)
            if not ok:
                continue  # wait for a fresh, valid tick — retry next cycle (60s window)

            signal = _build_signal(symbol, category, decision, {}, detect_epoch,
                                   is_bootstrap=True, bias_data=bias_data)
            _emit_signal(state, signal)
            # Persist to signals_summary.csv so bootstrap (market-open) signals
            # show up in the Reports → Signals Log, same as overtake signals.
            _write_signal_csv(state, signal, snapshots_path)
            entered.append(category)
            _log.info(f"BOOTSTRAP {symbol} ({category}) → {decision.option_type} "
                      f"@ {signal['entry_price']} (first live tick confirmed)")
        else:
            _write_rejected_csv(state, symbol, category, {}, decision.reject_reason, snapshots_path)
            entered.append(category)
            _log.info(f"BOOTSTRAP {symbol} ({category}) rejected: {decision.reject_reason}")

    # Only finish once both sides are handled; otherwise keep retrying each cycle
    # until their first live ticks arrive (the 60s window guard above caps this).
    if len(entered) >= 2:
        state["strategy"]["state"]["market_open_bootstrap_done"] = True


# ---------------------------------------------------------------------------
# Overtake queue processing
# ---------------------------------------------------------------------------

def _process_overtake_queue(state: dict) -> None:
    # Drains all PENDING overtake events and creates signals for valid ones.
    # Gate: if leaderboard is disabled, skip overtake trading (bootstrap-only mode).
    if not state["config"]["strategy"]["leaderboard"].get("enabled", True):
        return

    with state["locks"]["strategy"]:
        pending = [item for item in state["strategy"]["evaluation_queue"]
                   if item["status"] == "PENDING"]

    if not pending:
        return

    snapshots_path = state["config"]["paths"]["snapshots"]

    for item in pending:
        overtake     = item["overtake"]
        symbol       = overtake["symbol"]
        category     = overtake["category"]
        detect_epoch = overtake.get("timestamp", time.time())

        change_pct = overtake.get("change_pct", 0.0)
        decision   = evaluate_entry(state, symbol, category, overtake)
        dir_mode   = state["config"]["strategy"]["direction_prediction"].get("mode", "basic")
        bias_data  = {
            "direction": decision.direction,
            "mode":      dir_mode,
            "change_pct": change_pct,
            "strength":   abs(change_pct),
            "bias_calculation": decision.bias_details,
        }

        if decision.passed:
            guard_cfg = state["config"]["strategy"].get("entry_filters", {}).get("stale_tick_guard", {})
            with state["locks"]["market_data"]:
                feed_ts  = state["market_data"].get("_feed_ts", 0)
                stock_md = dict(state["market_data"]["stocks"].get(symbol, {}))
            ok, reason, _ = entry_data_is_valid(decision.option, stock_md, feed_ts, guard_cfg)
            if not ok:
                with state["locks"]["strategy"]:
                    item["status"]        = "REJECTED"
                    item["reject_reason"] = f"STALE_TICK:{reason}"
                _write_rejected_csv(state, symbol, category, overtake, f"STALE_TICK:{reason}", snapshots_path)
                _log.info(f"SIGNAL {symbol} ({category}) blocked: stale/invalid tick ({reason})")
                continue
            signal = _build_signal(symbol, category, decision, overtake, detect_epoch,
                                   is_bootstrap=False, bias_data=bias_data)
            _emit_signal(state, signal)
            with state["locks"]["strategy"]:
                item["status"] = "PROCESSED"
            _write_signal_csv(state, signal, snapshots_path)
            _log.info(f"SIGNAL {symbol} ({category}) → {decision.option_type}")
        else:
            with state["locks"]["strategy"]:
                item["status"]        = "REJECTED"
                item["reject_reason"] = decision.reject_reason
            with state["locks"]["signals"]:
                state["signals"]["stats"]["total_rejected"] += 1
            _write_rejected_csv(state, symbol, category, overtake, decision.reject_reason, snapshots_path)
            _log.debug(f"SIGNAL {symbol} ({category}) rejected: {decision.reject_reason}")


# ---------------------------------------------------------------------------
# Signal construction
# ---------------------------------------------------------------------------

def _build_signal(
    symbol:       str,
    category:     str,
    decision,           # EntryDecision
    overtake:     dict,
    detect_epoch: float,
    is_bootstrap: bool,
    bias_data:    dict = None
) -> dict:
    current_time = time.time()
    signal_id    = f"SIG_{int(current_time * 1000)}_{symbol}"
    option       = decision.option
    ltp          = option.get("ltpc", {}).get("ltp", 0.0)

    return {
        "signal_id":             signal_id,
        "timestamp":             current_time,
        "timestamp_ist":         datetime.fromtimestamp(current_time, tz=_IST).isoformat(timespec="milliseconds"),
        "overtake_detect_epoch": detect_epoch,
        "status":                "PENDING",
        "symbol":                symbol,
        "category":              category,
        "option_type":           decision.option_type,
        "strike":                decision.strike,
        "instrument_key":        option.get("instrument_key", ""),
        "instrument_token":      option.get("instrument_token", ""),
        "trading_symbol":        option.get("trading_symbol", ""),
        "entry_price":           ltp,
        "lot_size":              option.get("lot_size", 1),
        "spot_price":            0.0,   # filled by position_evaluation at entry time
        "bid_at_signal":         option.get("best_bid", {}).get("price", 0.0),
        "ask_at_signal":         option.get("best_ask", {}).get("price", 0.0),
        "is_bootstrap":          is_bootstrap,
        "overtake_data":         overtake,
        "option_snapshot":       option,
        "bias_data":             bias_data if bias_data is not None else {}
    }


def _emit_signal(state: dict, signal: dict) -> None:
    # Puts the signal onto the queue for position_evaluation workers to consume.
    state["signals"]["signal_queue"].put(signal)
    with state["locks"]["signals"]:
        state["signals"]["stats"]["total_generated"] += 1


# ---------------------------------------------------------------------------
# CSV logging
# ---------------------------------------------------------------------------

def _write_signal_csv(state: dict, signal: dict, snapshots_path: str) -> None:
    try:
        filepath = Path(snapshots_path) / "signals_summary.csv"
        exists   = filepath.exists()
        overtake = signal.get("overtake_data", {})

        row = {
            "signal_id":             signal["signal_id"],
            "timestamp_epoch":       signal["timestamp"],
            "timestamp_ist":         signal["timestamp_ist"],
            "overtake_detect_epoch": signal["overtake_detect_epoch"],
            "is_bootstrap":          signal["is_bootstrap"],
            "symbol":                signal["symbol"],
            "category":              signal["category"],
            "option_type":           signal["option_type"],
            "strike":                signal["strike"],
            "entry_price":           signal["entry_price"],
            "bid_at_signal":         signal["bid_at_signal"],
            "ask_at_signal":         signal["ask_at_signal"],
            "lot_size":              signal["lot_size"],
            "old_rank":              overtake.get("old_rank", ""),
            "previous_rank_1":       overtake.get("previous_rank_1", ""),
            "change_pct":            overtake.get("change_pct", ""),
            "overtake_ltp":          overtake.get("ltp", ""),
            "reject_reason":         ""
        }

        sheet_row = _build_sheet_signal_row(status="ACCEPTED", signal=signal, overtake=overtake, base_row=row)
        _append_signal_summary_row(state, sheet_row)

        Path(snapshots_path).mkdir(parents=True, exist_ok=True)
        with open(filepath, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=row.keys())
            if not exists:
                writer.writeheader()
            writer.writerow(row)

    except Exception as e:
        _log.error(f"ERROR writing signal CSV: {e}")


def _write_rejected_csv(
    state:          dict,
    symbol:         str,
    category:       str,
    overtake:       dict,
    reject_reason:  str,
    snapshots_path: str
) -> None:
    try:
        filepath    = Path(snapshots_path) / "signals_summary.csv"
        exists      = filepath.exists()
        now         = time.time()
        option_type = "CE" if category == "GAINER" else "PE"

        row = {
            "signal_id":             f"REJ_{int(now * 1000)}_{symbol}",
            "timestamp_epoch":       now,
            "timestamp_ist":         datetime.fromtimestamp(now, tz=_IST).isoformat(timespec="milliseconds"),
            "overtake_detect_epoch": overtake.get("timestamp", now),
            "is_bootstrap":          False,
            "symbol":                symbol,
            "category":              category,
            "option_type":           option_type,
            "strike":                "",
            "entry_price":           "",
            "bid_at_signal":         "",
            "ask_at_signal":         "",
            "lot_size":              "",
            "old_rank":              overtake.get("old_rank", ""),
            "previous_rank_1":       overtake.get("previous_rank_1", ""),
            "change_pct":            overtake.get("change_pct", ""),
            "overtake_ltp":          overtake.get("ltp", ""),
            "reject_reason":         reject_reason
        }

        sheet_row = _build_sheet_signal_row(status="REJECTED", signal=None, overtake=overtake, base_row=row)
        _append_signal_summary_row(state, sheet_row)

        Path(snapshots_path).mkdir(parents=True, exist_ok=True)
        with open(filepath, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=row.keys())
            if not exists:
                writer.writeheader()
            writer.writerow(row)

    except Exception as e:
        _log.error(f"ERROR writing rejected CSV: {e}")


def _append_signal_summary_row(state: dict, row: dict) -> None:
    # Keeps in-memory signal summary rows for live sync.
    retention = 5000

    with state["locks"]["signals"]:
        rows = state["signals"].setdefault("summary_rows", [])
        rows.append(row.copy())
        if len(rows) > retention:
            state["signals"]["summary_rows"] = rows[-retention:]


def _build_sheet_signal_row(
    base_row: dict,
    status:   str,
    signal:   Optional[dict],
    overtake: Optional[dict],
) -> dict:
    sig  = signal or {}
    ovt  = overtake or {}
    bias = sig.get("bias_data", {})

    row = base_row.copy()
    row.update({
        "status":                   status,
        "instrument_key":           sig.get("instrument_key", ""),
        "instrument_token":         sig.get("instrument_token", ""),
        "trading_symbol":           sig.get("trading_symbol", ""),
        "spot_price":               sig.get("spot_price", ""),
        "bias_direction":           bias.get("direction", ""),
        "bias_strength":            bias.get("strength", ""),
        "bias_change_pct":          bias.get("change_pct", ""),
        "overtake_change_pct":      ovt.get("change_pct", ""),
        "overtake_timestamp_epoch": ovt.get("timestamp", ""),
    })
    return row


# ---------------------------------------------------------------------------
# Cleanup
# ---------------------------------------------------------------------------

def _cleanup_evaluation_queue(state: dict) -> None:
    # Removes processed and rejected items from the evaluation queue.
    with state["locks"]["strategy"]:
        state["strategy"]["evaluation_queue"] = [
            item for item in state["strategy"]["evaluation_queue"]
            if item["status"] == "PENDING"
        ]


