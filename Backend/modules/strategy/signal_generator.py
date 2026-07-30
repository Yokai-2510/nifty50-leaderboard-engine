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
                # volume_overtake retired 2026-07-15 - superseded by TRIAD.
                # TRAP retired 2026-07-30: 3/19 directionally correct on a
                # trending session, worse than random. Its entire lifetime
                # profit came from one mean-reverting day.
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
# Shared helpers for the ranked strategies
# ---------------------------------------------------------------------------

def _seconds_since_open(state: dict, now: float) -> float:
    # Seconds since the configured market open, in IST. Negative before open.
    now_ist = datetime.now(_IST)
    mo = state.get("config", {}).get("market", {}).get("market_open", "09:15:00")
    try:
        h, m, sec = (int(x) for x in str(mo).split(":"))
        open_t = now_ist.replace(hour=h, minute=m, second=sec, microsecond=0)
    except (ValueError, TypeError):
        open_t = now_ist.replace(hour=9, minute=15, second=0, microsecond=0)
    return (now_ist - open_t).total_seconds()


def _strategy_capacity(state: dict, tracker: dict, strategy_id: str,
                       now: float) -> tuple:
    # (open_syms, open_bull, open_bear) for one strategy.
    #
    # Emitted-but-not-yet-visible entries count as OPEN. Without that, a signal
    # sitting in the worker queue lets the next scan fire the same symbol again
    # (observed 2026-07-16: ICICIBANK/HDFCBANK double fires).
    open_syms, open_bull, open_bear = set(), 0, 0
    try:
        with state["locks"]["positions"]:
            for p in state["positions"]["positions"]:
                pdd = p.get("position_details", {})
                if pdd.get("strategy_id") != strategy_id or pdd.get("status") != "ACTIVE":
                    continue
                idd = p.get("instrument_details", {})
                open_syms.add(idd.get("symbol", ""))
                if idd.get("option_type") == "CE":
                    open_bull += 1
                else:
                    open_bear += 1
    except (KeyError, TypeError):
        pass
    pending = tracker.setdefault("pending", {})
    for s in list(pending):
        if s in open_syms or now - float(pending[s] or 0) > 90:
            del pending[s]
    open_syms |= set(pending)
    return open_syms, open_bull, open_bear


def _emit_ranked_entry(state: dict, strategy_id: str, sym: str, side: str,
                       row: dict, kind: str, extra_bias: dict, now: float,
                       snapshots_path: str) -> bool:
    # Shared emit path for TRIAD and ODC. Returns True when a signal was sent.
    #
    # The strike is FORCED to the one the cost gate priced. Letting
    # select_instrument re-derive it from strike_reference/strike_offset would
    # mean the gate approves one strike and the platform buys another, so the
    # expected return the trade was justified by would not be the trade's.
    pick = row.get("strike_pick") or {}
    forced_strike = pick.get("strike_key", pick.get("strike"))
    category = "GAINER" if side == "CE" else "LOSER"
    decision = evaluate_bootstrap_entry(state, sym, category,
                                        strategy_id=strategy_id,
                                        forced_side=side,
                                        forced_strike=forced_strike)
    bias_calc = {
        "entry_kind": kind,
        "score": row.get("score"), "score_pct": row.get("score_pct"),
        "rank": row.get("rank"),
        "F1_tape": row.get("F1"), "F2_participation": row.get("F2"),
        "F3_book": row.get("F3"), "F4_options": row.get("F4"),
        "efficiency": row.get("eff"), "participation": row.get("part"),
        "impact": row.get("impact"), "premium_leadership": row.get("plead"),
        "spot": row.get("spot"), "veto": row.get("veto"),
        "expected_return_pct": pick.get("expected_return_pct"),
        "round_trip_cost_pct": pick.get("rt_cost_pct"),
        "strike_spread_pct": pick.get("spread_pct"),
        "chosen_strike": pick.get("strike"),
        "delta": pick.get("delta"),
        # True when the feed supplied no delta and a moneyness estimate was
        # used. The expected return above is only as good as this.
        "delta_estimated": bool(pick.get("delta_estimated")),
    }
    bias_calc.update(extra_bias or {})
    bias_data = {
        "direction": decision.direction,
        "mode": strategy_id + "_" + kind.lower(),
        "change_pct": float(row.get("ret_w") or 0),
        "strength": float(row.get("score") or 0),
        "bias_calculation": bias_calc,
    }
    evt = {"timestamp": now, "side": side, "regime": kind,
           "nd": row.get("nd"), "dv": None, "da": None}

    if not decision.passed:
        with state["locks"]["signals"]:
            state["signals"]["stats"]["total_rejected"] += 1
        _write_rejected_csv(state, sym, category, evt, decision.reject_reason,
                            snapshots_path, strategy_id=strategy_id)
        return False

    guard_cfg = state["config"]["strategy"].get("entry_filters", {}).get("stale_tick_guard", {})
    with state["locks"]["market_data"]:
        feed_ts  = state["market_data"].get("_feed_ts", 0)
        stock_md = dict(state["market_data"]["stocks"].get(sym, {}))
    ok, reason, _ = entry_data_is_valid(decision.option, stock_md, feed_ts, guard_cfg)
    if not ok:
        _write_rejected_csv(state, sym, category, evt, "STALE_TICK:" + str(reason),
                            snapshots_path, strategy_id=strategy_id)
        return False

    signal = _build_signal(sym, category, decision, evt, now,
                           is_bootstrap=False, bias_data=bias_data,
                           strategy_id=strategy_id)
    _emit_signal(state, signal)
    _write_signal_csv(state, signal, snapshots_path)
    return True


# ---------------------------------------------------------------------------
# TRIAD (S5) — pullback continuation
# ---------------------------------------------------------------------------

def _process_triad(state: dict) -> None:
    # Buys options on a stock already in an established directional leg, at the
    # moment that leg RESUMES after a healthy pause.
    #
    # An ATM option returns roughly 10% for a 1% underlying move, so a stock
    # travelling 3% offers several sufficient entries. Entering late WITH
    # confirmation therefore beats entering early on prediction: the leverage
    # already supplies the return from the remaining move, while precision is
    # what protects against the ~2.5% round-trip cost.
    #
    # Selection is a PERCENTILE RANK of a composite over four independent
    # signal families (strategy/scoring.py), never a chain of mandatory
    # conditions — each additional AND multiplies the surviving population down
    # and ends up selecting whoever satisfied every gate at once, which is
    # close to uncorrelated with the size of the subsequent move. That is what
    # the six-sign unanimity design got wrong.
    sstate  = state["strategy"]["state"]
    tracker = sstate.setdefault("triad_tracker", {"traded": [], "last_run": 0.0})
    now     = time.time()
    last    = float(tracker.get("last_run", 0) or 0)
    if now - last < 1.0:                 # ~1s scan cadence, not the 50ms loop
        return
    tracker["last_run"] = now

    cfg       = registry.strategy_cfg(state, "triad")
    entry_cfg = dict(cfg.get("entry", {}) or {})
    snap = triad_mod.compute_snapshot(state, tracker, entry_cfg, now=now)
    # Publish for the screener even when the strategy is disabled, so the screen
    # always shows exactly what the strategy sees.
    state["strategy"]["triad_snapshot"] = {"ts": now, "rows": snap}

    # Exits run even when the strategy is disabled: positions already open must
    # still be managed. (Previously a mid-session disable orphaned them to the
    # position monitor's hard stops alone.)
    _triad_exits(state, snap, now, tracker)

    if not registry.is_enabled(state, "triad") or not snap:
        return

    max_bull    = int(entry_cfg.get("max_bullish_stocks", 3) or 0)
    max_bear    = int(entry_cfg.get("max_bearish_stocks", 3) or 0)
    max_per_sym = int(entry_cfg.get("max_entries_per_symbol", 3) or 0)
    max_daily   = int(entry_cfg.get("max_entries_per_day", 0) or 0)
    allow_re    = bool(entry_cfg.get("allow_reentry", True))
    breakout_on = bool(entry_cfg.get("breakout_enabled", True))
    nd_top      = float(entry_cfg.get("nd_confidence_floor", 0) or 0)

    traded = set(tracker.get("traded", []))
    counts = tracker.setdefault("entry_counts", {})
    day_n  = int(tracker.get("entries_today", 0) or 0)
    if max_daily and day_n >= max_daily:
        return

    snapshots_path = state["config"]["paths"]["snapshots"]
    open_syms, open_bull, open_bear = _strategy_capacity(state, tracker, "triad", now)

    bull, bear = [], []
    for sym, r in snap.items():
        resume = bool(r.get("entry_ready"))
        brk    = bool(r.get("breakout_ready")) and breakout_on
        if not (resume or brk):
            continue
        if sym in open_syms or (not allow_re and sym in traded):
            continue
        if max_per_sym > 0 and counts.get(sym, 0) >= max_per_sym:
            continue
        kind = "RESUME" if resume else "BREAKOUT"
        (bull if (r.get("dir") or 0) > 0 else bear).append((sym, r, kind))

    # RESUME outranks BREAKOUT regardless of score. The pullback entry has a
    # tighter structural stop and a better fill; the breakout path is only a
    # concession for legs that never pause. Ranking by score alone let a
    # breakout consume the slot a resumption would have used, and since a
    # breakout arms while the leg is still running it always got there first.
    key = lambda t: (0 if t[2] == "RESUME" else 1,
                     -float(t[1].get("score") or 0))
    picks = [(s, r, k, "CE") for s, r, k in
             sorted(bull, key=key)[:max(0, max_bull - open_bull)]] \
          + [(s, r, k, "PE") for s, r, k in
             sorted(bear, key=key)[:max(0, max_bear - open_bear)]]

    for sym, r, kind, side in picks:
        if max_daily and day_n >= max_daily:
            break
        extra = {
            "state": r.get("state"),
            "leg_origin": r.get("leg_origin"),
            "leg_extreme": r.get("leg_extreme"),
            "pullback_extreme": r.get("pb_extreme"),
            "pullback_volume_lighter": r.get("pb_vol_ok"),
            "atr_leg_pct": r.get("atr_leg"),
            # Recorded for observability only — configured sizing is unchanged.
            "confidence": triad_mod.confidence(r, nd_top),
        }
        if not _emit_ranked_entry(state, "triad", sym, side, r, kind, extra,
                                  now, snapshots_path):
            continue

        traded.add(sym)
        open_syms.add(sym)
        tracker.setdefault("pending", {})[sym] = now
        counts[sym] = counts.get(sym, 0) + 1
        day_n += 1
        # One entry per episode: the symbol cannot re-fire until its score has
        # genuinely cooled. Without this a ranked system re-enters the same move
        # repeatedly and compounds one wrong read.
        triad_mod.mark_episode(tracker, sym)
        # Structural stop level, derived from the trade's own event: the
        # pullback extreme for a resumption (the low the move resumed from),
        # the leg origin for a breakout.
        level = float(r.get("pb_extreme") or 0) if kind == "RESUME" \
            else float(r.get("leg_origin") or 0)
        if level <= 0:
            level = float(r.get("spot") or 0)
        tracker.setdefault("levels", {})[sym] = {"side": side, "level": level}
        if side == "CE":
            open_bull += 1
        else:
            open_bear += 1
        _log.info("TRIAD %s %s -> %s (score=%.3f pct=%.2f rank=%s ER=%s%% cost=%s%%)"
                  % (kind, sym, side, float(r.get("score") or 0),
                     float(r.get("score_pct") or 0), r.get("rank"),
                     (r.get("strike_pick") or {}).get("expected_return_pct"),
                     (r.get("strike_pick") or {}).get("rt_cost_pct")))

    tracker["traded"] = sorted(traded)
    tracker["entries_today"] = day_n


def _triad_exits(state: dict, snap: dict, now: float, tracker: dict) -> None:
    # Exactly TWO signal exits, both keyed to STRUCTURE, never to a per-tick
    # derivative. Thin option flow flips dv's sign on nearly every scan, and
    # keying an exit to it produced 2-6s holds that cut a +56% MFE trade at +4%
    # (2026-07-23).
    #
    #   1. Structure break — spot back through the level the entry was built
    #      on: the pullback extreme for a resumption, the leg origin for a
    #      breakout. If price is back below the low the move resumed from, the
    #      thing that was bought did not happen.
    #   2. Momentum collapse — the symbol's cross-sectional score AND its
    #      participation both fall away for several consecutive scans: the move
    #      has stopped being the market's business. Requires BOTH, and several
    #      scans, so a single quiet tick cannot trigger it.
    #
    # Deliberately absent: the "ignition failed" MFE-within-N-scans exit. It
    # demanded +2% inside ~46s against a ~1.9% spread and produced 36 trades
    # with 0 winners on 2026-07-27, firing before min_hold could apply.
    #
    # SL / trailing / target / EOD run in the position monitor from fill and are
    # never delayed by any of this.
    exit_cfg  = registry.strategy_cfg(state, "triad").get("exit", {}) or {}
    on_struct = bool(exit_cfg.get("exit_on_structure_break", True))
    on_fade   = bool(exit_cfg.get("exit_on_momentum_collapse", True))
    if not (on_struct or on_fade):
        return
    min_hold  = float(exit_cfg.get("min_hold_seconds", 0) or 0)
    buf       = float(exit_cfg.get("structure_break_buffer_pct", 0.25) or 0) / 100.0
    fade_pct  = float(exit_cfg.get("collapse_score_pct", 0.40) or 0)
    fade_part = float(exit_cfg.get("collapse_participation", 0.80) or 0)
    fade_n    = int(exit_cfg.get("collapse_min_scans", 5) or 1)

    levels = tracker.setdefault("levels", {})
    ex     = tracker.setdefault("exit_track", {})
    try:
        active = set()
        with state["locks"]["positions"]:
            for pos in state["positions"]["positions"]:
                pdd = pos.get("position_details", {})
                if pdd.get("strategy_id") != "triad" or pdd.get("status") != "ACTIVE":
                    continue
                idd  = pos.get("instrument_details", {})
                sym  = idd.get("symbol", "")
                side = idd.get("option_type", "")
                active.add(sym)
                if pos.get("exit_details", {}).get("trigger") is not None:
                    continue
                r = snap.get(sym)
                if r is None:
                    continue
                spot  = float(r.get("spot") or 0)
                stats = pos.get("position_stats", {})
                opt   = float(stats.get("current_mark") or stats.get("current_ltp") or 0)
                held  = float(stats.get("holding_time_seconds") or 0)
                d     = 1 if side == "CE" else -1

                # The fade counter must NOT accumulate during the grace
                # period. Score and participation are mechanically depressed
                # immediately after entry — the entry fires ON the resumption
                # burst and both revert as it passes — so a counter running from
                # entry is already satisfied the moment the grace expires, and
                # the exit fires on the very next scan. min_hold then is not a
                # grace period, it is a countdown to a pre-armed exit. Measured
                # 2026-07-30: 3 of 5 trades closed at exactly 61s, MFE 0.00%.
                t = ex.setdefault(sym, {"fade": 0})
                if held < min_hold:
                    t["fade"] = 0
                    continue             # grace for SIGNAL exits only
                sp   = float(r.get("score_pct") or 0)
                part = r.get("part")
                if sp < fade_pct and (part is None or part < fade_part):
                    t["fade"] = t.get("fade", 0) + 1
                else:
                    t["fade"] = 0

                lvl = float((levels.get(sym) or {}).get("level") or 0)
                why = ""
                if on_struct and lvl > 0 and spot > 0 and (
                        (d > 0 and spot < lvl * (1.0 - buf)) or
                        (d < 0 and spot > lvl * (1.0 + buf))):
                    why = "structure break (spot %.2f through level %.2f)" % (spot, lvl)
                elif on_fade and t.get("fade", 0) >= fade_n:
                    why = ("momentum collapse (score pct %.2f, participation %s, "
                           "%d scans)" % (sp, part, t["fade"]))
                if why:
                    exd = pos["exit_details"]
                    exd["trigger"] = "TRIAD_EXIT"
                    exd["trigger_time_epoch"] = now
                    exd["trigger_price"] = opt
                    _log.info("TRIAD exit stamped: %s %s - %s" % (sym, side, why))

        for s in list(levels):
            if s not in active and s not in tracker.get("pending", {}):
                del levels[s]
        for s in list(ex):
            if s not in active:
                del ex[s]
    except Exception as e:
        _log.warning("triad exit stamping failed: %s" % e)


# ---------------------------------------------------------------------------
# ODC (S6) — Opening Drive Capture
# ---------------------------------------------------------------------------

def _process_odc(state: dict) -> None:
    # Buys options on the few stocks whose opening move is a genuine,
    # participated, one-directional break out of the opening range.
    #
    # The opening auction leaves unfinished business: an unbalanced open leaves
    # residual demand that must transact in the first minutes of continuous
    # trading, and that transaction is what this trades.
    #
    # Separate from TRIAD because session VWAP, session ATR and per-stock volume
    # baselines are not statistically meaningful in the first minutes — anything
    # anchored to them is measuring noise before ~09:30. ODC substitutes
    # references that ARE valid at the open (see strategy/odc.py) and hands the
    # session over at the window's end.
    #
    # The window is a DEADLINE, not a delay: a stock that qualifies at +20s is
    # entered at +20s.
    sstate  = state["strategy"]["state"]
    tracker = sstate.setdefault("odc_tracker", {"entered": [], "last_run": 0.0})
    now  = time.time()
    last = float(tracker.get("last_run", 0) or 0)
    if now - last < 1.0:
        return
    # Real elapsed time between scans, so volume RATES are correct even when the
    # loop stalls. Clamped: a first scan or a long stall must not divide by a
    # nonsense interval.
    dt = min(max(now - last, 0.2), 5.0) if last else 1.0
    tracker["last_run"] = now

    cfg       = registry.strategy_cfg(state, "odc")
    entry_cfg = dict(cfg.get("entry", {}) or {})
    ssos = _seconds_since_open(state, now)

    # The SCAN runs all session so the screener is always live and truthful.
    # Only ENTRIES are window-gated. (Pre-v2 a done-latch froze the scan too and
    # /screener/odc silently served a days-old snapshot for two sessions.)
    snap = odc_mod.compute_snapshot(state, tracker, entry_cfg, ssos, now=now, dt=dt)
    state["strategy"]["odc_snapshot"] = {"ts": now, "ssos": round(ssos, 1),
                                         "rows": snap}
    _odc_exits(state, snap, now, tracker)

    if not registry.is_enabled(state, "odc") or not snap or ssos < 0:
        return

    max_entries = int(entry_cfg.get("max_entries", 6) or 0)
    max_conc    = int(entry_cfg.get("max_concurrent", 3) or 0)
    max_per_dir = int(entry_cfg.get("max_per_direction", 2) or 0)
    nd_top      = float(entry_cfg.get("nd_confidence_floor", 0) or 0)

    entered = set(tracker.get("entered", []))
    if max_entries and len(entered) >= max_entries:
        return

    snapshots_path = state["config"]["paths"]["snapshots"]
    open_syms, open_bull, open_bear = _strategy_capacity(state, tracker, "odc", now)

    cands = sorted((r for r in snap.values()
                    if r.get("entry_ready") and r["symbol"] not in open_syms),
                   key=lambda r: -float(r.get("score") or 0))

    for r in cands:
        if max_entries and len(entered) >= max_entries:
            break
        if max_conc and (open_bull + open_bear) >= max_conc:
            break
        sym  = r["symbol"]
        side = "CE" if (r.get("dir") or 0) > 0 else "PE"
        if max_per_dir and (open_bull if side == "CE" else open_bear) >= max_per_dir:
            continue
        extra = {
            "or_high": r.get("or_hi"), "or_low": r.get("or_lo"),
            "or_width_pct": r.get("or_width_pct"),
            "escape": r.get("escape"), "break_direction": r.get("d_break"),
            "opening_volume_baseline": r.get("base_rate"),
            "seconds_since_open": round(ssos, 1),
            "confidence": odc_mod.confidence(r, nd_top),
        }
        if not _emit_ranked_entry(state, "odc", sym, side, r, "ODC_BREAK",
                                  extra, now, snapshots_path):
            continue

        entered.add(sym)
        open_syms.add(sym)
        tracker.setdefault("pending", {})[sym] = now
        odc_mod.mark_entry(tracker, sym)
        # Structural stop: the FAR side of the opening range. A long that trades
        # back through the range low has had its premise fully retraced.
        lvl = float(r.get("or_lo") or 0) if side == "CE" else float(r.get("or_hi") or 0)
        tracker.setdefault("levels", {})[sym] = {"side": side, "level": lvl}
        if side == "CE":
            open_bull += 1
        else:
            open_bear += 1
        _log.info("ODC BREAK %s -> %s @ +%.0fs (score=%.3f rank=%s part=%s "
                  "esc=%s ER=%s%%)"
                  % (sym, side, ssos, float(r.get("score") or 0), r.get("rank"),
                     r.get("part"), r.get("escape"),
                     (r.get("strike_pick") or {}).get("expected_return_pct")))

    tracker["entered"] = sorted(entered)


def _odc_exits(state: dict, snap: dict, now: float, tracker: dict) -> None:
    # TWO signal exits, deliberately LOOSER than TRIAD's: ODC rides violent
    # opening momentum and a tight exit clips exactly the burst it exists to
    # capture. Both keyed to levels/structure, never per-tick derivatives.
    #
    #   1. Structure break — spot returns through the FAR side of the opening
    #      range. Note this tolerates a dip back INTO the range: ODC's best
    #      entries frequently dip before they run (dip-then-rip), and a bare
    #      "back below the break level" rule stops those out at the worst
    #      possible moment.
    #   2. Participation collapse — participation below its opening baseline
    #      AND score below the field median, for several consecutive scans.
    #
    # SL / trailing / target / EOD run in the position monitor from fill.
    exit_cfg  = registry.strategy_cfg(state, "odc").get("exit", {}) or {}
    on_struct = bool(exit_cfg.get("exit_on_structure_break", True))
    on_fade   = bool(exit_cfg.get("exit_on_participation_collapse", True))
    if not (on_struct or on_fade):
        return
    min_hold  = float(exit_cfg.get("min_hold_seconds", 0) or 0)
    buf       = float(exit_cfg.get("structure_break_buffer_pct", 0.25) or 0) / 100.0
    fade_pct  = float(exit_cfg.get("collapse_score_pct", 0.50) or 0)
    fade_part = float(exit_cfg.get("collapse_participation", 1.00) or 0)
    fade_n    = int(exit_cfg.get("collapse_min_scans", 8) or 1)

    levels = tracker.setdefault("levels", {})
    ex     = tracker.setdefault("exit_track", {})
    try:
        active = set()
        with state["locks"]["positions"]:
            for pos in state["positions"]["positions"]:
                pdd = pos.get("position_details", {})
                if pdd.get("strategy_id") != "odc" or pdd.get("status") != "ACTIVE":
                    continue
                idd  = pos.get("instrument_details", {})
                sym  = idd.get("symbol", "")
                side = idd.get("option_type", "")
                active.add(sym)
                if pos.get("exit_details", {}).get("trigger") is not None:
                    continue
                r = snap.get(sym)
                if r is None:
                    continue
                spot  = float(r.get("spot") or 0)
                stats = pos.get("position_stats", {})
                opt   = float(stats.get("current_mark") or stats.get("current_ltp") or 0)
                held  = float(stats.get("holding_time_seconds") or 0)
                d     = 1 if side == "CE" else -1

                # See the note in _triad_exits: the counter must start after
                # the grace period, or the exit is pre-armed by the natural
                # post-entry reversion in score and participation.
                t = ex.setdefault(sym, {"fade": 0})
                if held < min_hold:
                    t["fade"] = 0
                    continue
                sp   = float(r.get("score_pct") or 0)
                part = r.get("part")
                if sp < fade_pct and (part is None or part < fade_part):
                    t["fade"] = t.get("fade", 0) + 1
                else:
                    t["fade"] = 0

                lvl = float((levels.get(sym) or {}).get("level") or 0)
                why = ""
                if on_struct and lvl > 0 and spot > 0 and (
                        (d > 0 and spot < lvl * (1.0 - buf)) or
                        (d < 0 and spot > lvl * (1.0 + buf))):
                    why = ("structure break (spot %.2f through opening range "
                           "%.2f)" % (spot, lvl))
                elif on_fade and t.get("fade", 0) >= fade_n:
                    why = ("participation collapse (score pct %.2f, "
                           "participation %s, %d scans)" % (sp, part, t["fade"]))
                if why:
                    exd = pos["exit_details"]
                    exd["trigger"] = "ODC_EXIT"
                    exd["trigger_time_epoch"] = now
                    exd["trigger_price"] = opt
                    _log.info("ODC exit stamped: %s %s - %s" % (sym, side, why))

        for s in list(levels):
            if s not in active and s not in tracker.get("pending", {}):
                del levels[s]
        for s in list(ex):
            if s not in active:
                del ex[s]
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


