"""
order_management — entry and exit order lifecycle for a single position.

Handles all broker interactions for placing and confirming orders. Two explicit modes:
  paper  — no broker calls; fill simulated instantly at limit price; charges simulated.
  live   — real broker order placed; broker polled for fill confirmation.

Functions:
  place_entry_order  — builds position dict, places/simulates entry; appends to unified list.
  place_exit_order   — places/simulates exit SELL; returns True on success.
  confirm_entry      — polls broker until entry fill confirmed or times out (live only).
  confirm_exit       — polls broker for exit fill; retries on rejection (live only).

Mode detection:
  mode = state["config"]["strategy"]["trading_mode"]["mode"]
  paper: place_actual_orders=False
  live:  place_actual_orders=True, require_broker_confirmation=True

Notes:
  - All position key paths use categorical schema (position_details, instrument_details, etc.).
  - Entry limit = ask + slippage_buffer_pct → fills as fast as a market order.
  - Exit limit  = bid - slippage_buffer_pct → competitive, near-instant sell.
  - Rate limiting checked before every live order via brokers.upstox.rate_limiter.
  - Paper charges are simulated via strategy_utils.calculate_paper_charges.
"""

import time
from datetime import datetime
from typing import Optional

from loguru import logger as _logger

from brokers.upstox.orders       import place_order, get_order_status, save_api_log
from brokers.upstox.rate_limiter import check_rate_limit
from strategy.strategy_utils     import (
    calculate_entry_limit_price,
    calculate_exit_limit_price,
    calculate_paper_charges,
    epoch_to_ist,
)
from utils.initialize_state      import create_positions_stats_template

_log = _logger.bind(module="POSITION_WORKER")


# ---------------------------------------------------------------------------
# Entry
# ---------------------------------------------------------------------------

def place_entry_order(state: dict, signal: dict, worker_id: int) -> Optional[dict]:
    """
    Places the entry order (or simulates it in paper mode).
    Builds the position dict, executes order logic, appends to unified positions list.
    Returns the populated position dict on success, None on failure.
    """
    # Per-strategy sizing + order placement + trading mode (falls back to the
    # global sections for signals without a strategy_id or pre-migration configs).
    from strategy import strategy_registry as registry
    strategy_id      = signal.get("strategy_id", "leaderboard_overtake")
    positions_cfg    = registry.positions_cfg_for(state, strategy_id)
    instr_sel_cfg    = registry.instrument_selection_for(state, strategy_id)
    order_cfg        = instr_sel_cfg.get("order_placement") or \
                       state["config"]["strategy"]["instrument_selection"]["order_placement"]
    trading_mode_cfg = registry.trading_mode_for(state, strategy_id)
    api_cfg          = state["config"]["api"]
    headers          = state["config"]["headers"]

    mode             = trading_mode_cfg.get("mode", "paper")
    place_orders     = trading_mode_cfg.get("place_actual_orders", False)
    confirm_required = _live_confirmation_required(trading_mode_cfg, place_orders)

    # Rate limit check before any live order
    if place_orders:
        with state["locks"]["positions"]:
            if not check_rate_limit(state["positions"]["api_state"], api_cfg, "order"):
                _log.warning(f"WORKER-{worker_id} rate limit — skip entry {signal['symbol']}")
                return None

    # Snapshot live option data
    with state["locks"]["market_data"]:
        try:
            option = (state["market_data"]["options"]
                      [signal["symbol"]]
                      [signal["option_type"]]
                      [signal["strike"]])
        except (KeyError, TypeError):
            _log.warning(f"WORKER-{worker_id} {signal['symbol']} option data missing at entry")
            return None

        current_ltp       = option.get("ltpc", {}).get("ltp", 0.0)
        entry_limit_price = calculate_entry_limit_price(order_cfg, option)
        spot_price        = state["market_data"]["stocks"].get(signal["symbol"], {}).get("ltp", 0.0)
        # Top of book captured under the same lock, for the paper fill model.
        entry_bid         = option.get("best_bid", {}).get("price", 0.0)
        entry_ask         = option.get("best_ask", {}).get("price", 0.0)

    if current_ltp <= 0:
        return None

    position    = _create_position(signal, option, entry_limit_price, current_ltp,
                                   spot_price, positions_cfg, mode, worker_id)
    lat         = position["advanced_details"]["latency"]
    order_start = time.time()
    lat["order_place_start_epoch"] = order_start
    lat["order_place_start_ist"]   = epoch_to_ist(order_start)

    # ── Paper mode ────────────────────────────────────────────────────────────
    if not place_orders:
        order_end = time.time()
        lat["order_place_end_epoch"] = order_end
        lat["order_place_end_ist"]   = epoch_to_ist(order_end)
        lat["order_api_ms"]          = 0.0
        lat["signal_to_order_ms"]    = (order_start - signal["timestamp"]) * 1000
        position["advanced_details"]["entry_api_response"] = {}
        paper_fill = _paper_fill_price(order_cfg, "BUY", entry_bid, entry_ask,
                                       current_ltp, entry_limit_price)
        if paper_fill is None:
            # Not marketable at our limit - in live this order would rest
            # unfilled, so no position is opened here either.
            _log.info(f"WORKER-{worker_id} {signal['symbol']} paper entry not "
                      f"marketable (ask {entry_ask} vs limit {entry_limit_price})")
            return None
        _mark_entry_filled(position, paper_fill, signal)
        _apply_paper_charges(position)
        _add_to_positions(state, position)
        _log_entry(position, mode)
        return position

    # ── Live mode ─────────────────────────────────────────────────────────────
    # Fill-FIRST entry: an aggressive marketable LIMIT (ask + buffer, IOC) that
    # crosses the spread. If it still does not fill (fast market, thin top of
    # book), retry up to entry_retry_attempts — each retry RE-READS the book and
    # re-crosses at the CURRENT ask + buffer, because a stale price is the main
    # reason a marketable IOC misses. A hard broker reject (margin/circuit) stops
    # the loop immediately; the FAILED commit happens once, after attempts end.
    instr           = position["instrument_details"]
    entry_validity  = order_cfg.get("entry_validity", "IOC")
    max_entry_tries = 1 + int(order_cfg.get("entry_retry_attempts", 0) or 0)

    confirmed = False
    for attempt in range(max_entry_tries):
        if attempt > 0:
            with state["locks"]["market_data"]:
                try:
                    option = (state["market_data"]["options"]
                              [signal["symbol"]][signal["option_type"]][signal["strike"]])
                except (KeyError, TypeError):
                    break
                entry_limit_price = calculate_entry_limit_price(order_cfg, option)
            if entry_limit_price <= 0:
                break
            position["entry_details"]["order_price"]       = entry_limit_price
            position["entry_details"]["entry_retry_count"] = attempt

        order_result = place_order(
            api_cfg          = api_cfg,
            order_cfg        = order_cfg,
            headers          = headers,
            api_state        = state["positions"]["api_state"],
            instrument_token = instr["instrument_token"],
            quantity         = instr["quantity"],
            price            = entry_limit_price,
            transaction_type = "BUY",
            tag              = position["position_details"]["id"],
            validity         = entry_validity,
        )

        order_end = time.time()
        lat["order_place_end_epoch"] = order_end
        lat["order_place_end_ist"]   = epoch_to_ist(order_end)
        lat["order_api_ms"]          = (order_end - order_start) * 1000
        lat["signal_to_order_ms"]    = (order_start - signal["timestamp"]) * 1000
        position["advanced_details"]["entry_api_response"] = order_result["response"]

        save_api_log(
            api_cfg.get("api_logs_path", state["config"]["paths"]["api_logs"]),
            "order_place_entry", order_result["response"],
            position["position_details"]["id"]
        )

        if not order_result["success"]:
            _log.error(f"ENTRY PLACE FAILED {signal['symbol']} "
                       f"(attempt {attempt + 1}/{max_entry_tries}): {order_result['error']}")
            continue   # transport/placement failure — retry if attempts remain

        position["entry_details"]["order_id"]     = order_result["order_id"]
        position["entry_details"]["order_placed"] = True

        if not confirm_required:
            _mark_entry_filled(position, entry_limit_price, signal)
            position["entry_details"]["broker_confirmed"] = False
            position["position_details"]["status"]        = "ACTIVE"
            confirmed = True
            break

        outcome = confirm_entry(state, position, positions_cfg, api_cfg, headers,
                                worker_id, commit_failure=False)
        if outcome == "filled":
            confirmed = True
            break
        if outcome == "rejected":
            break   # hard broker reject — re-firing would just reject again

    if not confirmed:
        _log.error(f"ENTRY UNFILLED {signal['symbol']} after {max_entry_tries} attempt(s)")
        position["position_details"]["status"] = "FAILED"
        _add_to_positions(state, position)
        with state["locks"]["positions"]:
            stats = _ensure_positions_stats_schema(state)
            stats["total_entries_rejected"] += 1
        return None

    _add_to_positions(state, position)
    _log_entry(position, mode)
    return position


def confirm_entry(
    state:         dict,
    position:      dict,
    positions_cfg: dict,
    api_cfg:       dict,
    headers:       dict,
    worker_id:     int,
    commit_failure: bool = True,
) -> str:
    # Polls the broker until the entry order is confirmed filled or times out.
    # Returns "filled" | "rejected" | "timeout".
    #   commit_failure=False lets the retry loop re-price and re-fire instead of
    #   marking the position FAILED here — the loop commits the failure once,
    #   after attempts are exhausted, so a retried entry is never double-added.
    timeout  = positions_cfg.get("confirmation_timeout_seconds", 3)
    deadline = time.time() + timeout
    lat      = position["advanced_details"]["latency"]

    def _fail(status_str: str, reason: str = "") -> str:
        if commit_failure:
            position["position_details"]["status"] = "FAILED"
            position["entry_details"]["status"]    = status_str.upper()
            if reason:
                position["entry_details"]["rejection_reason"] = reason
            if status_str == "timeout":
                position["entry_details"]["confirmation_timeout"] = True
            _add_to_positions(state, position)
            with state["locks"]["positions"]:
                stats = _ensure_positions_stats_schema(state)
                stats["total_entries_rejected"] += 1
        return status_str

    while time.time() < deadline:
        status = get_order_status(api_cfg, headers, state["positions"]["api_state"],
                                  position["entry_details"]["order_id"])
        if status["success"]:
            data = status.get("data") or {}
            if data.get("status") == "complete":
                fill_epoch = time.time()
                position["entry_details"]["status"]          = "FILLED"
                position["entry_details"]["filled_price"]    = data.get("average_price",
                                                               position["entry_details"]["order_price"])
                position["entry_details"]["filled_quantity"] = data.get("filled_quantity", 0)
                position["entry_details"]["fill_time_epoch"] = fill_epoch
                position["entry_details"]["fill_time_ist"]  = epoch_to_ist(fill_epoch)
                position["position_details"]["status"]        = "ACTIVE"
                position["entry_details"]["broker_confirmed"] = True

                lat["entry_fill_epoch"]  = fill_epoch
                lat["entry_fill_ist"]    = epoch_to_ist(fill_epoch)
                lat["signal_to_fill_ms"] = (fill_epoch - lat["signal_create_epoch"]) * 1000

                # Initialize OHLC open at entry fill
                stats = position["position_stats"]
                stats["holding_ohlc"]["open"]             = position["entry_details"]["filled_price"]
                stats["holding_ohlc"]["open_time_epoch"]  = fill_epoch
                stats["holding_ohlc"]["open_time_ist"]    = epoch_to_ist(fill_epoch)
                return "filled"

            if data.get("status") == "rejected":
                _log.warning(f"ENTRY REJECTED by broker: {position['instrument_details']['symbol']}")
                return _fail("rejected", data.get("status_message", "BROKER_REJECT"))

        position["entry_details"]["confirmation_attempts"] += 1
        time.sleep(0.05)

    _log.warning(f"ENTRY TIMEOUT: {position['instrument_details']['symbol']}")
    return _fail("timeout")


# ---------------------------------------------------------------------------
# Exit
# ---------------------------------------------------------------------------

def place_exit_order(state: dict, position: dict, worker_id: int) -> bool:
    """
    Places the exit order (or simulates it in paper mode).
    Returns True when the exit is filled (or simulated).
    """
    # Per-strategy order placement + trading mode (falls back to the global section).
    from strategy import strategy_registry as registry
    strategy_id      = position.get("position_details", {}).get("strategy_id", "leaderboard_overtake")
    instr_sel_cfg    = registry.instrument_selection_for(state, strategy_id)
    order_cfg        = instr_sel_cfg.get("order_placement") or \
                       state["config"]["strategy"]["instrument_selection"]["order_placement"]
    trading_mode_cfg = registry.trading_mode_for(state, strategy_id)
    api_cfg          = state["config"]["api"]
    headers          = state["config"]["headers"]
    trigger          = position["exit_details"]["trigger"]
    position_mode    = _resolve_position_mode(position)

    # Position mode is authoritative for exits.
    # This prevents paper positions from being routed to live broker when
    # trading_mode is switched mid-session.
    is_live_position = (position_mode == "live")
    confirm_required = _live_confirmation_required(trading_mode_cfg, is_live_position)

    # Broker/manual-detected close already filled by external source.
    exd = position["exit_details"]
    if exd.get("status") == "FILLED" and exd.get("fill_time_epoch", 0.0) > 0:
        return True

    with state["locks"]["positions"]:
        stats = _ensure_positions_stats_schema(state)
        stats["total_exits_attempted"] += 1

    # Snapshot live bid price for exit
    instr = position["instrument_details"]
    # At the end-of-day square-off, being FLAT outranks price. These are
    # delivery-product options with no broker auto-square-off, so an exit that
    # rests unfilled carries the position overnight. The fair-value clamp is
    # therefore disabled for this one trigger - and only this one.
    exit_order_cfg = order_cfg
    if trigger == "EOD_SQUAREOFF":
        exit_order_cfg = dict(order_cfg)
        exit_order_cfg["max_limit_deviation_pct"] = 0

    with state["locks"]["market_data"]:
        try:
            option      = (state["market_data"]["options"]
                           [instr["symbol"]]
                           [instr["option_type"]]
                           [instr["strike"]])
            order_price = calculate_exit_limit_price(exit_order_cfg, option)
            exit_bid    = option.get("best_bid", {}).get("price", 0.0)
            exit_ask    = option.get("best_ask", {}).get("price", 0.0)
            exit_ltp    = option.get("ltpc", {}).get("ltp", 0.0)
        except (KeyError, TypeError):
            order_price = position["position_stats"]["current_ltp"]
            exit_bid = exit_ask = 0.0
            exit_ltp = order_price

    position["exit_details"]["order_type"]  = "LIMIT"
    position["exit_details"]["order_price"] = order_price

    trigger_codes = {
        "STOP_LOSS": "SL", "TARGET": "TG", "TRAILING_SL": "TS",
        "TIME_EXIT": "TE", "EOD_SQUAREOFF": "EOD", "MANUAL": "MAN",
        "ND_EXIT": "NDX",
        "TRIAD_EXIT": "TRX",
        "ODC_EXIT": "ODX",
    }
    exit_tag   = f"{position['position_details']['id']}_{trigger_codes.get(trigger, 'EXIT')}"
    lat        = position["advanced_details"]["latency"]
    exit_start = time.time()
    lat["exit_order_place_start_epoch"] = exit_start
    lat["exit_order_place_start_ist"]   = epoch_to_ist(exit_start)
    lat["trigger_to_exit_order_ms"]     = (exit_start - lat["exit_trigger_epoch"]) * 1000

    # ── Paper mode ────────────────────────────────────────────────────────────
    if not is_live_position:
        paper_fill = _paper_fill_price(exit_order_cfg, "SELL", exit_bid,
                                       exit_ask, exit_ltp, order_price)
        if paper_fill is None:
            # Resting unfilled. evaluate_position keeps looping and re-attempts
            # on the next tick against a fresh book, which is what a real
            # unfilled limit does. EOD square-off remains the backstop.
            return False
        return _place_paper_exit(position, order_price, lat, paper_fill)

    return _place_live_exit(
        state=state,
        position=position,
        worker_id=worker_id,
        order_cfg=order_cfg,
        api_cfg=api_cfg,
        headers=headers,
        instr=instr,
        order_price=order_price,
        exit_tag=exit_tag,
        lat=lat,
        exit_start=exit_start,
        confirm_required=confirm_required,
    )


def confirm_exit(
    state:         dict,
    position:      dict,
    positions_cfg: dict,
    api_cfg:       dict,
    headers:       dict,
    worker_id:     int
) -> bool:
    """
    Verify the exit order was accepted by the exchange (not immediately rejected).
    Does NOT wait for fill — the DAY LIMIT order sits on the exchange until filled.
    Position is marked CLOSED by the caller once this returns True.

    Retries with a fresh order if the initial order is rejected.
    """
    max_retries    = positions_cfg.get("exit_retry_attempts", 3)
    accept_timeout = positions_cfg.get("exit_accept_timeout_seconds", 5)
    deadline       = time.time() + accept_timeout
    attempts       = 0
    lat            = position["advanced_details"]["latency"]
    order_cfg      = state["config"]["strategy"]["instrument_selection"]["order_placement"]

    while time.time() < deadline and attempts <= max_retries:
        status = get_order_status(api_cfg, headers, state["positions"]["api_state"],
                                  position["exit_details"]["order_id"])
        if status["success"]:
            data = status.get("data") or {}
            order_status = data.get("status", "")

            # Order accepted or already filling/filled — success
            if order_status in ("open", "pending", "trigger pending",
                                "complete", "partially_filled", "after market order req received"):
                now = time.time()
                # If already complete, record actual fill data
                if order_status == "complete":
                    position["exit_details"]["status"]          = "FILLED"
                    position["exit_details"]["filled_price"]    = data.get("average_price",
                                                                 position["exit_details"]["order_price"])
                    position["exit_details"]["filled_quantity"] = data.get("filled_quantity", 0)
                    position["exit_details"]["fill_time_epoch"] = now
                    position["exit_details"]["fill_time_ist"]   = epoch_to_ist(now)
                    position["exit_details"]["broker_confirmed"] = True
                else:
                    # Order accepted but not yet filled — mark as accepted, position will close
                    position["exit_details"]["status"]          = "ORDER_PLACED"
                    position["exit_details"]["filled_price"]    = position["exit_details"]["order_price"]
                    position["exit_details"]["filled_quantity"] = position["instrument_details"]["quantity"]
                    position["exit_details"]["broker_confirmed"] = False

                lat["exit_fill_epoch"]         = now
                lat["exit_fill_ist"]           = epoch_to_ist(now)
                lat["trigger_to_exit_fill_ms"] = (now - lat["exit_trigger_epoch"]) * 1000

                _log.info(
                    f"EXIT ACCEPTED {position['instrument_details']['symbol']}"
                    f" | order_status={order_status} | order_id={position['exit_details']['order_id']}"
                )
                return True

            # Order rejected — retry with fresh price
            if order_status == "rejected":
                attempts += 1
                position["exit_details"]["retry_count"] = attempts
                _log.warning(f"EXIT REJECTED {position['instrument_details']['symbol']} — retry {attempts}")
                if attempts <= max_retries:
                    ok = _replace_live_exit_order(
                        state=state,
                        position=position,
                        api_cfg=api_cfg,
                        order_cfg=order_cfg,
                        headers=headers,
                    )
                    if not ok:
                        break
                    deadline = time.time() + accept_timeout  # reset deadline for new order
                continue

        position["exit_details"]["confirmation_attempts"] += 1
        time.sleep(0.1)

    _log.warning(f"EXIT TIMEOUT {position['instrument_details']['symbol']} after {attempts} tries")
    position["exit_details"]["status"]              = "TIMEOUT"
    position["exit_details"]["confirmation_timeout"] = True
    with state["locks"]["positions"]:
        stats = _ensure_positions_stats_schema(state)
        stats["total_exits_failed"] += 1
    return False


def _place_paper_exit(position: dict, order_price: float, lat: dict,
                      fill_price: float = None) -> bool:
    exit_end = time.time()
    lat["exit_order_place_end_epoch"] = exit_end
    lat["exit_order_place_end_ist"]   = epoch_to_ist(exit_end)
    lat["exit_order_api_ms"]          = 0.0
    position["exit_details"]["order_time_epoch"]      = exit_end
    position["exit_details"]["order_time_ist"]        = epoch_to_ist(exit_end)
    position["exit_details"]["order_placed"]          = True
    position["advanced_details"]["exit_api_response"] = {}
    _mark_exit_filled(position,
                      order_price if fill_price is None else fill_price)
    _finalize_paper_charges(position)
    _log_exit(position, lat)
    return True


def _place_live_exit(
    state: dict,
    position: dict,
    worker_id: int,
    order_cfg: dict,
    api_cfg: dict,
    headers: dict,
    instr: dict,
    order_price: float,
    exit_tag: str,
    lat: dict,
    exit_start: float,
    confirm_required: bool,
) -> bool:
    exit_validity = order_cfg.get("exit_validity", "DAY")
    order_result = place_order(
        api_cfg          = api_cfg,
        order_cfg        = order_cfg,
        headers          = headers,
        api_state        = state["positions"]["api_state"],
        instrument_token = instr["instrument_token"],
        quantity         = instr["quantity"],
        price            = order_price,
        transaction_type = "SELL",
        tag              = exit_tag,
        validity         = exit_validity,
    )

    exit_end = time.time()
    lat["exit_order_place_end_epoch"] = exit_end
    lat["exit_order_place_end_ist"]   = epoch_to_ist(exit_end)
    lat["exit_order_api_ms"]          = (exit_end - exit_start) * 1000
    position["exit_details"]["order_time_epoch"]      = exit_end
    position["exit_details"]["order_time_ist"]        = epoch_to_ist(exit_end)
    position["exit_details"]["order_placed"]          = True
    position["advanced_details"]["exit_api_response"] = order_result["response"]

    save_api_log(
        api_cfg.get("api_logs_path", state["config"]["paths"]["api_logs"]),
        "order_place_exit", order_result["response"],
        position["position_details"]["id"]
    )

    if not order_result["success"]:
        _log.error(f"EXIT FAILED {instr['symbol']}: {order_result['error']}")
        with state["locks"]["positions"]:
            stats = _ensure_positions_stats_schema(state)
            stats["total_exits_failed"] += 1
        return False

    position["exit_details"]["order_id"] = order_result["order_id"]
    positions_cfg = state["config"]["strategy"]["positions"]

    if confirm_required:
        confirmed = confirm_exit(state, position, positions_cfg, api_cfg, headers, worker_id)
        if not confirmed:
            return False
    else:
        # Backward-compatible fallback when confirmations are explicitly disabled.
        _mark_exit_filled(position, order_price)
        position["exit_details"]["broker_confirmed"] = False

    _log_exit(position, lat)
    return True


# ---------------------------------------------------------------------------
# Position construction
# ---------------------------------------------------------------------------

def _create_position(
    signal:            dict,
    option:            dict,
    entry_limit_price: float,
    current_ltp:       float,
    spot_price:        float,
    positions_cfg:     dict,
    mode:              str,
    worker_id:         int
) -> dict:
    # Builds the full position dict from the signal and live option data.
    from utils.initialize_state import create_position_template

    position = create_position_template()
    now      = time.time()
    lots     = positions_cfg["position_size_lots"]
    lot_size = signal["lot_size"]
    quantity = lots * lot_size
    pos_id   = f"POS_{int(now * 1000)}_{signal['symbol']}"

    # position_details
    pd = position["position_details"]
    pd["id"]               = pos_id
    pd["signal_id"]        = signal["signal_id"]
    pd["strategy_id"]      = signal.get("strategy_id", "leaderboard_overtake")
    pd["mode"]             = mode
    pd["status"]           = "ACTIVE"
    pd["category"]         = signal.get("category", "")
    pd["direction"]        = signal.get("bias_data", {}).get("direction", "")
    pd["worker_id"]        = worker_id
    pd["created_at_epoch"] = now
    pd["created_at_ist"]   = epoch_to_ist(now)

    # instrument_details
    instr = position["instrument_details"]
    instr["symbol"]           = signal["symbol"]
    instr["option_type"]      = signal["option_type"]
    instr["strike"]           = signal["strike"]
    instr["instrument_token"] = signal["instrument_token"]
    instr["instrument_key"]   = signal.get("instrument_key", "")
    instr["trading_symbol"]   = signal.get("trading_symbol", "")
    instr["lot_size"]         = lot_size
    instr["lots"]             = lots
    instr["quantity"]         = quantity

    # entry_details — signal context
    ed = position["entry_details"]
    ed["signal_price"]      = signal["entry_price"]
    ed["signal_time_epoch"] = signal["timestamp"]
    ed["signal_time_ist"]   = signal["timestamp_ist"]
    ed["spot_price"]        = spot_price
    ed["order_type"]        = "LIMIT"
    ed["order_price"]       = entry_limit_price
    ed["order_time_epoch"]  = now
    ed["order_time_ist"]    = epoch_to_ist(now)
    ed["broker_confirmed"]  = False

    # position_stats — initial price tracking
    stats = position["position_stats"]
    stats["current_ltp"]  = current_ltp
    stats["peak_price"]   = current_ltp
    stats["lowest_price"] = current_ltp

    # Risk levels (hard fallbacks; exit_condition reads actual config at check time)
    exits_cfg = {}
    try:
        from utils.initialize_state import create_position_template as _unused
        # access parent state would create circular dep — use hardcoded fallbacks
        pass
    except Exception:
        pass
    stats["stop_loss_price"] = round(current_ltp * (1 - 8.0  / 100), 4)
    stats["target_price"]    = round(current_ltp * (1 + 15.0 / 100), 4)

    # advanced_details — evidence and latency
    adv = position["advanced_details"]
    adv["overtake_event"]   = signal.get("overtake_data", {})
    adv["option_snapshot"]  = signal.get("option_snapshot", {})
    adv["direction_mode"]       = signal.get("bias_data", {}).get("mode", "")
    adv["direction_raw"]        = signal.get("bias_data", {}).get("direction", "")
    adv["bias_calculation"]     = signal.get("bias_data", {}).get("bias_calculation", {})
    lat = adv["latency"]
    lat["overtake_detect_epoch"] = signal.get("overtake_detect_epoch", 0.0)
    lat["overtake_detect_ist"]   = epoch_to_ist(signal.get("overtake_detect_epoch", 0.0))
    lat["signal_create_epoch"]   = signal["timestamp"]
    lat["signal_create_ist"]     = epoch_to_ist(signal["timestamp"])

    return position


# ---------------------------------------------------------------------------
# Fill helpers
# ---------------------------------------------------------------------------

def _paper_fill_price(order_cfg: dict, side: str, bid: float, ask: float,
                      ltp: float, limit_price: float) -> float:
    # Simulated fill for paper mode.
    #
    # NSE fills a marketable LIMIT at the RESTING order's price, not at the
    # aggressive limit that was sent. A paper buy therefore fills at the best
    # ASK and a sell at the best BID — not at ask+buffer / bid-buffer, which
    # charges the aggression cushion as though it were money. That cushion buys
    # fill certainty; it is not a cost. Measured live fills came in ~0.9% BELOW
    # the ask, i.e. close to mid.
    #
    # paper_slippage_pct is the modelled allowance for the book moving between
    # decision and fill. It is deliberately separate from the order-placement
    # buffers, which exist to win the fill.
    from strategy import scoring as sc
    slip = float(order_cfg.get("paper_slippage_pct", 0.05) or 0)
    bid, ask = float(bid or 0), float(ask or 0)
    price = sc.model_fill_price(side, bid, ask, float(ltp or 0), slip)
    if price is None or price <= 0:
        return limit_price

    # Respect the limit that was actually sent. With the fair-value clamp in
    # instrument_selection, a junk book yields a limit the book cannot meet
    # (e.g. sell at 105.75 against a best bid of 49.88); in live that order
    # rests unfilled and is re-priced a tick later, so modelling a fill at the
    # raw bid would book a loss live would never take. None = did not fill.
    #
    # Only assessable with a two-sided book; otherwise the fallback above
    # stands, which is the closed-market/testing path.
    if bid > 0 and ask > 0 and ask >= bid and limit_price and limit_price > 0:
        if side == "BUY":
            if ask > limit_price:
                return None
            price = min(price, limit_price)      # never pay through our limit
        else:
            if bid < limit_price:
                return None
            price = max(price, limit_price)
    return round(price, 2)


def _mark_entry_filled(position: dict, fill_price: float, signal: dict) -> None:
    fill_epoch = time.time()
    lat        = position["advanced_details"]["latency"]
    ed         = position["entry_details"]
    stats      = position["position_stats"]

    ed["status"]          = "FILLED"
    ed["broker_confirmed"] = (position["position_details"]["mode"] != "paper")
    ed["filled_price"]    = fill_price
    ed["filled_quantity"] = position["instrument_details"]["quantity"]
    ed["fill_time_epoch"] = fill_epoch
    ed["fill_time_ist"]   = epoch_to_ist(fill_epoch)

    lat["entry_fill_epoch"]  = fill_epoch
    lat["entry_fill_ist"]    = epoch_to_ist(fill_epoch)
    lat["signal_to_fill_ms"] = (fill_epoch - signal["timestamp"]) * 1000

    # Initialize OHLC open at fill
    stats["holding_ohlc"]["open"]            = fill_price
    stats["holding_ohlc"]["open_time_epoch"] = fill_epoch
    stats["holding_ohlc"]["open_time_ist"]   = epoch_to_ist(fill_epoch)


def _mark_exit_filled(position: dict, fill_price: float) -> None:
    fill_epoch = time.time()
    lat        = position["advanced_details"]["latency"]
    exd        = position["exit_details"]

    exd["status"]          = "FILLED"
    exd["broker_confirmed"] = (position["position_details"]["mode"] != "paper")
    exd["filled_price"]    = fill_price
    exd["filled_quantity"] = position["instrument_details"]["quantity"]
    exd["fill_time_epoch"] = fill_epoch
    exd["fill_time_ist"]   = epoch_to_ist(fill_epoch)

    lat["exit_fill_epoch"]         = fill_epoch
    lat["exit_fill_ist"]           = epoch_to_ist(fill_epoch)
    lat["trigger_to_exit_fill_ms"] = (
        (fill_epoch - lat["exit_trigger_epoch"]) * 1000
    )


# ---------------------------------------------------------------------------
# Charge helpers
# ---------------------------------------------------------------------------

def _apply_paper_charges(position: dict) -> None:
    # Apply simulated charges at entry fill for paper mode.
    entry_price = position["entry_details"]["filled_price"]
    quantity    = position["instrument_details"]["quantity"]
    # Estimate with 0 exit price — will be finalized at exit in _finalize_paper_charges.
    # Set a partial charge estimate now; overwrite at exit.
    partial = calculate_paper_charges(entry_price, entry_price, quantity)
    position["position_stats"]["charges_simulated"] = partial


def _finalize_paper_charges(position: dict) -> None:
    # Recalculate full charges now that exit price is known.
    entry_price = position["entry_details"]["filled_price"]
    exit_price  = position["exit_details"]["filled_price"]
    quantity    = position["instrument_details"]["quantity"]
    charges     = calculate_paper_charges(entry_price, exit_price, quantity)
    position["position_stats"]["charges_simulated"] = charges


# ---------------------------------------------------------------------------
# State mutation helpers
# ---------------------------------------------------------------------------

def _add_to_positions(state: dict, position: dict) -> None:
    # Appends position to unified list and updates entry attempt counter.
    with state["locks"]["positions"]:
        stats = _ensure_positions_stats_schema(state)
        state["positions"]["positions"].append(position)
        state["positions"]["version"] = state["positions"].get("version", 0) + 1
        stats["total_entries_attempted"] += 1
        if position["position_details"]["status"] == "ACTIVE":
            stats["total_entries_confirmed"] += 1


def _ensure_positions_stats_schema(state: dict) -> dict:
    # Backfills missing counters if older reset/restore paths supplied a partial stats dict.
    stats = state["positions"].get("stats", {})
    if not isinstance(stats, dict):
        stats = {}
    merged = create_positions_stats_template()
    merged.update(stats)
    state["positions"]["stats"] = merged
    return merged


# ---------------------------------------------------------------------------
# Logging helpers
# ---------------------------------------------------------------------------

def _log_entry(position: dict, mode: str) -> None:
    instr = position["instrument_details"]
    ed    = position["entry_details"]
    lat   = position["advanced_details"]["latency"]
    _log.info(
        f"[{mode.upper()}] ENTRY {instr['symbol']} {instr['option_type']} "
        f"{instr['strike']} @ {ed['filled_price']:.2f}"
        f" | api={lat['order_api_ms']:.0f}ms sig\u2192fill={lat['signal_to_fill_ms']:.0f}ms"
    )


def _log_exit(position: dict, lat: dict) -> None:
    instr  = position["instrument_details"]
    exd    = position["exit_details"]
    stats  = position["position_stats"]
    mode   = position["position_details"]["mode"]
    _log.info(
        f"[{mode.upper()}] EXIT {instr['symbol']} | {exd['trigger']}"
        f" @ {exd['filled_price']:.2f}"
        f" | PnL: \u20b9{stats['pnl']:.2f} ({stats['pnl_pct']:+.2f}%)"
        f" | exit_api={lat['exit_order_api_ms']:.0f}ms"
    )


def _live_confirmation_required(trading_mode_cfg: dict, is_live_position: bool) -> bool:
    """
    Enforce broker confirmation for live-mode positions.
    """
    if not is_live_position:
        return False

    if not trading_mode_cfg.get("require_broker_confirmation", True):
        _log.warning("Live orders enabled while require_broker_confirmation=false; forcing confirmation ON")
    return True


def _resolve_position_mode(position: dict) -> str:
    mode = str(position.get("position_details", {}).get("mode", "paper")).strip().lower()
    return "live" if mode == "live" else "paper"


def _replace_live_exit_order(
    state: dict,
    position: dict,
    api_cfg: dict,
    order_cfg: dict,
    headers: dict,
) -> bool:
    """
    Submit a replacement live exit order and update the active exit order_id.
    """
    instr = position["instrument_details"]
    exd   = position["exit_details"]

    # Refresh exit limit price from the latest market snapshot before retry.
    with state["locks"]["market_data"]:
        try:
            option = (
                state["market_data"]["options"]
                [instr["symbol"]]
                [instr["option_type"]]
                [instr["strike"]]
            )
            exd["order_price"] = calculate_exit_limit_price(order_cfg, option)
        except (KeyError, TypeError):
            pass

    exit_validity = order_cfg.get("exit_validity", "DAY")
    order_result = place_order(
        api_cfg=api_cfg,
        order_cfg=order_cfg,
        headers=headers,
        api_state=state["positions"]["api_state"],
        instrument_token=instr["instrument_token"],
        quantity=instr["quantity"],
        price=exd["order_price"],
        transaction_type="SELL",
        tag=f"{position['position_details']['id']}_EXIT_RETRY",
        validity=exit_validity,
    )
    exd["order_placed"] = True
    exd["order_time_epoch"] = time.time()
    exd["order_time_ist"] = epoch_to_ist(exd["order_time_epoch"])
    position["advanced_details"]["exit_api_response"] = order_result.get("response", {})

    if not order_result["success"]:
        _log.error(f"EXIT RETRY FAILED {instr['symbol']}: {order_result['error']}")
        with state["locks"]["positions"]:
            stats = _ensure_positions_stats_schema(state)
            stats["total_exits_failed"] += 1
        return False

    exd["order_id"] = order_result["order_id"]
    return True
