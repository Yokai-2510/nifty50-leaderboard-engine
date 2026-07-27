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
from strategy import strategy_registry as registry
from strategy import triad as triad_mod
from strategy import odc as odc_mod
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
                # volume_overtake retired 2026-07-15 — superseded by TRIAD.
                _process_nd_threshold(state)
                _process_triad(state)
                _process_odc(state)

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


def _all_strikes_ticked(state: dict, symbol: str, since_epoch: float) -> bool:
    # True once EVERY subscribed strike (CE + PE) for the symbol has a live
    # post-open tick. Used by direction logics that aggregate across strikes
    # (e.g. strike_imbalance) so the calculation never mixes stale books.
    with state["locks"]["market_data"]:
        chains = state["market_data"]["options"].get(symbol, {})
        legs = list(chains.get("CE", {}).values()) + list(chains.get("PE", {}).values())
    if not legs:
        return False
    return all(_tick_is_fresh(leg.get("ltpc", {}).get("ltt", 0), since_epoch) for leg in legs)


def _all_stocks_ticked(state: dict, since_epoch: float) -> bool:
    # True once EVERY constituent stock has a live post-open tick, so the
    # leaderboard ranking (top gainer / loser) is built from complete data
    # rather than whichever stocks happened to print first. Bounded caller-side.
    with state["locks"]["market_data"]:
        stocks = list(state["market_data"]["stocks"].values())
    if not stocks:
        return False
    return all(_tick_is_fresh(d.get("ltt", 0), since_epoch) for d in stocks)


def _try_bootstrap(state: dict) -> None:
    # Fires once at market open (9:15) to enter the top gainer and top loser.
    # Only allowed within the configured entry window after market open —
    # prevents re-firing on mid-day service restarts.
    if state["strategy"]["state"].get("market_open_bootstrap_done", False):
        # One-shot diagnostic: a latch that is ALREADY set inside the entry
        # window means the daily re-arm never ran — the silent no-fire mode
        # observed 2026-07-22/23 (zero positions, zero log lines). Say so
        # loudly, once per session, instead of returning silently forever.
        if not state["strategy"]["state"].get("_bootstrap_latch_checked"):
            state["strategy"]["state"]["_bootstrap_latch_checked"] = True
            try:
                now_ist = datetime.now(_IST)
                mo = state.get("config", {}).get("market", {}).get("market_open", "09:15:00")
                h, m, s = (int(x) for x in mo.split(":"))
                ssos = (now_ist - now_ist.replace(hour=h, minute=m, second=s,
                                                  microsecond=0)).total_seconds()
                if 0 <= ssos <= 300:
                    _log.warning(f"BOOTSTRAP latch already TRUE at +{ssos:.0f}s "
                                 "after open — daily re-arm missed; no bootstrap today")
            except Exception:
                pass
        return

    # Per-strategy block (seeded from the legacy entry_filters.bootstrap_orders
    # at migration; the legacy keys remain the fallback).
    strat = registry.strategy_cfg(state, "bootstrap")
    entry_cfg     = strat.get("entry", {})
    legacy_cfg    = state["config"]["strategy"]["entry_filters"].get("bootstrap_orders", {})
    if not registry.is_enabled(state, "bootstrap"):
        state["strategy"]["state"]["market_open_bootstrap_done"] = True
        return

    # Two timing knobs defining the firing window after 09:15:00:
    #   fire_after_seconds  — intentional latency floor. Do NOT fire before this
    #       many seconds have elapsed; some brokers treat a 09:15:00.000 order as
    #       an AMO (after-market order), so a small delay avoids that. Default 3s.
    #   entry_window_seconds — deadline. Stop retrying after this many seconds
    #       (guards mid-day restart re-fires). Must be > all_strikes_timeout_seconds
    #       so the tick-wait can complete. Default 180s.
    fire_after_seconds = float(entry_cfg.get("fire_after_seconds", 3) or 0)
    window_seconds     = float(entry_cfg.get("entry_window_seconds", 180) or 180)

    now_ist = datetime.now(_IST)
    market_open_str = state.get("config", {}).get("market", {}).get("market_open", "09:15:00")
    try:
        h, m, s = (int(x) for x in market_open_str.split(":"))
        market_open_time = now_ist.replace(hour=h, minute=m, second=s, microsecond=0)
    except Exception:
        market_open_time = now_ist.replace(hour=9, minute=15, second=0, microsecond=0)
    seconds_since_open = (now_ist - market_open_time).total_seconds()

    # Intentional-latency floor: wait it out, do NOT mark done (keep retrying).
    if 0 <= seconds_since_open < fire_after_seconds:
        return

    # Deadline: past the window, give up for the day.
    if seconds_since_open < 0 or seconds_since_open > window_seconds:
        _log.info(f"BOOTSTRAP skipped: {seconds_since_open:.0f}s from market open "
                  f"(fire window {fire_after_seconds:.0f}s–{window_seconds:.0f}s)")
        state["strategy"]["state"]["market_open_bootstrap_done"] = True
        return

    wait_first_tick = entry_cfg.get("wait_for_first_tick",
                                    legacy_cfg.get("wait_for_first_tick", True))
    if wait_first_tick:
        with state["locks"]["market_data"]:
            if state["market_data"]["leaderboard"].get("last_updated", 0.0) == 0.0:
                return

    # Optional gate: WAIT for every constituent stock to receive a post-open tick
    # before selecting the top gainer/loser, so the ranking is built from complete
    # data (not just whichever names printed first). Timed wait, never a rejection —
    # once all_stocks_timeout_seconds elapses, proceed with whatever has ticked.
    wait_all_stocks    = bool(entry_cfg.get("wait_for_all_stocks", False))
    all_stocks_timeout = float(entry_cfg.get("all_stocks_timeout_seconds", 30) or 0)
    if wait_all_stocks and seconds_since_open < all_stocks_timeout \
            and not _all_stocks_ticked(state, market_open_time.timestamp()):
        return  # keep waiting for every stock to tick (bounded by all_stocks_timeout)

    with state["locks"]["market_data"]:
        gainers = state["market_data"]["leaderboard"].get("top_gainers", [])
        losers  = state["market_data"]["leaderboard"].get("top_losers",  [])

    if not gainers or not losers:
        return

    detect_epoch = time.time()
    snapshots_path = state["config"]["paths"]["snapshots"]
    market_open_epoch = market_open_time.timestamp()
    entered = state["strategy"]["state"].setdefault("bootstrap_entered", [])
    wait_all_strikes = bool(entry_cfg.get("wait_for_all_strikes", False))
    # How long to WAIT for every strike to receive its first post-open tick.
    # This never rejects — once the timeout elapses bootstrap proceeds with
    # whatever ticks have arrived. Default 30s.
    all_strikes_timeout = float(entry_cfg.get("all_strikes_timeout_seconds", 30) or 0)
    all_strikes_ready = (not wait_all_strikes) or (seconds_since_open >= all_strikes_timeout)

    for entry_data, category in [(gainers[0], "GAINER"), (losers[0], "LOSER")]:
        if category in entered:
            continue
        symbol = entry_data["symbol"]

        # Gate 1: the underlying stock must have a live post-open tick, so the
        # ATM/spot used for selection is real (not the pre-open value).
        with state["locks"]["market_data"]:
            stock_ltt = state["market_data"]["stocks"].get(symbol, {}).get("ltt", 0)
        if not _tick_is_fresh(stock_ltt, market_open_epoch):
            continue  # no live stock tick yet — retry next cycle (window-guarded)

        # Gate 1b (optional): WAIT for every subscribed strike to receive a
        # post-open tick — for strike-aggregating direction logics. This is a
        # timed wait, NOT a rejection: keep retrying until all strikes have
        # ticked OR all_strikes_timeout_seconds elapses, then proceed anyway.
        if wait_all_strikes and not all_strikes_ready \
                and not _all_strikes_ticked(state, symbol, market_open_epoch):
            continue  # keep waiting for ticks (bounded by all_strikes_timeout)

        decision = evaluate_bootstrap_entry(state, symbol, category)

        change_pct = entry_data.get("change_pct", 0.0)
        dir_mode   = registry.direction_cfg_for(state, "bootstrap").get("mode", "basic")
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
                                   is_bootstrap=True, bias_data=bias_data,
                                   strategy_id="bootstrap")
            _emit_signal(state, signal)
            # Persist to signals_summary.csv so bootstrap (market-open) signals
            # show up in the Reports → Signals Log, same as overtake signals.
            _write_signal_csv(state, signal, snapshots_path)
            entered.append(category)
            _log.info(f"BOOTSTRAP {symbol} ({category}) → {decision.option_type} "
                      f"@ {signal['entry_price']} (first live tick confirmed)")
        else:
            _write_rejected_csv(state, symbol, category, {}, decision.reject_reason, snapshots_path, strategy_id="bootstrap")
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
    # Gate: strategy block first, legacy leaderboard.enabled as the fallback
    # (both default true — behavior unchanged for pre-migration configs).
    if not registry.is_enabled(state, "leaderboard_overtake"):
        return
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
        decision   = evaluate_entry(state, symbol, category, overtake,
                                    strategy_id="leaderboard_overtake")
        dir_mode   = registry.direction_cfg_for(state, "leaderboard_overtake").get("mode", "basic")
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
                _write_rejected_csv(state, symbol, category, overtake, f"STALE_TICK:{reason}", snapshots_path, strategy_id="leaderboard_overtake")
                _log.info(f"SIGNAL {symbol} ({category}) blocked: stale/invalid tick ({reason})")
                continue
            signal = _build_signal(symbol, category, decision, overtake, detect_epoch,
                                   is_bootstrap=False, bias_data=bias_data,
                                   strategy_id="leaderboard_overtake")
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
            _write_rejected_csv(state, symbol, category, overtake, decision.reject_reason, snapshots_path, strategy_id="leaderboard_overtake")
            _log.debug(f"SIGNAL {symbol} ({category}) rejected: {decision.reject_reason}")


# ---------------------------------------------------------------------------
# Volume Ratio Overtake strategy (S3) — NEW, disabled by default
# ---------------------------------------------------------------------------

def _process_volume_overtakes(state: dict) -> None:
    # Consumes rank-1 overtakes on the option-volume Flow-Ratio leaderboard
    # (data_management.option_flow) and turns them into entry signals.
    # Ships disabled: strategies.volume_overtake.enabled = false.
    if not registry.is_enabled(state, "volume_overtake"):
        return

    strat     = registry.strategy_cfg(state, "volume_overtake")
    entry_cfg = strat.get("entry", {})

    with state["locks"]["market_data"]:
        flow    = state["market_data"].get("option_flow", {})
        history = list(flow.get("overtake_history", []))
    if not history:
        return

    sstate = state["strategy"]["state"]
    cursor = float(sstate.get("volume_overtake_cursor", 0.0))
    fresh  = [evt for evt in history if float(evt.get("timestamp", 0.0)) > cursor]
    if not fresh:
        return
    sstate["volume_overtake_cursor"] = max(float(e.get("timestamp", 0.0)) for e in fresh)

    snapshots_path   = state["config"]["paths"]["snapshots"]
    cooldown         = float(entry_cfg.get("cooldown_seconds", 120) or 0)
    symbol_cooldown  = float(entry_cfg.get("symbol_cooldown_seconds", 300) or 0)
    min_fr_gap       = float(entry_cfg.get("min_fr_gap", 0.0) or 0.0)
    tracker          = sstate.setdefault("volume_overtake_tracker",
                                         {"last_by_category": {}, "last_symbol_ts": {}})

    for evt in fresh:
        symbol       = evt.get("symbol", "")
        vol_category = evt.get("category", "")        # BULLISH | BEARISH
        detect_epoch = float(evt.get("timestamp", time.time()))
        now          = time.time()
        # Bullish FR leader trades like a GAINER (CE side), bearish like a LOSER —
        # downstream consumers (CSV, positions, UI badges) keep working unchanged.
        category = "GAINER" if vol_category == "BULLISH" else "LOSER"

        # FR distance gate: the new leader must actually lead by something.
        curr_fr = float(evt.get("curr_fr", 1.0) or 1.0)
        if min_fr_gap > 0 and abs(curr_fr - 1.0) < min_fr_gap:
            continue

        # Cooldowns (per category and per symbol)
        last_cat = float(tracker["last_by_category"].get(vol_category, 0.0))
        if cooldown > 0 and last_cat > 0 and (now - last_cat) < cooldown:
            continue
        last_sym = float(tracker["last_symbol_ts"].get(symbol, 0.0))
        if symbol_cooldown > 0 and last_sym > 0 and (now - last_sym) < symbol_cooldown:
            continue

        decision = evaluate_bootstrap_entry(state, symbol, category,
                                            strategy_id="volume_overtake")
        dir_mode  = registry.direction_cfg_for(state, "volume_overtake").get("mode", "fr_side")
        bias_data = {
            "direction": decision.direction,
            "mode":      dir_mode,
            "change_pct": 0.0,
            "strength":   abs(curr_fr - 1.0),
            "bias_calculation": decision.bias_details,
        }

        tracker["last_by_category"][vol_category] = now
        tracker["last_symbol_ts"][symbol]         = now

        if decision.passed:
            guard_cfg = state["config"]["strategy"].get("entry_filters", {}).get("stale_tick_guard", {})
            with state["locks"]["market_data"]:
                feed_ts  = state["market_data"].get("_feed_ts", 0)
                stock_md = dict(state["market_data"]["stocks"].get(symbol, {}))
            ok, reason, _ = entry_data_is_valid(decision.option, stock_md, feed_ts, guard_cfg)
            if not ok:
                _write_rejected_csv(state, symbol, category, evt,
                                    f"STALE_TICK:{reason}", snapshots_path, strategy_id="volume_overtake")
                continue
            signal = _build_signal(symbol, category, decision, evt, detect_epoch,
                                   is_bootstrap=False, bias_data=bias_data,
                                   strategy_id="volume_overtake")
            _emit_signal(state, signal)
            _write_signal_csv(state, signal, snapshots_path)
            _log.info(f"VOLUME OVERTAKE SIGNAL {symbol} ({vol_category}) → "
                      f"{decision.option_type} | FR {curr_fr:.3f}")
        else:
            with state["locks"]["signals"]:
                state["signals"]["stats"]["total_rejected"] += 1
            _write_rejected_csv(state, symbol, category, evt,
                                decision.reject_reason, snapshots_path, strategy_id="volume_overtake")
            _log.debug(f"VOLUME OVERTAKE {symbol} ({vol_category}) rejected: "
                       f"{decision.reject_reason}")


# ---------------------------------------------------------------------------
# Net Delta Threshold strategy (S4) — crossing-based, disabled by default
# ---------------------------------------------------------------------------

def _process_nd_threshold(state: dict) -> None:
    # CROSSING logic with per-side thresholds and top-N selection:
    #   Bullish CE: prev ND < bullish_thr  AND  curr ND >= bullish_thr  → cross up
    #   Bearish PE: prev ND > bearish_thr  AND  curr ND <= bearish_thr  → cross down
    # When many stocks cross the same side in one scan, rank by ND strength and
    # enter only the strongest, capped at max_{bullish,bearish}_stocks CONCURRENT
    # positions. One position per stock; re-entry needs a fresh crossover (and,
    # if allow_reentry is off, the stock is never traded a second time).
    # Exit: CE when ND falls below bullish_thr; PE when ND rises above bearish_thr.
    if not registry.is_enabled(state, "nd_threshold"):
        return

    entry_cfg   = registry.strategy_cfg(state, "nd_threshold").get("entry", {})
    bull_thr    = float(entry_cfg.get("bullish_nd_threshold", 2000000) or 0)
    bear_thr    = float(entry_cfg.get("bearish_nd_threshold", -2000000) or 0)
    max_bull    = int(entry_cfg.get("max_bullish_stocks", 2) or 0)
    max_bear    = int(entry_cfg.get("max_bearish_stocks", 2) or 0)
    allow_reentry = bool(entry_cfg.get("allow_reentry", True))

    with state["locks"]["market_data"]:
        rows = {sym: {"nd": float(r.get("nd", 0) or 0),
                      "dv": r.get("dv"), "da": r.get("da")}
                for sym, r in
                state["market_data"].get("option_flow", {}).get("rows", {}).items()}
    if not rows:
        return

    sstate  = state["strategy"]["state"]
    tracker = sstate.setdefault("nd_threshold_tracker",
                                {"prev_nd": {}, "traded": [], "seeded": False})
    prev_nd = tracker["prev_nd"]
    traded  = set(tracker["traded"])
    now     = time.time()
    seeded  = tracker["seeded"]
    snapshots_path = state["config"]["paths"]["snapshots"]

    # Snapshot which symbols already have an ACTIVE nd_threshold position, and
    # the current concurrent count per side (for capacity).
    open_syms, open_bull, open_bear = set(), 0, 0
    try:
        with state["locks"]["positions"]:
            for p in state["positions"]["positions"]:
                pd = p.get("position_details", {})
                if pd.get("strategy_id") != "nd_threshold" or pd.get("status") != "ACTIVE":
                    continue
                sym  = p.get("instrument_details", {}).get("symbol", "")
                side = p.get("instrument_details", {}).get("option_type", "")
                open_syms.add(sym)
                if side == "CE":
                    open_bull += 1
                elif side == "PE":
                    open_bear += 1
    except (KeyError, TypeError):
        pass

    # Detect fresh crossings this scan (side + ND), update prev_nd for next time.
    bull_cross, bear_cross = [], []
    for sym, row in rows.items():
        nd = row["nd"]
        prev = prev_nd.get(sym)
        prev_nd[sym] = nd
        if not seeded or prev is None:
            continue
        # Bullish cross-up over the bullish threshold
        if prev < bull_thr <= nd:
            bull_cross.append((sym, nd, row))
        # Bearish cross-down under the bearish threshold
        if prev > bear_thr >= nd:
            bear_cross.append((sym, nd, row))

    if not seeded:
        tracker["seeded"] = True
        _nd_threshold_exits(state, rows, bull_thr, bear_thr, entry_cfg, now)
        return

    def _eligible(candidates):
        out = []
        for sym, nd, row in candidates:
            if sym in open_syms:          # one position per stock
                continue
            if not allow_reentry and sym in traded:
                continue
            out.append((sym, nd, row))
        return out

    # Bullish: strongest positive ND first; fill remaining capacity.
    picks = []
    elig_bull = sorted(_eligible(bull_cross), key=lambda x: x[1], reverse=True)
    for sym, nd, row in elig_bull[:max(0, max_bull - open_bull)]:
        picks.append((sym, nd, row, "CE"))
    # Bearish: most negative ND first.
    elig_bear = sorted(_eligible(bear_cross), key=lambda x: x[1])
    for sym, nd, row in elig_bear[:max(0, max_bear - open_bear)]:
        picks.append((sym, nd, row, "PE"))

    for sym, nd, row, side in picks:
        category = "GAINER" if side == "CE" else "LOSER"
        thr = bull_thr if side == "CE" else bear_thr
        decision = evaluate_bootstrap_entry(state, sym, category,
                                            strategy_id="nd_threshold", forced_side=side)
        bias_data = {
            "direction": decision.direction, "mode": "nd_threshold_cross",
            "change_pct": 0.0, "strength": abs(nd),
            "bias_calculation": {"nd": nd, "threshold": thr, "side": side,
                                 "dv": row.get("dv"), "da": row.get("da")},
        }
        evt = {"timestamp": now, "nd": nd, "threshold": thr,
               "dv": row.get("dv"), "da": row.get("da"), "side": side}

        if decision.passed:
            guard_cfg = state["config"]["strategy"].get("entry_filters", {}).get("stale_tick_guard", {})
            with state["locks"]["market_data"]:
                feed_ts  = state["market_data"].get("_feed_ts", 0)
                stock_md = dict(state["market_data"]["stocks"].get(sym, {}))
            ok, reason, _ = entry_data_is_valid(decision.option, stock_md, feed_ts, guard_cfg)
            if not ok:
                _write_rejected_csv(state, sym, category, evt,
                                    f"STALE_TICK:{reason}", snapshots_path,
                                    strategy_id="nd_threshold")
                continue
            signal = _build_signal(sym, category, decision, evt, now,
                                   is_bootstrap=False, bias_data=bias_data,
                                   strategy_id="nd_threshold")
            _emit_signal(state, signal)
            _write_signal_csv(state, signal, snapshots_path)
            traded.add(sym)
            if side == "CE":
                open_bull += 1
            else:
                open_bear += 1
            open_syms.add(sym)
            _log.info(f"ND THRESHOLD {sym} crossed {side} @ {thr:.0f} "
                      f"(ND={nd:.0f}) → {side}")
        else:
            with state["locks"]["signals"]:
                state["signals"]["stats"]["total_rejected"] += 1
            _write_rejected_csv(state, sym, category, evt,
                                decision.reject_reason, snapshots_path,
                                strategy_id="nd_threshold")

    tracker["traded"] = sorted(traded)
    _nd_threshold_exits(state, rows, bull_thr, bear_thr, entry_cfg, now)


def _nd_threshold_exits(state: dict, rows: dict, bull_thr: float,
                        bear_thr: float, entry_cfg: dict, now: float) -> None:
    # Stamp ND_EXIT on active nd_threshold positions whose ND crossed back past
    # its entry threshold — CE exits when ND < bullish_thr, PE when ND > bearish_thr.
    # The position monitor honours the stamped trigger and places the exit.
    if not entry_cfg.get("exit_on_threshold", True):
        return
    try:
        with state["locks"]["positions"]:
            for pos in state["positions"]["positions"]:
                pd = pos.get("position_details", {})
                if pd.get("strategy_id") != "nd_threshold" or pd.get("status") != "ACTIVE":
                    continue
                if pos.get("exit_details", {}).get("trigger") is not None:
                    continue
                sym  = pos.get("instrument_details", {}).get("symbol", "")
                side = pos.get("instrument_details", {}).get("option_type", "")
                row  = rows.get(sym)
                if row is None:
                    continue
                nd = row["nd"]
                left = (side == "CE" and nd < bull_thr) or \
                       (side == "PE" and nd > bear_thr)
                if left:
                    exd = pos["exit_details"]
                    exd["trigger"] = "ND_EXIT"
                    exd["trigger_time_epoch"] = now
                    exd["trigger_price"] = pos.get("position_stats", {}).get("current_ltp", 0.0)
                    _log.info(f"ND THRESHOLD exit stamped: {sym} {side} "
                              f"(ND={nd:.0f} crossed back past {bull_thr if side=='CE' else bear_thr:.0f})")
    except Exception as e:
        _log.warning(f"nd_threshold exit stamping failed: {e}")


# ---------------------------------------------------------------------------
# TRIAD (S5) — price decides, flow confirms, structure vetoes
# ---------------------------------------------------------------------------

def _process_triad(state: dict) -> None:
    # Regimes come from triad_mod.compute_snapshot (shared with /screener/triad
    # so the screen always shows exactly what the strategy sees):
    #   CONFIRM_BULL/BEAR — all six signs agree → enter with the move.
    #   TRAP_*_FIRE      — trapped crowd just cracked (DV crossed) → enter
    #                      against the crowd, with price.
    # Selection is cross-sectional (|DV| among qualifiers), capped by per-side
    # concurrent capacity. First scan is naturally a seed pass (no prev data).
    sstate  = state["strategy"]["state"]
    tracker = sstate.setdefault("triad_tracker", {"traded": [], "last_run": 0.0})
    now     = time.time()
    # OI/rank deltas need a saner cadence than the 50ms signal loop.
    if now - float(tracker.get("last_run", 0)) < 1.0:
        return
    tracker["last_run"] = now

    entry_cfg = registry.strategy_cfg(state, "triad").get("entry", {})
    max_bull  = int(entry_cfg.get("max_bullish_stocks", 2) or 0)
    max_bear  = int(entry_cfg.get("max_bearish_stocks", 2) or 0)
    max_per_sym = int(entry_cfg.get("max_entries_per_symbol", 2) or 0)

    snap = triad_mod.compute_snapshot(state, tracker, trap_top_n=max_bull + max_bear,
                                      now=now)
    # Publish for the screener even when the strategy is disabled.
    state["strategy"]["triad_snapshot"] = {"ts": now, "rows": snap}

    if not registry.is_enabled(state, "triad") or not snap:
        return

    confirm_on = bool(entry_cfg.get("confirm_enabled", True))
    trap_on    = bool(entry_cfg.get("trap_enabled", True))
    allow_re   = bool(entry_cfg.get("allow_reentry", True))
    traded     = set(tracker.get("traded", []))
    snapshots_path = state["config"]["paths"]["snapshots"]

    # Current triad exposure per side (concurrent capacity).
    open_syms, open_bull, open_bear = set(), 0, 0
    try:
        with state["locks"]["positions"]:
            for p in state["positions"]["positions"]:
                pdd = p.get("position_details", {})
                if pdd.get("strategy_id") != "triad" or pdd.get("status") != "ACTIVE":
                    continue
                open_syms.add(p.get("instrument_details", {}).get("symbol", ""))
                if p.get("instrument_details", {}).get("option_type") == "CE":
                    open_bull += 1
                else:
                    open_bear += 1
    except (KeyError, TypeError):
        pass

    # Emitted-but-not-yet-visible entries also count as open (fixes the
    # duplicate-entry race seen 2026-07-16: ICICIBANK/HDFCBANK double fires
    # while the first order sat in the worker queue).
    pending = tracker.setdefault("pending", {})
    for s in list(pending):
        if s in open_syms or now - pending[s] > 90:
            del pending[s]
    open_syms |= set(pending)

    # Regimes are consumed as EVENTS, not states. This is v3 entry (the six-
    # sign core + Qualified-Ignition qualifiers in triad.compute_snapshot),
    # with ONE light assurance touch: a CONFIRM must hold for TWO consecutive
    # scans before it fires (the "confirmed" part), which removes one-tick
    # flickers without filtering hard. There is deliberately NO extra
    # net-flow-rising / conviction gate — those over-filtered v4 and dropped
    # good scalps; the six signs already ARE the conviction, and the exit
    # rework is what makes each capture worth taking.
    #  - A TRAP episode fires once; it re-arms only after the episode ends.
    prev_regime  = tracker.get("prev_regime", {})
    prev_regime2 = tracker.get("prev_regime2", {})
    trap_used    = tracker.setdefault("trap_used", {})
    counts       = tracker.setdefault("entry_counts", {})

    bull_c, bear_c = [], []
    for sym, r in snap.items():
        reg = r["regime"]
        if not reg.startswith("TRAP"):
            trap_used.pop(sym, None)   # episode over → re-arm
        if sym in open_syms or (not allow_re and sym in traded):
            continue
        if max_per_sym > 0 and counts.get(sym, 0) >= max_per_sym:
            continue
        # v3 semantics restored: CONFIRM fires the scan unanimity FORMS.
        # The 2-consecutive-scan requirement added 2026-07-25 structurally
        # killed this path (v3's qualifiers are single-scan EVENTS - a wall
        # breach is true on exactly the crossing tick and cannot be true twice
        # running), producing 0 CONFIRM entries across four sessions.
        if confirm_on and reg == "CONFIRM_BULL" and prev_regime.get(sym) != "CONFIRM_BULL":
            bull_c.append((sym, r, "CONFIRM"))
        elif confirm_on and reg == "CONFIRM_BEAR" and prev_regime.get(sym) != "CONFIRM_BEAR":
            bear_c.append((sym, r, "CONFIRM"))
        elif trap_on and reg == "TRAP_CE_FIRE" and not trap_used.get(sym):
            bull_c.append((sym, r, "TRAP"))
        elif trap_on and reg == "TRAP_PE_FIRE" and not trap_used.get(sym):
            bear_c.append((sym, r, "TRAP"))
    tracker["prev_regime2"] = dict(prev_regime)
    tracker["prev_regime"]  = {sym: r["regime"] for sym, r in snap.items()}

    # Cross-sectional selection: highest continuation-quality score first
    # (efficiency z + breach/frontier bonuses), fill remaining slots.
    key = lambda t: float(t[1].get("q_score") or 0)
    picks = [(s, r, k, "CE") for s, r, k in sorted(bull_c, key=key, reverse=True)[:max(0, max_bull - open_bull)]] \
          + [(s, r, k, "PE") for s, r, k in sorted(bear_c, key=key, reverse=True)[:max(0, max_bear - open_bear)]]

    for sym, r, kind, side in picks:
        category = "GAINER" if side == "CE" else "LOSER"
        decision = evaluate_bootstrap_entry(state, sym, category,
                                            strategy_id="triad", forced_side=side)
        bias_data = {
            "direction": decision.direction, "mode": "triad_" + kind.lower(),
            "change_pct": float(r.get("change_pct") or 0), "strength": float(r.get("q_score") or 0),
            "bias_calculation": {
                "regime": r["regime"], "entry_kind": kind,
                "spot": r["spot"], "vwap": r["vwap"], "rank": r["rank"],
                "rank_vel": r["rank_vel"], "nd": r["nd"], "dv": r["dv"], "da": r["da"],
                "eff_z": r.get("eff_z"), "z_slope": r.get("z_slope"),
                "q_score": r.get("q_score"),
                "frontier": bool(r.get("frontier_bull") if side == "CE" else r.get("frontier_bear")),
                "commitment": bool(r.get("commit_bull") if side == "CE" else r.get("commit_bear")),
                "wall_breach": bool(r.get("breach_bull") if side == "CE" else r.get("breach_bear")),
                "floor_forming": r["floor"], "ceiling_forming": r["ceiling"],
            },
        }
        evt = {"timestamp": now, "nd": r["nd"], "dv": r["dv"], "da": r["da"],
               "side": side, "regime": r["regime"]}

        if decision.passed:
            guard_cfg = state["config"]["strategy"].get("entry_filters", {}).get("stale_tick_guard", {})
            with state["locks"]["market_data"]:
                feed_ts  = state["market_data"].get("_feed_ts", 0)
                stock_md = dict(state["market_data"]["stocks"].get(sym, {}))
            ok, reason, _ = entry_data_is_valid(decision.option, stock_md, feed_ts, guard_cfg)
            if not ok:
                _write_rejected_csv(state, sym, category, evt,
                                    f"STALE_TICK:{reason}", snapshots_path,
                                    strategy_id="triad")
                continue
            signal = _build_signal(sym, category, decision, evt, now,
                                   is_bootstrap=False, bias_data=bias_data,
                                   strategy_id="triad")
            _emit_signal(state, signal)
            _write_signal_csv(state, signal, snapshots_path)
            traded.add(sym)
            open_syms.add(sym)
            pending[sym] = now                       # counts as open until visible
            counts[sym] = counts.get(sym, 0) + 1     # per-symbol daily budget
            # Thesis line: the level that ignited the trade. For a breach entry
            # the breached wall strike; otherwise the frontier price at entry.
            # Falling back through it = thesis dead (structural stop).
            level = float(r.get("ce_wall") or 0) if (side == "CE" and r.get("breach_bull")) else \
                    float(r.get("pe_wall") or 0) if (side == "PE" and r.get("breach_bear")) else \
                    float(r.get("spot") or 0)
            tracker.setdefault("ignition", {})[sym] = {"side": side, "level": level}
            if kind == "TRAP":
                trap_used[sym] = True                # one fire per episode
            if side == "CE":
                open_bull += 1
            else:
                open_bear += 1
            _log.info(f"TRIAD {kind} {sym} → {side} (regime={r['regime']}, "
                      f"dv={r.get('dv')}, rank={r.get('rank')})")
        else:
            with state["locks"]["signals"]:
                state["signals"]["stats"]["total_rejected"] += 1
            _write_rejected_csv(state, sym, category, evt,
                                decision.reject_reason, snapshots_path,
                                strategy_id="triad")

    tracker["traded"] = sorted(traded)
    _triad_exits(state, snap, now, tracker)


def _triad_exits(state: dict, snap: dict, now: float, tracker: dict) -> None:
    # v4 exits — exactly TWO signal exits, both keyed to LEVELS/STRUCTURE,
    # never to per-tick derivatives (dv flips sign on nearly every scan for
    # thin option flow; keying an exit to it produced 2-6s holds that cut a
    # +56% MFE trade at +4% on 2026-07-23):
    #   1. Thesis break — spot back through the ignition level (the breached
    #      wall strike, or the frontier price that fired the entry). A price
    #      level derived from the trade's own event, not a % or a clock.
    #   2. Premium divergence — spot keeps making favorable extremes while
    #      the option's own premium fails to follow (2 consecutive): the
    #      options market is fading the move; exit into strength.
    # Signal exits respect exit.min_hold_seconds (a v2-era config key the v3
    # stamper silently ignored — that was a bug). Hard SL / trailing / EOD
    # run in the position monitor from second zero and are never delayed.
    exit_cfg  = registry.strategy_cfg(state, "triad").get("exit", {})
    on_thesis = bool(exit_cfg.get("exit_on_thesis_break", True))
    on_pdiv   = bool(exit_cfg.get("exit_on_premium_divergence", True))
    min_hold  = float(exit_cfg.get("min_hold_seconds", 0) or 0)
    # Both signal exits get a NOISE BUFFER so they fire on a real break, not on
    # a single tick of spread/quote bounce (2026-07-24: thesis break fired at
    # spot 0.07% below entry, premium divergence at 0.13% off the high — both
    # were quote noise, and min_hold then held the dead trade 5 min before
    # dumping it red). Buffers are % and configurable.
    mom_scans  = int(exit_cfg.get("momentum_grace_scans", 45) or 0)
    mom_mfe    = float(exit_cfg.get("momentum_min_mfe_pct", 2.0) or 0)
    thesis_buf = float(exit_cfg.get("thesis_break_buffer_pct", 0.25) or 0) / 100.0
    pdiv_dd    = float(exit_cfg.get("premium_div_drawdown_pct", 3.0) or 0) / 100.0
    pdiv_scans = int(exit_cfg.get("premium_div_min_scans", 3) or 1)
    if not (on_thesis or on_pdiv):
        return
    ignition = tracker.setdefault("ignition", {})
    ex_track = tracker.setdefault("exit_track", {})
    try:
        with state["locks"]["positions"]:
            active_syms = set()
            for pos in state["positions"]["positions"]:
                pdd = pos.get("position_details", {})
                if pdd.get("strategy_id") != "triad" or pdd.get("status") != "ACTIVE":
                    continue
                sym  = pos.get("instrument_details", {}).get("symbol", "")
                side = pos.get("instrument_details", {}).get("option_type", "")
                active_syms.add(sym)
                if pos.get("exit_details", {}).get("trigger") is not None:
                    continue
                r = snap.get(sym)
                if r is None:
                    continue
                spot = float(r.get("spot") or 0)
                stats = pos.get("position_stats", {})
                # Mark at MID (set by monitor_position); fall back to LTP.
                opt  = float(stats.get("current_mark") or stats.get("current_ltp") or 0)
                held = float(stats.get("holding_time_seconds") or 0)

                # Track favorable spot extreme + option premium high since
                # entry (needed regardless of min_hold so the reference is
                # honest from the first scans).
                t = ex_track.setdefault(sym, {"ext": spot, "opt_hi": opt, "div": 0})
                new_ext = (spot > t["ext"]) if side == "CE" else (spot < t["ext"])
                if new_ext:
                    t["ext"] = spot
                if opt > 0 and opt >= t["opt_hi"]:
                    t["opt_hi"] = opt
                    t["div"] = 0            # premium confirmed the move (new high)
                elif new_ext and opt > 0 and opt < t["opt_hi"] * (1.0 - pdiv_dd):
                    t["div"] += 1           # spot advanced, premium MEANINGFULLY behind

                # RAPID-MOMENTUM ASSURANCE: TRIAD enters on ignition, so a
                # real ignition shows favourable progress QUICKLY. If the trade
                # has not printed at least momentum_min_mfe_pct within
                # momentum_grace_scans scans the ignition failed - leave now
                # rather than holding a dead position to min_hold (2026-07-27:
                # 12 trades sat the full 300s and were then dumped red).
                t["scans"] = t.get("scans", 0) + 1
                mfe = float(stats.get("max_favorable_move") or 0)
                if mom_scans > 0 and t["scans"] >= mom_scans and mfe < mom_mfe:
                    exd = pos["exit_details"]
                    exd["trigger"] = "TRIAD_EXIT"
                    exd["trigger_time_epoch"] = now
                    exd["trigger_price"] = opt
                    _log.info("TRIAD exit stamped: %s %s - ignition failed "
                              "(MFE %.2f%% < %.2f%% after %d scans)"
                              % (sym, side, mfe, mom_mfe, t["scans"]))
                    continue

                if held < min_hold:
                    continue                # grace period for SIGNAL exits only

                ign   = ignition.get(sym) or {}
                level = float(ign.get("level") or 0)
                flipped = False
                if on_thesis and level > 0 and spot > 0 and (
                        (side == "CE" and spot < level * (1.0 - thesis_buf)) or
                        (side == "PE" and spot > level * (1.0 + thesis_buf))):
                    flipped, why = True, f"thesis break (spot {spot:.2f} vs ignition {level:.2f})"
                elif on_pdiv and t["div"] >= pdiv_scans:
                    flipped, why = True, ("premium divergence (spot advancing, "
                                          f"option {opt:.2f} < high {t['opt_hi']:.2f})")
                if flipped:
                    exd = pos["exit_details"]
                    exd["trigger"] = "TRIAD_EXIT"
                    exd["trigger_time_epoch"] = now
                    exd["trigger_price"] = opt
                    _log.info(f"TRIAD exit stamped: {sym} {side} — {why}")
            # Drop per-position state for symbols no longer active.
            for s in list(ignition):
                if s not in active_syms and s not in tracker.get("pending", {}):
                    del ignition[s]
            for s in list(ex_track):
                if s not in active_syms:
                    del ex_track[s]
    except Exception as e:
        _log.warning(f"triad exit stamping failed: {e}")


# ---------------------------------------------------------------------------
# ODC (S6) - Opening Drive Capture, "the new bootstrap"
# ---------------------------------------------------------------------------

def _odc_prem_delta(state: dict, tracker: dict, mo_epoch: float) -> dict:
    """Per-symbol (d_ce, d_pe): premium change summed over FRESH legs only.

    Each leg is baselined at ITS OWN first post-open tick, not at a shared
    scan-1 snapshot. This is deliberate:
      * illiquid strikes carry stale pre-open prints - baselining the raw
        chain sum would bake those into the reference;
      * the subscribed leg set can change inside the window - a new leg
        appearing would look like a premium jump on a summed baseline.
    Per-leg baselines make the measure stale-proof and composition-safe: a
    leg contributes 0 until it has moved from its own first real print.
    """
    legbase = tracker.setdefault("leg_base", {})
    out = {}
    with state["locks"]["market_data"]:
        options = state["market_data"]["options"]
        for sym, chains in options.items():
            d_ce = d_pe = 0.0
            for side in ("CE", "PE"):
                acc = 0.0
                for strike, leg in chains.get(side, {}).items():
                    ltpc = leg.get("ltpc", {}) or {}
                    ltp = float(ltpc.get("ltp", 0) or 0)
                    if ltp <= 0:
                        continue
                    if not _tick_is_fresh(ltpc.get("ltt", 0), mo_epoch):
                        continue          # stale print - never counted
                    key = (sym, side, strike)
                    b = legbase.get(key)
                    if b is None:
                        legbase[key] = ltp   # first fresh print = this leg's base
                        continue             # contributes 0 on its baseline scan
                    acc += ltp - b
                if side == "CE":
                    d_ce = acc
                else:
                    d_pe = acc
            out[sym] = (d_ce, d_pe)
    return out


def _process_odc(state: dict) -> None:
    # Observes all 50 stocks live inside the entry window after market open
    # and enters only candidates that LOCK: cross-sectional momentum gates
    # (efficiency / displacement / flow intensity all above the field) AND
    # three-vote direction unanimity AND scan persistence. Event-driven -
    # a candidate fires the scan it locks (earliest ~3-5s). If nothing
    # qualifies before the window closes, ODC trades nothing that day.
    if not registry.is_enabled(state, "odc"):
        return
    sstate  = state["strategy"]["state"]
    tracker = sstate.setdefault("odc_tracker", {"entered": [], "done": False,
                                                "last_run": 0.0})
    now = time.time()
    if now - float(tracker.get("last_run", 0)) < 1.0:   # ~1s scan cadence
        return
    tracker["last_run"] = now

    entry_cfg  = registry.strategy_cfg(state, "odc").get("entry", {})
    window     = float(entry_cfg.get("entry_window_seconds", 60) or 60)
    min_scans  = int(entry_cfg.get("min_confirm_scans", 3) or 1)
    max_stocks = int(entry_cfg.get("max_stocks", 3) or 0)

    now_ist = datetime.now(_IST)
    mo = state.get("config", {}).get("market", {}).get("market_open", "09:15:00")
    try:
        h, m, sec = (int(x) for x in mo.split(":"))
        open_t = now_ist.replace(hour=h, minute=m, second=sec, microsecond=0)
    except Exception:
        open_t = now_ist.replace(hour=9, minute=15, second=0, microsecond=0)
    ssos = (now_ist - open_t).total_seconds()
    mo_epoch = open_t.timestamp()

    # Exits run for the whole session, not just inside the window.
    _odc_exits(state, now, tracker)

    if ssos < 0:
        return

    # The SCAN runs all session so the screener is always live and truthful.
    # Only ENTRIES are window/latch-gated below. (Pre-v2 the done-latch also
    # froze the scan, so /screener/odc silently served a days-old snapshot —
    # observed 2026-07-22/23 still showing Jul-20 09:15:59.)
    with state["locks"]["market_data"]:
        stocks = {sym: {"ltp": d.get("ltp"), "open": d.get("open"),
                        "prev_close": d.get("prev_close"),
                        "volume": d.get("volume")}
                  for sym, d in state["market_data"]["stocks"].items()}
        flow = {sym: {"dv": r.get("dv")} for sym, r in
                state["market_data"].get("option_flow", {}).get("rows", {}).items()}
    prem_delta = _odc_prem_delta(state, tracker, mo_epoch)

    min_eff = float(entry_cfg.get("min_efficiency", 0.65) or 0)
    scan = odc_mod.compute_scan(stocks, flow, prem_delta, tracker, min_scans, min_eff)
    state["strategy"]["odc_snapshot"] = {"ts": now, "ssos": round(ssos, 1),
                                         "rows": scan}
    if not scan or tracker.get("done"):
        return
    if ssos > window:
        tracker["done"] = True
        _log.info("ODC window closed (%.0fs) - entries taken: %d"
                  % (window, len(tracker.get("entered", []))))
        return

    entered = set(tracker.get("entered", []))
    slots = max(0, max_stocks - len(entered))
    if slots <= 0:
        return
    locked = sorted((r for r in scan.values()
                     if r["locked"] and r["symbol"] not in entered),
                    key=lambda r: -float(r.get("q_score") or 0))[:slots]
    snapshots_path = state["config"]["paths"]["snapshots"]

    for r in locked:
        sym  = r["symbol"]
        side = "CE" if r["direction"] > 0 else "PE"
        category = "GAINER" if side == "CE" else "LOSER"
        decision = evaluate_bootstrap_entry(state, sym, category,
                                            strategy_id="odc", forced_side=side)
        bias_data = {
            "direction": decision.direction, "mode": "odc_votes",
            "change_pct": float(r.get("ret_pct") or 0),
            "strength": float(r.get("q_score") or 0),
            "bias_calculation": {
                "entry_kind": "ODC_LOCK", "votes": list(r.get("votes") or ()),
                "eff": r.get("eff"), "eff_z": r.get("eff_z"),
                "ret_z": r.get("ret_z"), "dv_z": r.get("dv_z"),
                "prem_div": r.get("prem_div"), "streak": r.get("streak"),
                "q_score": r.get("q_score"), "open_price": r.get("open"),
                "seconds_since_open": round(ssos, 1),
            },
        }
        evt = {"timestamp": now, "side": side, "regime": "ODC_LOCK",
               "dv": r.get("dv"), "nd": None, "da": None}

        if decision.passed:
            guard_cfg = state["config"]["strategy"].get("entry_filters", {}).get("stale_tick_guard", {})
            with state["locks"]["market_data"]:
                feed_ts  = state["market_data"].get("_feed_ts", 0)
                stock_md = dict(state["market_data"]["stocks"].get(sym, {}))
            ok, reason, _ = entry_data_is_valid(decision.option, stock_md, feed_ts, guard_cfg)
            if not ok:
                _write_rejected_csv(state, sym, category, evt,
                                    "STALE_TICK:" + str(reason), snapshots_path,
                                    strategy_id="odc")
                continue
            signal = _build_signal(sym, category, decision, evt, now,
                                   is_bootstrap=False, bias_data=bias_data,
                                   strategy_id="odc")
            _emit_signal(state, signal)
            _write_signal_csv(state, signal, snapshots_path)
            entered.add(sym)   # also the pending guard - no duplicate fires
            _log.info("ODC LOCK %s -> %s @ +%.0fs (q=%s votes=%s eff_z=%s)"
                      % (sym, side, ssos, r.get("q_score"), r.get("votes"),
                         r.get("eff_z")))
        else:
            with state["locks"]["signals"]:
                state["signals"]["stats"]["total_rejected"] += 1
            _write_rejected_csv(state, sym, category, evt,
                                decision.reject_reason, snapshots_path,
                                strategy_id="odc")
    tracker["entered"] = sorted(entered)


def _odc_exits(state: dict, now: float, tracker: dict = None) -> None:
    # v2 exits — TWO signal exits, deliberately LOOSE (ODC rides violent
    # opening momentum; a tight exit clips exactly the burst it is there to
    # capture). Both keyed to LEVELS, never per-tick derivatives.
    #   1. Drive break — spot back through its session OPEN, minus an
    #      OPENING-VOLATILITY buffer. The open minutes are the most volatile
    #      of the day and ODC's best entries DIP below the open before they
    #      rip (dip-then-rip); a bare "spot < open" exit would stop those out
    #      at the worst moment. The buffer scales with the stock's own opening
    #      range, so a normal opening wiggle is tolerated and only a genuine
    #      full reversal (dip deeper than the open's own volatility) exits.
    #   2. Premium divergence — spot makes new favorable extremes while the
    #      option's premium gives back a MEANINGFUL amount from its high, held
    #      for several scans. Exit into strength, not on quote noise.
    # SL / trailing / EOD run in the position monitor from fill.
    exit_cfg = registry.strategy_cfg(state, "odc").get("exit", {})
    on_drive = bool(exit_cfg.get("exit_on_drive_break",
                                 exit_cfg.get("exit_on_thesis_break", True)))
    on_pdiv  = bool(exit_cfg.get("exit_on_premium_divergence", True))
    drive_min = float(exit_cfg.get("drive_break_buffer_pct", 0.5) or 0) / 100.0
    drive_vm  = float(exit_cfg.get("drive_break_vol_mult", 0.5) or 0)
    pdiv_dd   = float(exit_cfg.get("premium_div_drawdown_pct", 5.0) or 0) / 100.0
    pdiv_scans = int(exit_cfg.get("premium_div_min_scans", 4) or 1)
    if not (on_drive or on_pdiv):
        return
    ex_track = tracker.setdefault("exit_track", {}) if tracker is not None else {}
    try:
        with state["locks"]["positions"]:
            todo = [p for p in state["positions"]["positions"]
                    if p.get("position_details", {}).get("strategy_id") == "odc"
                    and p.get("position_details", {}).get("status") == "ACTIVE"
                    and p.get("exit_details", {}).get("trigger") is None]
        if not todo:
            for s in list(ex_track):
                del ex_track[s]
            return
        with state["locks"]["market_data"]:
            stocks = {sy: (d.get("ltp"), d.get("open")) for sy, d in
                      state["market_data"]["stocks"].items()}
        active = set()
        with state["locks"]["positions"]:
            for pos in todo:
                sym  = pos.get("instrument_details", {}).get("symbol", "")
                side = pos.get("instrument_details", {}).get("option_type", "")
                active.add(sym)
                ltp, opn = stocks.get(sym, (None, None))
                spot = float(ltp or 0); opn = float(opn or 0)
                stats = pos.get("position_stats", {})
                opt  = float(stats.get("current_mark") or stats.get("current_ltp") or 0)

                t = ex_track.setdefault(sym, {"ext": spot, "opt_hi": opt, "div": 0,
                                              "hi": spot, "lo": spot})
                if spot > 0:
                    t["hi"] = max(t.get("hi", spot), spot)
                    t["lo"] = min(t.get("lo", spot), spot)
                new_ext = (spot > t["ext"]) if side == "CE" else (spot < t["ext"])
                if new_ext:
                    t["ext"] = spot
                if opt > 0 and opt >= t["opt_hi"]:
                    t["opt_hi"] = opt
                    t["div"] = 0            # premium confirmed the move (new high)
                elif new_ext and opt > 0 and opt < t["opt_hi"] * (1.0 - pdiv_dd):
                    t["div"] += 1           # spot advanced, premium MEANINGFULLY behind

                # Opening-volatility buffer: tolerate a dip proportional to the
                # position's own realized range, floored at drive_min.
                op_range = ((t["hi"] - t["lo"]) / opn) if opn > 0 else 0.0
                drive_buf = max(drive_min, drive_vm * op_range)

                flipped = False
                why = ""
                if on_drive and spot > 0 and opn > 0 and (
                        (side == "CE" and spot < opn * (1.0 - drive_buf)) or
                        (side == "PE" and spot > opn * (1.0 + drive_buf))):
                    flipped = True
                    why = "drive break (spot %.2f vs open %.2f -%.2f%%)" % (
                        spot, opn, drive_buf * 100)
                elif on_pdiv and t["div"] >= pdiv_scans:
                    flipped = True
                    why = ("premium divergence (spot advancing, option "
                           "%.2f < high %.2f)" % (opt, t["opt_hi"]))
                if flipped:
                    exd = pos["exit_details"]
                    exd["trigger"] = "ODC_EXIT"
                    exd["trigger_time_epoch"] = now
                    exd["trigger_price"] = opt
                    _log.info("ODC exit stamped: %s %s - %s" % (sym, side, why))
        for s in list(ex_track):
            if s not in active:
                del ex_track[s]
    except Exception as e:
        _log.warning("odc exit stamping failed: %s" % e)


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
    bias_data:    dict = None,
    strategy_id:  str = None,
) -> dict:
    current_time = time.time()
    signal_id    = f"SIG_{int(current_time * 1000)}_{symbol}"
    option       = decision.option
    ltp          = option.get("ltpc", {}).get("ltp", 0.0)

    if not strategy_id:
        strategy_id = "bootstrap" if is_bootstrap else "leaderboard_overtake"

    return {
        "signal_id":             signal_id,
        "strategy_id":           strategy_id,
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
            "strategy_id":           signal.get("strategy_id", ""),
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
    snapshots_path: str,
    strategy_id:    str = "",
) -> None:
    try:
        filepath    = Path(snapshots_path) / "signals_summary.csv"
        exists      = filepath.exists()
        now         = time.time()
        option_type = "CE" if category == "GAINER" else "PE"

        row = {
            "signal_id":             f"REJ_{int(now * 1000)}_{symbol}",
            "strategy_id":           strategy_id,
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
        "strategy_id":              sig.get("strategy_id", ""),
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


