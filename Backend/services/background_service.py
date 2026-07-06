"""
background_service — periodic background tasks in daemon threads.

Threads:
  Background     — capital sync + system status.
  LivePositions  — positions API poll every 1s (live mode only, market hours only).
"""

import json
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Dict, Any
from loguru import logger

_IST = ZoneInfo("Asia/Kolkata")
_log = logger.bind(module="BG")

from brokers.upstox.capital   import get_capital
from brokers.upstox.positions import get_positions
from strategy.strategy_utils  import epoch_to_ist
from utils.utilities          import is_market_active


def start_background_service(state: Dict[str, Any]) -> None:
    # Background thread — capital sync + system status.
    threading.Thread(
        target=_background_loop,
        name="Background",
        args=(state,),
        daemon=True
    ).start()

    # LivePositions thread — only in live mode; provides 1s broker PnL + manual close detection.
    mode = state["config"]["strategy"]["trading_mode"].get("mode", "paper")
    broker_sync_cfg = state["config"]["strategy"]["positions"].get("broker_sync", {})
    if mode == "live" and broker_sync_cfg.get("enabled", False):
        threading.Thread(
            target=_live_positions_loop,
            name="LivePositions",
            args=(state,),
            daemon=True
        ).start()
        _log.info("LivePositions thread started (live mode, 1s positions poll)")


# ---------------------------------------------------------------------------
# Background loop — capital sync + system status
# ---------------------------------------------------------------------------

def _background_loop(state: Dict[str, Any]) -> None:
    from utils.session_restore import save_session_state

    bg_cfg = state["config"].get("background_service", {})
    ss_cfg = state["config"].get("system_status", {})

    cap_interval     = bg_cfg.get("capital_sync_interval_seconds", 300)
    ss_interval      = ss_cfg.get("update_interval_seconds", 10) if ss_cfg.get("enabled", False) else 0
    session_interval = 60  # Save session state every 60s for crash recovery
    summary_interval = 3   # Write day_summary.json every 3s

    last_capital_fetch  = 0.0
    last_status_write   = 0.0
    last_session_save   = 0.0
    last_summary_write  = 0.0

    # Fetch capital once at startup
    _fetch_capital(state)
    last_capital_fetch = time.time()

    while state["system"]["is_running"]:
        try:
            state["system"]["heartbeats"]["background"] = time.time()
            now = time.time()

            # Capital sync
            if now - last_capital_fetch >= cap_interval:
                _fetch_capital(state)
                last_capital_fetch = now

            # System status file
            if ss_interval > 0 and now - last_status_write >= ss_interval:
                _update_system_status(state)
                last_status_write = now

            # Periodic session save — ensures positions survive a crash/restart
            if now - last_session_save >= session_interval:
                save_session_state(state)
                last_session_save = now

            # Day summary (PnL, capital, stats) — available to frontend post-market
            if now - last_summary_write >= summary_interval:
                _save_day_summary(state)
                last_summary_write = now

        except Exception as e:
            _log.error(f"ERROR: {e}")

        time.sleep(10)


# ---------------------------------------------------------------------------
# Live positions loop — 1s poll for real-time broker PnL + manual close detection
# ---------------------------------------------------------------------------

def _live_positions_loop(state: Dict[str, Any]) -> None:
    """
    Polls /portfolio/short-term-positions every poll_interval_seconds.
    For each ACTIVE position:
      - Matches by instrument_token to find the corresponding broker position entry.
      - Updates position_stats.broker_pnl/unrealised/realised/broker_last_price.
      - Sets position_stats.pnl_realistic = broker_pnl.
      - Detects manual closes: broker quantity=0 with no exit_order_id from us.
    Only runs during market hours (09:00–15:35 IST).
    """
    broker_sync_cfg = state["config"]["strategy"]["positions"].get("broker_sync", {})
    poll_interval   = broker_sync_cfg.get("poll_interval_seconds", 1)
    manual_detect   = broker_sync_cfg.get("manual_detection_enabled", False)
    api_cfg         = state["config"]["api"]
    headers         = state["config"].get("headers", {})

    while state["system"]["is_running"]:
        try:
            if is_market_active(state):
                _fetch_and_sync_positions(state, api_cfg, headers, manual_detect)
                state["system"]["heartbeats"]["broker_sync"] = time.time()
        except Exception as e:
            _log.error(f"LivePositions ERROR: {e}")

        time.sleep(poll_interval)


def _fetch_and_sync_positions(
    state:         Dict[str, Any],
    api_cfg:       dict,
    headers:       dict,
    manual_detect: bool
) -> None:
    """
    Fetches broker positions and syncs PnL + detects manual closes for all ACTIVE positions.
    Broker response structure (relevant fields):
      instrument_token:  "NSE_FO|52618"
      last_price:        1.75
      pnl:               26.25   (total PnL for this position)
      unrealised:        -658304.25
      realised:          -0.0
      quantity:          15      (0 means closed)
      average_price:     2.65
    """
    timeout = api_cfg.get("position_sync_timeout", 5)

    try:
        broker_positions = get_positions(headers, timeout=timeout)
    except Exception as e:
        _log.error(f"positions fetch failed: {e}")
        return

    if broker_positions is None:
        return

    # Build lookup: instrument_token → broker position dict
    broker_by_token: Dict[str, dict] = {}
    for bp in broker_positions:
        token = bp.get("instrument_token", "")
        if token:
            broker_by_token[token] = bp

    # Snapshot active positions (under lock to avoid concurrent modification)
    with state["locks"]["positions"]:
        active = [p for p in state["positions"]["positions"]
                  if p["position_details"]["status"] == "ACTIVE"]

    for position in active:
        token    = position["instrument_details"]["instrument_token"]
        broker_p = broker_by_token.get(token)

        if broker_p is None:
            continue  # not yet visible in broker (may happen in first few seconds)

        # Check for manual close: broker qty=0, we didn't place an exit
        if manual_detect:
            has_exit = (position["exit_details"]["order_id"] is not None or
                        position["exit_details"]["trigger"] is not None)
            if broker_p.get("quantity", -1) == 0 and not has_exit:
                _detect_manual_close(position, broker_p)
                continue  # exit trigger set; monitor_position will handle it

        # Sync broker PnL data into position_stats
        if broker_p.get("quantity", 0) > 0:
            _sync_broker_pnl(position, broker_p)


def _sync_broker_pnl(position: dict, broker_p: dict) -> None:
    """
    Updates position_stats with live broker PnL data.
    This is the realistic PnL for live mode — direct from the broker.
    """
    stats = position["position_stats"]
    stats["broker_pnl"]        = broker_p.get("pnl",        0.0)
    stats["broker_unrealised"] = broker_p.get("unrealised", 0.0)
    stats["broker_realised"]   = broker_p.get("realised",   0.0)
    stats["broker_last_price"] = broker_p.get("last_price", 0.0)
    # Set realistic PnL to broker PnL for live mode
    stats["pnl_realistic"]     = broker_p.get("pnl", 0.0)

    # Also store the latest full broker position data for audit trail
    position["advanced_details"]["broker_position_data"] = broker_p.copy()


def _detect_manual_close(position: dict, broker_p: dict) -> None:
    """
    Detected: broker shows quantity=0 but we never placed an exit.
    Sets MANUAL exit trigger so monitor_position loop will initiate cleanup.
    """
    symbol  = position["instrument_details"]["symbol"]
    pos_id  = position["position_details"]["id"]
    now     = time.time()
    now_ist = epoch_to_ist(now)

    exd = position["exit_details"]
    fill_price = broker_p.get("last_price", position["position_stats"]["current_ltp"])

    exd["trigger"]            = "MANUAL"
    exd["trigger_time_epoch"] = now
    exd["trigger_time_ist"]   = now_ist
    exd["trigger_price"]      = fill_price
    exd["status"]             = "FILLED"
    exd["filled_price"]       = fill_price
    exd["filled_quantity"]    = position["instrument_details"].get("quantity", 0)
    exd["fill_time_epoch"]    = now
    exd["fill_time_ist"]      = now_ist
    exd["broker_confirmed"]   = True
    exd["manual_source"]      = "broker_sync"
    exd["manual_already_closed"] = True

    lat = position.get("advanced_details", {}).get("latency", {})
    lat["exit_trigger_epoch"] = now
    lat["exit_trigger_ist"]   = now_ist
    lat["exit_fill_epoch"]    = now
    lat["exit_fill_ist"]      = now_ist
    lat["trigger_to_exit_fill_ms"] = 0.0

    position["advanced_details"]["broker_position_data"] = broker_p.copy()

    # Also sync final broker PnL at close
    position["position_stats"]["broker_pnl"]        = broker_p.get("pnl", 0.0)
    position["position_stats"]["broker_unrealised"]  = broker_p.get("unrealised", 0.0)
    position["position_stats"]["broker_realised"]    = broker_p.get("realised", 0.0)
    position["position_stats"]["broker_last_price"]  = broker_p.get("last_price", 0.0)

    _log.info(
        f"MANUAL CLOSE detected: {symbol} ({pos_id})"
        f" | broker qty=0 | last_price={broker_p.get('last_price', 'N/A')}"
        f" | pnl={broker_p.get('pnl', 'N/A')}"
    )


# ---------------------------------------------------------------------------
# Capital / margin fetch
# ---------------------------------------------------------------------------

def _fetch_capital(state: Dict[str, Any]) -> None:
    api_cfg = state["config"]["api"]
    headers = state["config"].get("headers", {})
    timeout = api_cfg.get("position_sync_timeout", 10)

    try:
        cap_data = get_capital(headers, timeout=timeout)
        if cap_data is not None:
            with state["locks"]["capital"]:
                equity = cap_data.get("equity", {})
                if equity:
                    state["capital"]["equity"].update(equity)
                    # Capture the FIRST margin reading of the session as the
                    # day's starting capital, so the dashboard can show
                    # starting vs current instead of the same number thrice.
                    session_date = state.get("system", {}).get("session_date", "")
                    starts = state["capital"].setdefault("session_start", {})
                    if session_date and session_date not in starts:
                        avail = equity.get("available_margin", 0.0)
                        if avail:
                            starts[session_date] = avail
                            # keep only recent entries
                            for k in sorted(starts)[:-7]:
                                starts.pop(k, None)
                commodity = cap_data.get("commodity", {})
                if commodity:
                    state["capital"]["commodity"].update(commodity)
                state["capital"]["last_updated"] = time.time()

    except Exception as e:
        _log.error(f"Capital fetch failed: {e}")


# ---------------------------------------------------------------------------
# System status file
# ---------------------------------------------------------------------------

def _update_system_status(state: Dict[str, Any]) -> None:
    """Write system_status.json to project root for external monitoring / GUI."""
    try:
        root = Path(state["config"]["paths"].get("root", "."))

        with state["locks"]["positions"]:
            all_pos = state["positions"]["positions"]
            active  = sum(1 for p in all_pos if p.get("position_details", {}).get("status") == "ACTIVE")
            closed  = sum(1 for p in all_pos if p.get("position_details", {}).get("status") == "CLOSED")
            pnl     = dict(state["positions"]["pnl"])

        now     = time.time()
        now_ist = datetime.fromtimestamp(now, tz=_IST).isoformat(timespec="seconds")

        status = {
            "is_running":          state["system"]["is_running"],
            "session_date":        state["system"].get("session_date", ""),
            "market_status":       state["system"].get("market_status", "CLOSED"),
            "mode":                state["config"].get("strategy", {}).get("trading_mode", {}).get("mode", "paper"),
            "instance_id":         state["config"].get("api_server", {}).get("instance_id", "local"),
            "heartbeats":          dict(state["system"].get("heartbeats", {})),
            "active_positions":    active,
            "closed_positions":    closed,
            "pnl":                 pnl,
            "last_updated":        now,
            "last_updated_ist":    now_ist,
        }

        with open(root / "system_status.json", "w") as f:
            json.dump(status, f, indent=2)

    except Exception as e:
        _log.error(f"Status write error: {e}")


# ---------------------------------------------------------------------------
# Day summary — PnL, capital, stats for frontend / post-market review
# ---------------------------------------------------------------------------

def _closed_metrics_from_disk(strategy_root: Path) -> Dict[str, Any]:
    """Recompute closed-trade metrics from the on-disk position JSONs.

    Fallback for _save_day_summary: the in-memory positions list is cleared on
    day-rollover / service restart *before* the session date advances. Without
    this, the 3s summary writer overwrites the real day_summary.json with zeros,
    destroying the per-date summary that the Dashboard and Reports read. The
    POS_*.json files are the immutable source of truth for closed trades.
    """
    result = {"closed_count": 0, "realized": 0.0, "total_realistic": 0.0,
              "charges_simulated": 0.0, "stats": {}}
    try:
        pos_dir = strategy_root / "orders" / "positions"
        if not pos_dir.exists():
            return result
        wins = losses = 0
        realized = realistic = charges = 0.0
        win_pcts: list = []
        loss_pcts: list = []
        hold_secs: list = []
        for fp in pos_dir.glob("*.json"):
            try:
                raw = json.loads(fp.read_text(encoding="utf-8"))
                pos = raw.get("position_data", raw)
                if pos.get("position_details", {}).get("status") != "CLOSED":
                    continue
                ps      = pos.get("position_stats", {})
                pnl_val = ps.get("final_pnl", ps.get("pnl", 0.0))
                pnl_pct = ps.get("final_pnl_pct", ps.get("pnl_pct", 0.0))
                realized  += pnl_val
                realistic += ps.get("pnl_realistic", pnl_val)
                charges   += ps.get("charges_simulated", 0.0)
                hold_secs.append(ps.get("holding_time_seconds", 0.0))
                result["closed_count"] += 1
                outcome = pos.get("position_details", {}).get("outcome", "")
                if outcome == "WIN" or (not outcome and pnl_val > 0):
                    wins += 1; win_pcts.append(pnl_pct)
                elif outcome == "LOSS" or (not outcome and pnl_val < 0):
                    losses += 1; loss_pcts.append(pnl_pct)
            except Exception:
                continue
        if result["closed_count"] > 0:
            total = wins + losses
            result["realized"]          = round(realized, 2)
            result["total_realistic"]   = round(realistic, 2)
            result["charges_simulated"] = round(charges, 2)
            result["stats"] = {
                "wins":                     wins,
                "losses":                   losses,
                "win_rate":                 round(wins / total * 100, 1) if total else 0.0,
                "avg_win_pct":              round(sum(win_pcts) / len(win_pcts), 2) if win_pcts else 0.0,
                "avg_loss_pct":             round(sum(loss_pcts) / len(loss_pcts), 2) if loss_pcts else 0.0,
                "avg_holding_time_seconds": round(sum(hold_secs) / len(hold_secs), 1) if hold_secs else 0.0,
            }
    except Exception:
        pass
    return result


def _save_day_summary(state: Dict[str, Any]) -> None:
    """Write day_summary.json to today's strategy_root every 5s."""
    try:
        strategy_root = Path(state["config"]["paths"].get("strategy_root", ""))
        if not strategy_root or not strategy_root.exists():
            return

        now       = time.time()
        now_ist   = datetime.fromtimestamp(now, tz=_IST).isoformat(timespec="seconds")
        sess_date = state["system"].get("session_date", "")
        mode      = state["config"].get("strategy", {}).get("trading_mode", {}).get("mode", "paper")

        # Gather position counts and PnL under lock
        with state["locks"]["positions"]:
            all_pos = state["positions"]["positions"]
            active_count = sum(1 for p in all_pos
                               if p.get("position_details", {}).get("status") == "ACTIVE")
            closed_count = sum(1 for p in all_pos
                               if p.get("position_details", {}).get("status") == "CLOSED")
            failed_count = sum(1 for p in all_pos
                               if p.get("position_details", {}).get("status") == "FAILED")
            pnl   = dict(state["positions"]["pnl"])
            stats = dict(state["positions"]["stats"])

        # Compute realistic PnL total from individual positions
        total_realistic = 0.0
        charges_simulated = 0.0
        with state["locks"]["positions"]:
            for p in state["positions"]["positions"]:
                ps = p.get("position_stats", {})
                total_realistic += ps.get("pnl_realistic", ps.get("pnl", 0.0))
                charges_simulated += ps.get("charges_simulated", 0.0)

        # ── Disk fallback (prevents destroying the persisted summary) ──────
        # When the in-memory positions list is empty (day-rollover / restart
        # before session_date advances) but closed positions exist on disk for
        # this date, rebuild the closed-trade metrics from the POS_*.json files
        # so we never overwrite a real day_summary.json with zeros.
        if closed_count == 0:
            disk = _closed_metrics_from_disk(strategy_root)
            if disk["closed_count"] > 0:
                closed_count      = disk["closed_count"]
                pnl["realized"]   = disk["realized"]
                pnl["total"]      = round(disk["realized"] + pnl.get("unrealized", 0.0), 2)
                total_realistic   = disk["total_realistic"]
                charges_simulated = disk["charges_simulated"]
                stats = {**stats, **disk["stats"]}

        # Capital snapshot
        with state["locks"]["capital"]:
            if mode == "live":
                equity = state["capital"].get("equity", {})
                avail  = equity.get("available_margin", 0.0)
                start  = state["capital"].get("session_start", {}).get(sess_date, 0.0) or avail
                cap_data = {
                    "starting":                start,
                    "current":                 avail,
                    "broker_available_margin": avail,
                    "used_margin":             equity.get("used_margin", 0.0),
                }
            else:
                paper = state["capital"].get("paper", {})
                cap_data = {
                    "starting":                paper.get("starting_capital", 0.0),
                    "current":                 paper.get("current_capital", 0.0),
                    "broker_available_margin":  0.0,
                    "used_margin":             0.0,
                }

        summary = {
            "date":             sess_date,
            "mode":             mode,
            "updated_at_epoch": now,
            "updated_at_ist":   now_ist,
            "positions": {
                "active_count": active_count,
                "closed_count": closed_count,
                "failed_count": failed_count,
            },
            "pnl": {
                "realized":          pnl.get("realized", 0.0),
                "unrealized":        pnl.get("unrealized", 0.0),
                "total":             pnl.get("total", 0.0),
                "total_realistic":   total_realistic,
                "charges_simulated": charges_simulated,
            },
            "capital": cap_data,
            "stats":   stats,
        }

        with open(strategy_root / "day_summary.json", "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=2)

    except Exception as e:
        _log.error(f"Day summary write error: {e}")
