"""
api_server — FastAPI REST server for GUI / frontend integration.

Starts EARLY in orchestrator.py (step 3, right after config loads) so the
frontend can connect even while the rest of the backend is still
initialising (auth, instruments, websocket, etc.).

All lock access is wrapped in try/except so endpoints work even
during early startup when state is sparse.
"""

from __future__ import annotations

import json
import threading
import time
from datetime import datetime
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import Any, Dict
from loguru import logger

_IST = ZoneInfo("Asia/Kolkata")
_log = logger.bind(module="API")

# Module-level so the `websocket: WebSocket` string annotation (PEP 563 via
# `from __future__ import annotations`) resolves against module globals when
# FastAPI registers the /ws route. Guarded: the API server already degrades
# gracefully when fastapi/uvicorn are absent.
try:
    from fastapi import WebSocket
except ImportError:      # pragma: no cover
    WebSocket = None     # type: ignore[assignment]

ROOT = Path(__file__).parent.parent

_state_ref: Dict[str, Any] = {}


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def start_api_server(state: Dict[str, Any]) -> bool:
    cfg = state.get("config", {}).get("api_server", {})
    if not cfg.get("enabled", False):
        _log.info("Disabled")
        return False

    _state_ref.update(state)

    host = cfg.get("host", "0.0.0.0")
    port = cfg.get("port", 8080)

    threading.Thread(
        target=_run_server, name="APIServer",
        args=(host, port), daemon=True,
    ).start()

    # Keeps the Account card populated across restarts (fetches the broker
    # profile whenever a token exists but the profile is empty).
    threading.Thread(
        target=_broker_profile_watchdog, name="BrokerProfileWatchdog",
        args=(state,), daemon=True,
    ).start()

    _log.info(f"Started on {host}:{port} "
              f"| instance={cfg.get('instance_id', 'local')}")
    return True


def _run_server(host: str, port: int) -> None:
    try:
        import uvicorn
        uvicorn.run(_build_app(), host=host, port=port, log_level="error")
    except ImportError:
        _log.warning("uvicorn/fastapi not installed — API server disabled")
    except Exception as e:
        _log.error(f"Server error: {e}")


def _slim_position(p: dict) -> dict:
    """Return a lightweight copy of a position dict for the /status response.

    Strips advanced_details (latency, API responses, filter evidence) to keep
    the JSON payload small.  Frontend only needs position_details, instrument_details,
    entry_details, exit_details, and position_stats.
    """
    adv = p.get("advanced_details", {})
    ot  = adv.get("overtake_event", {})
    return {
        "position_details":   p.get("position_details", {}),
        "instrument_details": p.get("instrument_details", {}),
        "entry_details":      p.get("entry_details", {}),
        "exit_details":       p.get("exit_details", {}),
        "position_stats":     p.get("position_stats", {}),
        "signal_details": {
            "direction_mode":   adv.get("direction_mode", ""),
            "direction_raw":    adv.get("direction_raw", ""),
            "bias_calculation": adv.get("bias_calculation", {}),
            "is_bootstrap":     bool(not ot),
            "overtake_event": {
                "old_rank":        ot.get("old_rank"),
                "new_rank":        ot.get("new_rank"),
                "change_pct":      ot.get("change_pct"),
                "previous_rank_1": ot.get("previous_rank_1", ""),
            } if ot else {},
        },
    }


def _overtakes_from_state(state: dict) -> list:
    """Authoritative price-overtake events straight from the in-memory tracker
    (state["strategy"]["overtake_history"]). Carries the real change_pct /
    old_rank / previous_rank_1 the tracker recorded — unlike the CSV
    reconstruction, which loses change_pct for the early-session rows and keeps
    only the first (pre-tick) occurrence per symbol. Returns [] if the history
    is empty (e.g. just after a restart) so the caller can fall back to disk."""
    try:
        with state["locks"]["strategy"]:
            history = list(state["strategy"].get("overtake_history", []))
    except Exception:
        return []
    out = []
    for o in history:
        out.append({
            "timestamp_ist":   o.get("timestamp_ist", ""),
            "category":        o.get("category", ""),
            "symbol":          o.get("symbol", ""),
            "prev_rank":       o.get("old_rank"),
            "new_rank":        o.get("new_rank", 1),
            "change_pct":      o.get("change_pct"),
            "ltp":             o.get("ltp"),
            "previous_rank_1": o.get("previous_rank_1", ""),
        })
    return out


def _load_overtakes(state: dict) -> list:
    """Price overtake events — prefer the in-memory tracker, fall back to the
    signals-CSV reconstruction after a restart clears the history."""
    live = _overtakes_from_state(state)
    return live if live else _load_overtakes_from_disk(state)


def _load_overtakes_from_disk(state: dict) -> list:
    """Fallback: reconstruct unique overtake events from today's signals CSV.

    Each signal (accepted or rejected) originates from an overtake. We
    deduplicate by (timestamp_ist, symbol) to get unique overtake events.
    """
    try:
        import csv as _csv
        session_date = state.get("system", {}).get("session_date", "")
        if not session_date:
            session_date = datetime.now(_IST).strftime("%Y-%m-%d")
        seen = set()
        overtakes = []
        strats = ROOT / "data" / session_date / "strategies"
        if not strats.exists():
            return []
        for strat_dir in sorted(strats.iterdir()):
            csv_path = strat_dir / "snapshots" / "signals_summary.csv"
            if not csv_path.exists():
                continue
            try:
                with open(csv_path, "r", encoding="utf-8") as f:
                    for row in _csv.DictReader(f):
                        # The price Overtake Logs are price-leaderboard events
                        # only. Volume-Overtake signals live in their own tab —
                        # exclude them so they don't appear here with a blank %.
                        if row.get("strategy_id", "") == "volume_overtake":
                            continue
                        ts = row.get("overtake_detect_epoch", "")
                        sym = row.get("symbol", "")
                        key = f"{ts}_{sym}"
                        if key in seen:
                            continue
                        seen.add(key)
                        raw_pct = row.get("change_pct", "").strip()
                        raw_ltp = row.get("overtake_ltp", "").strip()
                        overtakes.append({
                            "timestamp_ist":   row.get("timestamp_ist", ""),
                            "category":        row.get("category", ""),
                            "symbol":          sym,
                            "prev_rank":       int(row["old_rank"]) if row.get("old_rank", "").strip() else None,
                            "new_rank":        1,
                            "change_pct":      float(raw_pct) if raw_pct else None,
                            "ltp":             float(raw_ltp) if raw_ltp else None,
                            "previous_rank_1": row.get("previous_rank_1", ""),
                        })
            except Exception:
                continue
        return overtakes
    except Exception:
        return []


def _load_closed_positions_from_disk(state: dict) -> list:
    """Fallback: read today's closed position JSON files from disk.

    Used when in-memory positions are empty (e.g. after service restart).
    Returns positions in the categorical schema the frontend expects.
    """
    try:
        session_date = state.get("system", {}).get("session_date", "")
        if not session_date:
            session_date = datetime.now(_IST).strftime("%Y-%m-%d")
        positions = []
        for strat_dir in (ROOT / "data" / session_date / "strategies").iterdir():
            pos_dir = strat_dir / "orders" / "positions"
            if not pos_dir.exists():
                continue
            for fp in sorted(pos_dir.glob("*.json")):
                try:
                    raw = json.loads(fp.read_text(encoding="utf-8"))
                    pos = raw.get("position_data", raw)
                    if pos.get("position_details", {}).get("status") == "CLOSED":
                        positions.append(pos)
                except Exception:
                    continue
        return positions
    except Exception:
        return []


# ---------------------------------------------------------------------------
# FastAPI app factory
# ---------------------------------------------------------------------------

def _leg_row(sym, side, strike, is_atm, spot, leg):
    """Every field the feed carries for one option leg.

    "volume" comes from vtt (cumulative traded volume). It was previously read
    from leg["volume"], a key the feed parser never writes, so the column was
    silently null in every tape recorded before 2026-08-11.

    ltt is the exchange's own last-traded-time. It is the only per-row proof
    that a quote is live rather than carried over from the previous session --
    the screeners keep serving their last computed values after the socket
    drops, which is indistinguishable from fresh data in a recorded tape.
    """
    gk = leg.get("greeks", {}) or {}
    bb = leg.get("best_bid", {}) or {}
    ba = leg.get("best_ask", {}) or {}
    fl = leg.get("flow", {}) or {}
    lp = leg.get("ltpc", {}) or {}
    oh = (leg.get("ohlc", {}) or {})
    dy = oh.get("daily", {}) or {}
    mn = oh.get("interval_1min", {}) or {}

    def _i(v):
        try:
            return int(float(v))
        except (TypeError, ValueError):
            return None

    return {
        "symbol": sym, "side": side, "strike": strike,
        "is_atm": is_atm, "spot": spot,
        "ltp": lp.get("ltp"), "ltt": _i(lp.get("ltt")), "ltq": _i(lp.get("ltq")),
        "prev_close": lp.get("cp"),
        "bid": bb.get("price"), "bid_qty": bb.get("quantity"),
        "ask": ba.get("price"), "ask_qty": ba.get("quantity"),
        "oi": leg.get("oi"), "volume": _i(leg.get("vtt")),
        "atp": leg.get("atp"), "tbq": leg.get("tbq"), "tsq": leg.get("tsq"),
        "iv": leg.get("iv", gk.get("iv")),
        "delta": gk.get("delta"), "gamma": gk.get("gamma"),
        "theta": gk.get("theta"), "vega": gk.get("vega"), "rho": gk.get("rho"),
        "d_open": dy.get("open"), "d_high": dy.get("high"),
        "d_low": dy.get("low"), "d_close": dy.get("close"),
        "d_volume": dy.get("volume"),
        "m_open": mn.get("open"), "m_high": mn.get("high"),
        "m_low": mn.get("low"), "m_close": mn.get("close"),
        "m_volume": mn.get("volume"),
        "buy_vol": fl.get("buy_vol"), "sell_vol": fl.get("sell_vol"),
    }



def _build_app():
    from fastapi import FastAPI, HTTPException
    from fastapi.middleware.cors import CORSMiddleware
    from fastapi.responses import FileResponse

    cfg         = _state_ref.get("config", {}).get("api_server", {})
    instance_id = cfg.get("instance_id", "local")

    app = FastAPI(title="Obsidian Trading Terminal API", version="3.0", docs_url="/docs")
    cors_origins = cfg.get("cors_origins", ["*"])
    if not cors_origins:
        cors_origins = ["*"]
    app.add_middleware(
        CORSMiddleware,
        allow_origins=cors_origins, allow_methods=["*"], allow_headers=["*"],
    )

    # ── Auth ──────────────────────────────────────────────────────────────

    @app.post("/auth/login")
    def auth_login(body: dict):
        gui_auth = _state_ref.get("config", {}).get("gui_auth", {})
        stored_user = gui_auth.get("username", "admin")
        stored_pass = gui_auth.get("password", "trading123")

        if (body.get("username") == stored_user
                and body.get("password") == stored_pass):
            return {"ok": True, "message": "Authenticated"}
        raise HTTPException(401, "Invalid credentials")

    # ── Health ────────────────────────────────────────────────────────────

    @app.get("/health")
    def health():
        return {
            "status":      "ok",
            "is_running":  _state_ref.get("system", {}).get("is_running", False),
            "instance_id": instance_id,
            "timestamp":   datetime.now().isoformat(),
        }

    # ── Status ────────────────────────────────────────────────────────────

    @app.get("/status")
    def status():
        """Slim status: system state + active positions only (from memory SSOT).
        All other data (closed positions, PnL, capital) comes from /today/* disk endpoints."""
        state  = _state_ref
        system = state.get("system", {})

        # Active positions only (safe for early startup)
        active_cnt = 0
        active_pos_list = []
        try:
            with state["locks"]["positions"]:
                all_pos = state["positions"]["positions"]
                active_pos_list = [p for p in all_pos
                                   if p.get("position_details", {}).get("status") == "ACTIVE"]
                active_cnt = len(active_pos_list)
        except (KeyError, TypeError):
            pass

        # Slim down for payload size
        active_pos_list = [_slim_position(p) for p in active_pos_list]

        return {
            "is_running":           system.get("is_running", False),
            "trading_active":       system.get("trading_active", True),
            "manual_pause":         system.get("manual_pause", False),
            "session_date":         system.get("session_date", ""),
            "market_status":        system.get("market_status", "CLOSED"),
            "mode":                 state.get("config", {}).get("strategy", {})
                                         .get("trading_mode", {}).get("mode", "paper"),
            "instance_id":          instance_id,
            "heartbeats":           dict(system.get("heartbeats", {})),
            "active_positions":     active_cnt,
            "positions_active":     active_pos_list,
            "scheduler_phase":      system.get("scheduler_phase", "N/A"),
            "preflight_result":     _summarize_preflight(system.get("preflight_result")),
            "auto_continue_daily":  state.get("config", {}).get("daily_scheduler", {}).get("auto_continue_daily", False),
            "broker_name":          state.get("system", {}).get("broker_profile", {}).get("user_name", ""),
            "broker_email":         state.get("system", {}).get("broker_profile", {}).get("email", ""),
            "last_updated":         datetime.now(_IST).isoformat(timespec="seconds"),
        }

    # ── Today endpoints (disk-based, always available post-market) ────────

    def _today_date() -> str:
        sd = _state_ref.get("system", {}).get("session_date", "")
        return sd if sd else datetime.now(_IST).strftime("%Y-%m-%d")

    @app.get("/today/summary")
    def today_summary():
        """Read day_summary.json from today's date folder.

        Fallback: when today has no summary yet (overnight / pre-market /
        holiday), serve the LATEST available day_summary.json instead of an
        empty payload — the dashboard always shows the last session rather
        than blanking out. The payload's own `date` field tells the frontend
        which session it is looking at."""
        date = _today_date()
        for strat_dir in _strategy_dirs(date):
            summary_path = strat_dir / "day_summary.json"
            if summary_path.exists():
                try:
                    return json.loads(summary_path.read_text(encoding="utf-8"))
                except Exception:
                    pass
        # Fallback: newest date folder that has a summary
        try:
            data_root = ROOT / "data"
            if data_root.exists():
                for date_dir in sorted(data_root.iterdir(), reverse=True):
                    if not date_dir.is_dir() or date_dir.name > date:
                        continue
                    for strat_dir in sorted((date_dir / "strategies").iterdir()) \
                            if (date_dir / "strategies").exists() else []:
                        summary_path = strat_dir / "day_summary.json"
                        if summary_path.exists():
                            try:
                                payload = json.loads(summary_path.read_text(encoding="utf-8"))
                                payload["is_previous_session"] = payload.get("date", "") != date
                                return payload
                            except Exception:
                                continue
        except Exception:
            pass
        return {"date": date, "positions": {}, "pnl": {}, "capital": {}, "stats": {}}

    @app.get("/today/positions/closed")
    def today_closed_positions():
        """Read closed position JSONs from today's date folder."""
        positions = _load_closed_positions_from_disk(_state_ref)
        return {"positions": [_slim_position(p) for p in positions], "count": len(positions)}

    @app.get("/today/overtakes")
    def today_overtakes():
        """Read overtake events from today's signals CSV (disk only)."""
        overtakes = _load_overtakes(_state_ref)
        return {"overtakes": overtakes}

    # ── Market Data ─────────────────────────────────────────────────────────

    @app.get("/market/data")
    def market_data():
        """Leaderboard, Nifty index, and market day info — available 24/7."""
        state = _state_ref
        md = {}
        try:
            with state["locks"]["market_data"]:
                lb = state["market_data"].get("leaderboard", {})
                md["leaderboard"] = {
                    "top_gainers":  list(lb.get("top_gainers", [])),
                    "top_losers":   list(lb.get("top_losers", [])),
                    "most_active":  list(lb.get("most_active", [])),
                    "last_updated": lb.get("last_updated", 0.0),
                }
                ni = state["market_data"].get("nifty_index", {})
                md["nifty_index"] = dict(ni)
        except (KeyError, TypeError):
            md["leaderboard"] = {"top_gainers": [], "top_losers": [], "most_active": [], "last_updated": 0.0}
            md["nifty_index"] = {}

        try:
            with state["locks"]["system"]:
                md["market_day"] = dict(state["system"].get("market_day", {}))
        except (KeyError, TypeError):
            md["market_day"] = {}

        md["market_status"] = state.get("system", {}).get("market_status", "CLOSED")
        return md

    @app.get("/screener/triad")
    def screener_triad():
        """Per-stock TRIAD sign table + regime — the exact snapshot the S5
        processor trades from (published every ~1s by the signal generator,
        even while the strategy is disabled)."""
        state = _state_ref
        snap = state.get("strategy", {}).get("triad_snapshot") or {}
        rows = sorted((snap.get("rows") or {}).values(),
                      key=lambda r: r.get("rank") or 999)
        return {"ts": snap.get("ts", 0), "rows": rows}

    @app.get("/screener/odc")
    def screener_odc():
        """Per-stock ODC scan — the exact table the S6 processor locks from
        (published each ~1s scan inside the entry window; retains the last
        scan afterwards so the window can be reviewed post-hoc)."""
        state = _state_ref
        snap = state.get("strategy", {}).get("odc_snapshot") or {}
        rows = sorted((snap.get("rows") or {}).values(),
                      key=lambda r: -float(r.get("q_score") or 0))
        return {"ts": snap.get("ts", 0), "ssos": snap.get("ssos"), "rows": rows}

    @app.get("/market/tape")
    def market_tape(width: int = 99, options: int = 1):
        """Raw stock table + option chain + freshness, in one lock acquisition.

        width   : strikes either side of ATM (99 = every subscribed strike)
        options : 0 returns stocks only, for the pre-open phase where the
                  chain is not yet built

        The screener endpoints are computed by the signal generator and keep
        serving their last values once it stops, so a recorder polling them
        off-session records yesterday's numbers under today's clock. This
        endpoint reports the websocket heartbeat age and every instrument's
        own exchange timestamp, so staleness is visible in the tape itself
        rather than having to be inferred afterwards.
        """
        state = _state_ref
        now = time.time()
        meta = {"ts": now, "market_status": "CLOSED", "session_date": "",
                "ws_age": None, "triad_ts": 0.0, "trading_active": False}
        try:
            with state["locks"]["system"]:
                sysd = state["system"]
                meta["market_status"] = sysd.get("market_status", "CLOSED")
                meta["session_date"] = sysd.get("session_date", "")
                meta["trading_active"] = bool(sysd.get("trading_active"))
                hb = sysd.get("heartbeats", {}) or {}
                wp = float(hb.get("websocket_processor", 0) or 0)
                meta["ws_age"] = round(now - wp, 2) if wp else None
        except (KeyError, TypeError, ValueError):
            pass
        try:
            meta["triad_ts"] = float(
                (state.get("strategy", {}).get("triad_snapshot") or {}).get("ts", 0) or 0)
        except (AttributeError, TypeError, ValueError):
            pass

        srows, orows = [], []
        try:
            with state["locks"]["market_data"]:
                # broker packet clock, epoch ms, stamped by Upstox on each frame
                _fts = state["market_data"].get("_feed_ts")
                if _fts:
                    meta["feed_ts"] = int(_fts)
                    meta["feed_lag_ms"] = round(now * 1000.0 - float(_fts), 1)
                meta["n_raw_feeds"] = len(state["market_data"].get("_raw_feeds") or {})
                stocks = state["market_data"]["stocks"]
                for sym, d in stocks.items():
                    srows.append({
                        "symbol": sym, "ltp": d.get("ltp"), "vwap": d.get("vwap"),
                        "volume": d.get("volume"), "ltt": d.get("ltt"),
                        "open": d.get("open"), "high": d.get("high"),
                        "low": d.get("low"), "prev_close": d.get("prev_close"),
                        "change_pct": d.get("change_pct"),
                    })
                if options:
                    opts = state["market_data"]["options"]
                    for sym, chains in opts.items():
                        sd = stocks.get(sym) or {}
                        spot = float(sd.get("ltp", 0) or 0)
                        for side in ("CE", "PE"):
                            legs = chains.get(side) or {}
                            if not legs:
                                continue
                            ks = sorted(float(k) for k in legs.keys())
                            if not ks:
                                continue
                            atm = min(ks, key=lambda k: abs(k - spot)) if spot > 0 else ks[len(ks) // 2]
                            i = ks.index(atm)
                            for k in ks[max(0, i - width): i + width + 1]:
                                leg = (legs.get(k) or legs.get(int(k))
                                       or legs.get(str(k)) or {})
                                if leg:
                                    orows.append(
                                        _leg_row(sym, side, k, k == atm, spot, leg))
        except (KeyError, TypeError, ValueError) as exc:
            meta["error"] = str(exc)[:120]

        meta["n_stocks"] = len(srows)
        meta["n_options"] = len(orows)
        meta["build_ms"] = round((time.time() - now) * 1000, 1)
        return {"meta": meta, "stocks": srows, "options": orows}

    @app.get("/market/chain")
    def market_chain(width: int = 2, symbol: str = ""):
        """Per-STRIKE option rows around ATM — what the aggregates throw away.

        width  : strikes either side of ATM to return (default 2 -> 5 per side)
        symbol : optional single underlying; empty returns all

        Everything here is already in state; this only stops summing it.
        """
        state = _state_ref
        out = []
        try:
            with state["locks"]["market_data"]:
                stocks = state["market_data"]["stocks"]
                options = state["market_data"]["options"]
                names = [symbol] if symbol else list(options.keys())
                for sym in names:
                    chains = options.get(sym) or {}
                    sd = stocks.get(sym) or {}
                    spot = float(sd.get("ltp", 0) or 0)
                    if spot <= 0:
                        continue
                    for side in ("CE", "PE"):
                        legs = chains.get(side) or {}
                        if not legs:
                            continue
                        strikes = sorted(float(k) for k in legs.keys())
                        if not strikes:
                            continue
                        atm = min(strikes, key=lambda k: abs(k - spot))
                        i = strikes.index(atm)
                        lo = max(0, i - width)
                        hi = min(len(strikes), i + width + 1)
                        for k in strikes[lo:hi]:
                            leg = legs.get(k) or legs.get(int(k)) or legs.get(str(k)) or {}
                            if not leg:
                                continue
                            gk = leg.get("greeks", {}) or {}
                            bb = leg.get("best_bid", {}) or {}
                            ba = leg.get("best_ask", {}) or {}
                            fl = leg.get("flow", {}) or {}
                            out.append(_leg_row(sym, side, k, k == atm, spot, leg))
        except (KeyError, TypeError, ValueError):
            pass
        return {"rows": out, "count": len(out)}

    @app.get("/market/option_volume")
    def market_option_volume():
        """Per-symbol option order-flow: CE/PE buy vs sell volume, delta, and
        flow analytics (ND / DV / DA / FR from data_management.option_flow).

        Buy/sell volume is the session-cumulative, aggressor-classified traded
        volume (quote rule), summed across all subscribed strikes per symbol.
        Delta = Buy Volume - Sell Volume (net aggressive flow).
        ND = ceΔ − peΔ; DV = ΔND/Δt; DA = ΔDV/Δt; FR = bullish/bearish flow."""
        state = _state_ref
        rows = []
        try:
            with state["locks"]["market_data"]:
                options = state["market_data"]["options"]
                flow_rows = state["market_data"].get("option_flow", {}).get("rows", {})
                for symbol, chains in options.items():
                    ce_buy = ce_sell = pe_buy = pe_sell = 0
                    for opt in chains.get("CE", {}).values():
                        f = opt.get("flow", {})
                        ce_buy  += int(f.get("buy_vol", 0))
                        ce_sell += int(f.get("sell_vol", 0))
                    for opt in chains.get("PE", {}).values():
                        f = opt.get("flow", {})
                        pe_buy  += int(f.get("buy_vol", 0))
                        pe_sell += int(f.get("sell_vol", 0))
                    if ce_buy or ce_sell or pe_buy or pe_sell:
                        ce_delta = ce_buy - ce_sell
                        pe_delta = pe_buy - pe_sell
                        fa = flow_rows.get(symbol, {})
                        rows.append({
                            "symbol":         symbol,
                            "ce_buy_volume":  ce_buy,
                            "ce_sell_volume": ce_sell,
                            "ce_delta":       ce_delta,
                            "pe_buy_volume":  pe_buy,
                            "pe_sell_volume": pe_sell,
                            "pe_delta":       pe_delta,
                            # Flow analytics from the OptionFlow thread; ND is
                            # derivable inline but DV/DA need cycle history.
                            "nd":             fa.get("nd", ce_delta - pe_delta),
                            "dv":             fa.get("dv"),
                            "da":             fa.get("da"),
                            "fr":             fa.get("fr"),
                        })
        except (KeyError, TypeError):
            rows = []

        rows.sort(key=lambda r: abs(r["ce_delta"]) + abs(r["pe_delta"]), reverse=True)
        return {
            "rows":         rows,
            "market_status": state.get("system", {}).get("market_status", "CLOSED"),
            "last_updated": datetime.now(_IST).isoformat(timespec="seconds"),
        }

    @app.get("/analytics/volume_overtakes")
    def get_volume_overtakes():
        """Volume overtakes: rank-1 changes on the Flow-Ratio leaderboard.

        In-memory history first (has full metrics); falls back to today's
        volume_overtakes.csv after a restart."""
        state = _state_ref
        try:
            with state["locks"]["market_data"]:
                history = list(
                    state["market_data"].get("option_flow", {}).get("overtake_history", [])
                )
        except (KeyError, TypeError):
            history = []

        if not history:
            from data_management.option_flow import load_volume_overtakes_from_disk
            history = load_volume_overtakes_from_disk(state)

        history.sort(key=lambda e: e.get("timestamp") or e.get("timestamp_ist") or 0,
                     reverse=True)
        return {"overtakes": history}

    # ── Positions ─────────────────────────────────────────────────────────

    @app.get("/positions")
    def positions(status_filter: str = "all"):
        from loguru import logger
        try:
            with _state_ref["locks"]["positions"]:
                raw_list = _state_ref["positions"]["positions"]
                all_pos = list(raw_list)
        except (KeyError, TypeError) as exc:
            all_pos = []
            logger.error(f"[/positions] ERROR reading: {exc}")

        total_before = len(all_pos)
        if status_filter != "all":
            all_pos = [p for p in all_pos
                       if p.get("position_details", {}).get("status", "").upper()
                       == status_filter.upper()]
        statuses = [p.get("position_details", {}).get("status", "?") for p in all_pos] if all_pos else []
        logger.info(f"[/positions] filter={status_filter} raw={total_before} result={len(all_pos)} statuses={statuses}")
        return {"positions": all_pos, "count": len(all_pos)}

    # ── Config file R/W ───────────────────────────────────────────────────

    _CFG_MAP = {
        "strategy":    ROOT / "source" / "strategy_configs.json",
        "system":      ROOT / "source" / "system_configs.json",
        "credentials": ROOT / "source" / "credentials.json",
    }

    @app.get("/config/file/{name}")
    def get_config_file(name: str):
        path = _CFG_MAP.get(name)
        if path is None:
            raise HTTPException(404, f"Unknown config: {name}")
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise HTTPException(404, f"Not found: {path.name}")
        except Exception as e:
            raise HTTPException(500, str(e))

    @app.post("/config/file/{name}")
    def save_config_file(name: str, body: dict):
        """Write config → update SSOT first, then JSON file."""
        path = _CFG_MAP.get(name)
        if path is None:
            raise HTTPException(404, f"Unknown config: {name}")
        try:
            if name == "strategy":
                from utils.config_loader import normalize_strategy_config
                body = normalize_strategy_config(body)

            # 1. SSOT update
            state = _state_ref
            if state.get("config"):
                try:
                    with state["locks"]["config"]:
                        if name == "strategy":
                            state["config"].setdefault("strategy", {}).update(body)
                            from utils.config_loader import normalize_strategy_config
                            normalize_strategy_config(state["config"]["strategy"])
                            state["config"]["mode"] = (
                                state["config"]["strategy"]
                                .get("trading_mode", {})
                                .get("mode", "paper")
                                .upper()
                            )
                        elif name == "system":
                            _apply_system_to_ssot(state, body)
                except Exception:
                    pass

            # 2. Disk write
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(body, indent=2), encoding="utf-8")
            return {"ok": True, "file": path.name}
        except Exception as e:
            raise HTTPException(500, str(e))

    @app.patch("/config/live/{name}")
    def patch_config_live(name: str, body: dict):
        """Update a single dot-path key → SSOT first, then JSON file.
        Body: {"key_path": "exit_conditions.stop_loss.percentage", "value": -8.0}
        """
        path = _CFG_MAP.get(name)
        if path is None:
            raise HTTPException(404, f"Unknown config: {name}")

        key_path = body.get("key_path", "")
        value    = body.get("value")
        if not key_path:
            raise HTTPException(400, "key_path required")

        state = _state_ref

        # 1. Disk update (read -> patch -> normalize -> write)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            _set_nested(data, key_path, value)

            if name == "strategy":
                from utils.config_loader import normalize_strategy_config
                normalize_strategy_config(data)

            path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as e:
            raise HTTPException(500, f"Disk write failed: {e}")

        # 2. SSOT update from normalized file data
        if name == "strategy" and state.get("config"):
            try:
                with state["locks"]["config"]:
                    state["config"]["strategy"] = data
                    state["config"]["paper_trading"] = data.get("paper_trading", {})
                    state["config"]["mode"] = (
                        data.get("trading_mode", {}).get("mode", "paper").upper()
                    )
            except Exception:
                pass

        # 3. System: reload full SSOT from patched JSON (fixes categorical->flat mismatch)
        if name == "system" and state.get("config"):
            try:
                from utils.config_loader import apply_system_config_to_ssot
                with state["locks"]["config"]:
                    apply_system_config_to_ssot(state, data)
            except Exception:
                pass

        return {"ok": True, "key_path": key_path}

    # ── Credential testing ────────────────────────────────────────────────

    @app.post("/test/credentials")
    def test_credentials(body: dict):
        """
        Test Upstox API key by hitting the profile endpoint.
        Body: {api_key: str}   — only api_key is used for this check.
        Returns: {ok: true, profile_name} or {ok: false, error}
        Does NOT save credentials.
        """
        import requests as _req

        api_key = (body.get("api_key") or "").strip()
        if not api_key:
            return {"ok": False, "error": "api_key is required"}

        try:
            resp = _req.get(
                "https://api.upstox.com/v2/user/profile",
                headers={"Authorization": f"Bearer {api_key}",
                         "Accept":        "application/json",
                         "Content-Type":  "application/json"},
                timeout=5,
            )
            if resp.status_code == 200:
                udata = resp.json().get("data", {})
                name  = (udata.get("name") or udata.get("user_name") or "Verified")
                return {"ok": True, "profile_name": name}
            return {"ok": False, "error": f"HTTP {resp.status_code}"}
        except Exception as e:
            return {"ok": False, "error": str(e)}

    # ── Connectivity tests ────────────────────────────────────────────────

    @app.get("/test/connectivity")
    def test_connectivity():
        """Test Upstox API and backend state in one call."""
        results = {"backend": False, "upstox": False}

        # Backend state
        try:
            results["backend"] = bool(
                _state_ref.get("config") and _state_ref.get("system"))
        except Exception:
            pass

        # Upstox API — test with profile endpoint
        try:
            headers = _state_ref.get("config", {}).get("headers")
            if headers:
                import requests as _req
                auth_header = headers.get("Authorization", "")
                resp = _req.get(
                    "https://api.upstox.com/v2/user/profile",
                    headers={"Authorization": auth_header, "Accept": "application/json",
                            "Content-Type": "application/json"},
                    timeout=5,
                )
                if resp.status_code == 200:
                    results["upstox"] = True
                    profile = resp.json()
                    results["profile_name"] = profile.get("data", {}).get("user_name", "")
        except Exception:
            pass

        return results

    # ── Control ───────────────────────────────────────────────────────────

    @app.post("/control/start")
    def control_start():
        system = _state_ref.get("system", {})
        system["manual_pause"] = False

        try:
            from utils.utilities import is_market_active
            active_now = bool(is_market_active(_state_ref))
        except Exception:
            active_now = False

        system["trading_active"] = active_now
        if active_now:
            msg = "Trading resumed"
        else:
            msg = "Manual pause cleared. Trading resumes automatically at market open."
        return {"ok": True, "message": msg}

    @app.post("/control/stop")
    def control_stop():
        system = _state_ref.get("system", {})
        system["manual_pause"] = True
        system["trading_active"] = False
        return {"ok": True, "message": "Trading paused"}

    @app.post("/control/shutdown")
    def control_shutdown():
        system = _state_ref.get("system", {})
        system["is_running"]                = False
        system["explicit_shutdown_requested"] = True
        return {"ok": True, "message": "Shutdown initiated"}

    @app.post("/control/restart")
    def control_restart():
        try:
            from trading_automation_service import run_loop_state
            run_loop_state["restart_requested"] = True
        except ImportError:
            pass
        _state_ref.get("system", {})["is_running"] = False
        return {"ok": True, "message": "Restart initiated"}

    @app.post("/control/start_day")
    def control_start_day():
        """Manually trigger Phase 1 pre-market checks (for testing or late start)."""
        phase = _state_ref.get("system", {}).get("scheduler_phase", "N/A")
        if phase == "PHASE_2":
            raise HTTPException(400, "Trading session already running")
        if phase in ("PHASE_1",):
            raise HTTPException(400, "Phase 1 already in progress")
        _state_ref.get("system", {})["scheduler_phase"] = "PHASE_1"
        return {"ok": True, "message": "Phase 1 triggered manually"}

    @app.post("/control/validate_creds")
    def control_validate_creds():
        """Test Upstox auth with current credentials. On success, transition SETUP→IDLE."""
        # Reload credentials from disk (user may have just saved via /config/file/credentials)
        try:
            from utils.config_loader import load_configs
            load_configs(_state_ref)
        except Exception as e:
            return {"ok": False, "message": f"Failed to reload configs: {e}"}

        # Attempt Upstox authentication
        try:
            from utils.upstox_auth import authenticate_upstox
            ok = authenticate_upstox(_state_ref)
        except Exception as e:
            return {"ok": False, "message": f"Auth error: {e}"}

        if not ok:
            return {"ok": False, "message": "Authentication failed — check API key, secret, TOTP, and PIN"}

        # Also fetch broker profile on success
        try:
            from utils.premarket_checks import _fetch_broker_profile
            _fetch_broker_profile(_state_ref)
        except Exception:
            pass

        # If scheduler is in SETUP, transition to IDLE (creds are now valid)
        phase = _state_ref.get("system", {}).get("scheduler_phase", "")
        if phase == "SETUP":
            _state_ref["system"]["scheduler_phase"] = "IDLE"

        profile = _state_ref.get("system", {}).get("broker_profile", {})
        name = profile.get("user_name", "")
        return {
            "ok": True,
            "message": f"Upstox connected — {name}" if name else "Upstox connected",
            "broker_name": name,
        }

    @app.post("/control/retry_phase1")
    def control_retry_phase1():
        """Retry Phase 1 after a failure. Only works from PHASE_1_FAIL state."""
        phase = _state_ref.get("system", {}).get("scheduler_phase", "N/A")
        if phase != "PHASE_1_FAIL":
            raise HTTPException(400, f"Can only retry from PHASE_1_FAIL, current: {phase}")
        _state_ref["system"]["scheduler_phase"] = "PHASE_1"
        return {"ok": True, "message": "Retrying Phase 1"}

    @app.post("/control/auto_continue")
    def control_auto_continue(body: dict):
        """Toggle auto_continue_daily. Body: {"enabled": true/false}"""
        enabled = body.get("enabled", True)
        try:
            with _state_ref["locks"]["config"]:
                _state_ref["config"].setdefault("daily_scheduler", {})["auto_continue_daily"] = enabled
        except (KeyError, TypeError):
            pass
        return {"ok": True, "auto_continue_daily": enabled}

    @app.get("/scheduler/status")
    def scheduler_status():
        """Detailed scheduler status."""
        system = _state_ref.get("system", {})
        ds_cfg = _state_ref.get("config", {}).get("daily_scheduler", {})
        return {
            "enabled":              ds_cfg.get("enabled", False),
            "phase":                system.get("scheduler_phase", "N/A"),
            "auto_continue_daily":  ds_cfg.get("auto_continue_daily", False),
            "use_manual_timings":   ds_cfg.get("use_manual_timings", False),
            "premarket_check_time": ds_cfg.get("premarket_check_time", "08:00:00"),
            "preflight_result":     _summarize_preflight(system.get("preflight_result")),
        }

    @app.post("/control/exit_position/{position_id}")
    def control_exit_position(position_id: str):
        """Set exit trigger on a single position by ID. The monitor loop executes the exit."""
        try:
            with _state_ref["locks"]["positions"]:
                all_pos = _state_ref["positions"]["positions"]
                for p in all_pos:
                    if p.get("position_details", {}).get("id") == position_id:
                        status = p.get("position_details", {}).get("status", "")
                        if status == "ACTIVE":
                            trigger = p.get("exit_details", {}).get("trigger")
                            if trigger:
                                return {"ok": True, "message": f"Exit already in progress ({trigger})"}
                            p["exit_details"]["trigger"] = "MANUAL"
                            p["exit_details"]["manual_source"] = "gui_single"
                            p["exit_details"]["manual_already_closed"] = False
                            return {"ok": True, "message": f"Manual exit set for {position_id}"}
                        if status == "CLOSED":
                            return {"ok": True, "message": "Position already closed"}
                        return {"ok": False, "message": f"Position status: {status}"}
            return {"ok": False, "message": f"Position not found: {position_id}"}
        except Exception as e:
            raise HTTPException(500, str(e))

    @app.post("/control/exit_positions")
    def control_exit_positions():
        try:
            marked = 0
            with _state_ref["locks"]["positions"]:
                all_pos = _state_ref["positions"]["positions"]
                for p in all_pos:
                    if p.get("position_details", {}).get("status") == "ACTIVE":
                        p["exit_details"]["trigger"] = "MANUAL"
                        p["exit_details"]["manual_source"] = "gui_bulk"
                        p["exit_details"]["manual_already_closed"] = False
                        marked += 1
            return {"ok": True, "message": f"Manual exit set for {marked} active position(s)"}
        except Exception as e:
            return {"ok": False, "message": str(e)}

    # ── Artifacts ─────────────────────────────────────────────────────────

    @app.get("/artifacts/list")
    def list_artifacts():
        try:
            analysis_dir = Path(_state_ref.get("config", {}).get("paths", {}).get("analysis", ""))
            artifacts_dir = analysis_dir / "artifacts"
            if not artifacts_dir.exists():
                return []

            files = sorted(
                [p for p in artifacts_dir.iterdir() if p.is_file()],
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            out = []
            for fp in files[:100]:
                st = fp.stat()
                out.append({
                    "name": fp.name,
                    "size": st.st_size,
                    "mtime": st.st_mtime,
                    "updated_at": datetime.fromtimestamp(st.st_mtime, tz=_IST).isoformat(),
                })
            return out
        except Exception as e:
            raise HTTPException(500, str(e))

    @app.post("/artifacts/generate")
    def generate_artifacts():
        try:
            from utils.artifacts import prepare_session_artifacts
            result = prepare_session_artifacts(_state_ref, reason="manual")
            return {"ok": True, "result": result}
        except Exception as e:
            raise HTTPException(500, str(e))

    @app.get("/artifacts/download")
    def download_artifact(filename: str):
        try:
            if not filename or "/" in filename or "\\" in filename:
                raise HTTPException(400, "Invalid filename")

            analysis_dir = Path(_state_ref.get("config", {}).get("paths", {}).get("analysis", ""))
            artifacts_dir = analysis_dir / "artifacts"
            file_path = artifacts_dir / filename

            if not file_path.exists() or not file_path.is_file():
                raise HTTPException(404, f"Artifact not found: {filename}")

            return FileResponse(
                path=str(file_path),
                filename=file_path.name,
                media_type="application/octet-stream",
            )
        except HTTPException:
            raise
        except Exception as e:
            raise HTTPException(500, str(e))

    # ── Kill Switch ─────────────────────────────────────────────────────

    @app.post("/control/kill_switch")
    def control_kill_switch():
        """Emergency kill: pause trading, exit all active positions, prevent re-entry."""
        system = _state_ref.get("system", {})
        system["manual_pause"] = True
        system["trading_active"] = False
        system["kill_switch_active"] = True

        # Exit all active positions
        marked = 0
        try:
            with _state_ref["locks"]["positions"]:
                for p in _state_ref["positions"]["positions"]:
                    if p.get("position_details", {}).get("status") == "ACTIVE":
                        p["exit_details"]["trigger"] = "KILL_SWITCH"
                        p["exit_details"]["manual_source"] = "gui_kill_switch"
                        p["exit_details"]["manual_already_closed"] = False
                        marked += 1
        except (KeyError, TypeError):
            pass

        return {"ok": True, "message": f"Kill switch activated. Exiting {marked} position(s)."}

    # ── Snapshots ────────────────────────────────────────────────────────

    @app.get("/snapshots/{name}")
    def get_snapshot(name: str):
        """Read a snapshot CSV and return as leaderboard JSON.

        Returns {top_gainers: [...], top_losers: [...]} split by change_pct.
        Frontend AnalyticsPage expects this structure for all snapshot tabs.
        """
        import csv as _csv

        name_map = {
            "pre_market":            "pre_market_09_08.csv",
            "pre_market_leaderboard": "pre_market_09_08.csv",
            "post_settlement":       "pre_market_settlement_09_10.csv",
            "market_open":           "market_open_09_15.csv",
            "eod":                   "eod_15_30.csv",
            "live_leaderboard":      "live_leaderboard.csv",
        }
        filename = name_map.get(name)
        if not filename:
            raise HTTPException(404, f"Unknown snapshot: {name}")

        snapshots_dir = Path(
            _state_ref.get("config", {}).get("paths", {}).get("snapshots", "data/snapshots")
        )
        filepath = snapshots_dir / filename
        if not filepath.exists():
            return {"top_gainers": [], "top_losers": [], "file": filename, "exists": False}

        try:
            with open(filepath, "r", encoding="utf-8") as f:
                reader = _csv.DictReader(f)
                rows = list(reader)
            # Convert numeric fields
            for row in rows:
                for key in ("ltp", "prev_close", "open", "high", "low", "change_pct", "volume"):
                    if key in row:
                        try:
                            row[key] = float(row[key])
                        except (ValueError, TypeError):
                            pass
            # Sort all stocks for gainers (desc) and losers (asc) views
            # Both lists contain ALL stocks, just sorted differently
            top_gainers = sorted(rows, key=lambda r: r.get("change_pct", 0), reverse=True)
            top_losers  = sorted(rows, key=lambda r: r.get("change_pct", 0))
            return {
                "top_gainers": top_gainers,
                "top_losers":  top_losers,
                "file": filename,
                "exists": True,
            }
        except Exception as e:
            raise HTTPException(500, str(e))

    # ── Analytics ────────────────────────────────────────────────────────

    @app.get("/analytics/overtakes")
    def get_overtakes():
        """Return today's overtake events from disk (signals CSV)."""
        overtakes = _load_overtakes(_state_ref)
        return {"overtakes": overtakes}

    @app.get("/analytics/insights")
    def analytics_insights():
        """Historical performance aggregated across ALL sessions: overall
        totals, a per-strategy breakdown, and a per-date P&L series. Reads the
        immutable positions_summary.csv from every data/{date}/strategies/*
        folder."""
        import csv as _csv

        overall = {"trades": 0, "wins": 0, "losses": 0, "pnl": 0.0,
                   "gross_profit": 0.0, "gross_loss": 0.0, "charges": 0.0}
        by_strategy: Dict[str, Dict[str, float]] = {}
        by_date: Dict[str, Dict[str, float]] = {}

        data_dir = ROOT / "data"
        if not data_dir.exists():
            return {"overall": overall, "by_strategy": [], "by_date": []}

        for date_dir in sorted(data_dir.iterdir()):
            if not date_dir.is_dir() or len(date_dir.name) != 10 or date_dir.name[4] != "-":
                continue
            strats = date_dir / "strategies"
            if not strats.exists():
                continue
            date_pnl = 0.0
            date_trades = 0
            for strat_dir in sorted(strats.iterdir()):
                csv_path = strat_dir / "orders" / "positions_summary.csv"
                if not csv_path.exists():
                    continue
                try:
                    with open(csv_path, "r", encoding="utf-8") as f:
                        for row in _csv.DictReader(f):
                            pnl = float(row["pnl"]) if row.get("pnl") else 0.0
                            charges = float(row.get("charges_simulated", 0) or 0)
                            outcome = (row.get("outcome") or "").upper()
                            sid = row.get("strategy_id", "") or "unknown"
                            s = by_strategy.setdefault(sid, {
                                "trades": 0, "wins": 0, "losses": 0, "pnl": 0.0,
                                "gross_profit": 0.0, "gross_loss": 0.0})
                            s["trades"] += 1; s["pnl"] += pnl
                            overall["trades"] += 1; overall["pnl"] += pnl
                            overall["charges"] += charges
                            date_pnl += pnl; date_trades += 1
                            if outcome == "WIN" or (not outcome and pnl > 0):
                                s["wins"] += 1; s["gross_profit"] += pnl
                                overall["wins"] += 1; overall["gross_profit"] += pnl
                            elif outcome == "LOSS" or (not outcome and pnl < 0):
                                s["losses"] += 1; s["gross_loss"] += pnl
                                overall["losses"] += 1; overall["gross_loss"] += pnl
                except Exception:
                    continue
            if date_trades > 0:
                by_date[date_dir.name] = {"pnl": round(date_pnl, 2), "trades": date_trades}

        def _finish(d: Dict[str, float]) -> Dict[str, Any]:
            t = d.get("trades", 0)
            w = d.get("wins", 0)
            gl = d.get("gross_loss", 0.0)
            gp = d.get("gross_profit", 0.0)
            return {
                **{k: round(v, 2) if isinstance(v, float) else v for k, v in d.items()},
                "win_rate": round(w / t * 100, 1) if t else 0.0,
                "avg_pnl": round(d.get("pnl", 0.0) / t, 2) if t else 0.0,
                "profit_factor": round(gp / abs(gl), 2) if gl < 0 else (gp if gp else 0.0),
            }

        strat_rows = [{"strategy": sid, **_finish(vals)}
                      for sid, vals in sorted(by_strategy.items(),
                                              key=lambda kv: kv[1]["pnl"], reverse=True)]
        date_rows = [{"date": d, **v} for d, v in sorted(by_date.items())]
        best = max(date_rows, key=lambda r: r["pnl"], default=None)
        worst = min(date_rows, key=lambda r: r["pnl"], default=None)

        return {
            "overall": {**_finish(overall),
                        "sessions": len(date_rows),
                        "best_day": best, "worst_day": worst},
            "by_strategy": strat_rows,
            "by_date": date_rows,
        }

    # ── Reports ──────────────────────────────────────────────────────────

    @app.get("/reports/dates")
    def report_dates():
        """List available report dates (subdirs in data/)."""
        data_dir = ROOT / "data"
        if not data_dir.exists():
            return {"dates": []}
        dates = sorted(
            [d.name for d in data_dir.iterdir()
             if d.is_dir() and len(d.name) == 10 and d.name[4] == "-"],
            reverse=True,
        )
        return {"dates": dates}

    def _strategy_dirs(date: str):
        """Yield all strategy dirs for a date: data/{date}/strategies/*/"""
        strats = ROOT / "data" / date / "strategies"
        if strats.exists():
            for d in sorted(strats.iterdir()):
                if d.is_dir():
                    yield d

    @app.get("/reports/{date}/positions")
    def report_positions(date: str):
        """Return closed position snapshots for a given date (flattened for frontend)."""
        positions = []
        for strat_dir in _strategy_dirs(date):
            positions_dir = strat_dir / "orders" / "positions"
            if not positions_dir.exists():
                continue
            for fp in sorted(positions_dir.glob("*.json")):
                try:
                    raw = json.loads(fp.read_text(encoding="utf-8"))
                    pos = raw.get("position_data", raw)
                    inst = pos.get("instrument_details", {})
                    ent  = pos.get("entry_details", {})
                    ext  = pos.get("exit_details", {})
                    stat = pos.get("position_stats", {})
                    pd   = pos.get("position_details", {})
                    positions.append({
                        "position_id":  pd.get("id", ""),
                        "symbol":       inst.get("symbol", ""),
                        "option_type":  inst.get("option_type", ""),
                        "strike":       inst.get("strike", 0),
                        "entry_price":  ent.get("filled_price", 0),
                        "exit_price":   ext.get("filled_price", 0),
                        "pnl":          stat.get("final_pnl", 0),
                        "pnl_pct":      stat.get("final_pnl_pct", 0),
                        "trigger":      ext.get("trigger", ""),
                        "hold_time":    f"{stat.get('holding_time_seconds', 0):.0f}s",
                        "mode":         pd.get("mode", ""),
                        "outcome":      pd.get("outcome", ""),
                        "direction":    pd.get("direction", ""),
                        "category":     pd.get("category", ""),
                        "quantity":     inst.get("quantity", 0),
                        "entry_time":   ent.get("fill_time_ist", ""),
                        "exit_time":    ext.get("fill_time_ist", ""),
                    })
                except Exception:
                    continue
        return {"positions": positions}

    @app.get("/reports/{date}/positions/full")
    def report_positions_full(date: str):
        """Return full position records (nested schema) for a date, for the
        Reports → Trades Detail expandable detail panel (same shape the Trades
        page uses for closed positions)."""
        positions = []
        for strat_dir in _strategy_dirs(date):
            positions_dir = strat_dir / "orders" / "positions"
            if not positions_dir.exists():
                continue
            for fp in sorted(positions_dir.glob("*.json")):
                try:
                    raw = json.loads(fp.read_text(encoding="utf-8"))
                    pos = raw.get("position_data", raw)
                    positions.append(pos)
                except Exception:
                    continue
        return {"positions": positions}

    @app.get("/reports/{date}/trades")
    def report_trades(date: str):
        """Return closed trades for a given date (from positions_summary.csv)."""
        import csv as _csv
        trades = []
        for strat_dir in _strategy_dirs(date):
            csv_path = strat_dir / "orders" / "positions_summary.csv"
            if not csv_path.exists():
                continue
            try:
                with open(csv_path, "r", encoding="utf-8") as f:
                    for row in _csv.DictReader(f):
                        opt = row.get("option_type", "")
                        trades.append({
                            "symbol":      row.get("symbol", ""),
                            "strategy":    row.get("strategy_id", ""),
                            "category":    row.get("category", ""),
                            "option_type": opt,
                            "strike":      row.get("strike", ""),
                            "direction":   row.get("direction", ""),
                            "entry_price": float(row["entry_filled_price"]) if row.get("entry_filled_price") else 0,
                            "exit_price":  float(row["exit_filled_price"])  if row.get("exit_filled_price")  else 0,
                            "entry_time":  row.get("entry_fill_time_ist", ""),
                            "exit_time":   row.get("exit_fill_time_ist",  ""),
                            "quantity":    int(row["quantity"]) if row.get("quantity") else 0,
                            "pnl":         float(row["pnl"]) if row.get("pnl") else 0,
                            "pnl_pct":     float(row["pnl_pct"]) if row.get("pnl_pct") else 0,
                            "trigger":     row.get("exit_trigger", ""),
                            "outcome":     row.get("outcome", ""),
                            "hold_time":   f"{float(row.get('holding_seconds', 0)):.0f}s",
                        })
            except Exception:
                continue
        return {"trades": trades}

    @app.get("/reports/{date}/signals")
    def report_signals(date: str):
        """Return signal log for a given date, mapped to frontend column names."""
        import csv as _csv
        signals = []
        for strat_dir in _strategy_dirs(date):
            csv_path = strat_dir / "snapshots" / "signals_summary.csv"
            if not csv_path.exists():
                continue
            try:
                with open(csv_path, "r", encoding="utf-8") as f:
                    for row in _csv.DictReader(f):
                        reject = row.get("reject_reason", "").strip()
                        opt = row.get("option_type", "")
                        signals.append({
                            "time":           row.get("timestamp_ist", ""),
                            "strategy":       row.get("strategy_id", ""),
                            "symbol":         row.get("symbol", ""),
                            "category":       row.get("category", ""),
                            "direction":      "BULLISH" if opt == "CE" else "BEARISH" if opt == "PE" else "-",
                            "filters_result": reject if reject else "PASSED",
                            "status":         "REJECTED" if reject else "ACCEPTED",
                        })
            except Exception:
                continue
        return {"signals": signals}

    @app.get("/reports/{date}/overview")
    def report_overview(date: str):
        """Return summary stats for a given date."""
        import csv as _csv
        trades = []
        signals_accepted = 0
        signals_rejected = 0

        # Collect trades from positions_summary.csv
        for strat_dir in _strategy_dirs(date):
            csv_path = strat_dir / "orders" / "positions_summary.csv"
            if csv_path.exists():
                try:
                    with open(csv_path, "r", encoding="utf-8") as f:
                        for row in _csv.DictReader(f):
                            pnl = float(row["pnl"]) if row.get("pnl") else 0
                            entry_price = float(row["entry_filled_price"]) if row.get("entry_filled_price") else 0
                            exit_price  = float(row["exit_filled_price"]) if row.get("exit_filled_price") else 0
                            quantity    = int(row["quantity"]) if row.get("quantity") else 0
                            trades.append({
                                "symbol":      row.get("symbol", ""),
                                "pnl":         pnl,
                                "pnl_pct":     float(row["pnl_pct"]) if row.get("pnl_pct") else 0,
                                "outcome":     row.get("outcome", ""),
                                "hold_secs":   float(row.get("holding_seconds", 0)),
                                "category":    row.get("category", ""),
                                "option_type": row.get("option_type", ""),
                                "buy_amount":  round(entry_price * quantity, 2),
                                "sell_amount": round(exit_price * quantity, 2),
                            })
                except Exception:
                    pass

            # Count signals
            sig_path = strat_dir / "snapshots" / "signals_summary.csv"
            if sig_path.exists():
                try:
                    with open(sig_path, "r", encoding="utf-8") as f:
                        for row in _csv.DictReader(f):
                            if row.get("reject_reason", "").strip():
                                signals_rejected += 1
                            else:
                                signals_accepted += 1
                except Exception:
                    pass

        total_trades = len(trades)
        wins   = [t for t in trades if t["outcome"] == "WIN"]
        losses = [t for t in trades if t["outcome"] == "LOSS"]
        total_pnl = sum(t["pnl"] for t in trades)
        win_rate  = round(len(wins) / total_trades * 100, 1) if total_trades > 0 else 0

        best_trade  = max(trades, key=lambda t: t["pnl"]) if trades else None
        worst_trade = min(trades, key=lambda t: t["pnl"]) if trades else None
        avg_hold    = round(sum(t["hold_secs"] for t in trades) / total_trades, 1) if total_trades else 0

        total_buy_amount  = round(sum(t.get("buy_amount", 0) for t in trades), 2)
        total_sell_amount = round(sum(t.get("sell_amount", 0) for t in trades), 2)

        return {
            "date":              date,
            "total_trades":      total_trades,
            "wins":              len(wins),
            "losses":            len(losses),
            "total_pnl":         round(total_pnl, 2),
            "win_rate":          win_rate,
            "avg_win":           round(sum(t["pnl"] for t in wins) / len(wins), 2) if wins else 0,
            "avg_loss":          round(sum(t["pnl"] for t in losses) / len(losses), 2) if losses else 0,
            "best_trade":        {"symbol": best_trade["symbol"], "pnl": best_trade["pnl"]} if best_trade else None,
            "worst_trade":       {"symbol": worst_trade["symbol"], "pnl": worst_trade["pnl"]} if worst_trade else None,
            "avg_hold_seconds":  avg_hold,
            "signals_accepted":  signals_accepted,
            "signals_rejected":  signals_rejected,
            "signals_total":     signals_accepted + signals_rejected,
            "total_buy_amount":  total_buy_amount,
            "total_sell_amount": total_sell_amount,
        }

    @app.get("/reports/{date}/download")
    def report_download(date: str):
        """Download all report data for a date as a ZIP or Excel file."""
        import io
        import zipfile

        data_dir = ROOT / "data" / date
        if not data_dir.exists():
            raise HTTPException(404, f"No data for {date}")

        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            for fp in sorted(data_dir.rglob("*")):
                if fp.is_file() and fp.suffix in (".csv", ".json", ".log"):
                    zf.write(fp, fp.relative_to(data_dir))

        buf.seek(0)
        from fastapi.responses import StreamingResponse
        return StreamingResponse(
            buf,
            media_type="application/zip",
            headers={"Content-Disposition": f"attachment; filename=report_{date}.zip"},
        )

    # ── Logs ──────────────────────────────────────────────────────────────

    @app.get("/logs/files")
    def list_log_files():
        data_dir = ROOT / "data"
        if not data_dir.exists():
            return []
        today = datetime.now().strftime("%Y-%m-%d")
        today_dir = data_dir / today
        # Only list today's log files; fall back to all if today dir missing
        search_root = today_dir if today_dir.exists() else data_dir
        files = sorted(search_root.rglob("*.log"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        result = []
        for fp in files[:20]:
            try:
                size = fp.stat().st_size
                result.append({
                    "path":     str(fp.relative_to(ROOT)),
                    "name":     fp.name,
                    "folder":   fp.parent.name,
                    "size":     size,
                    "size_str": (f"{size / 1024:.1f} KB" if size < 1_048_576
                                 else f"{size / 1_048_576:.1f} MB"),
                    "mtime":    fp.stat().st_mtime,
                })
            except Exception:
                continue
        return result

    @app.get("/logs/content")
    def get_log_content(filepath: str, level: str = "ALL",
                        search: str = "", tags: str = ""):
        full = ROOT / filepath
        try:
            lines = full.read_text(encoding="utf-8", errors="replace").splitlines(True)
        except Exception as e:
            raise HTTPException(404, str(e))

        tag_list = [t.strip() for t in tags.split(",") if t.strip()] if tags else []
        out = []
        for line in lines:
            if level != "ALL" and level not in line:
                continue
            if search and search.lower() not in line.lower():
                continue
            if tag_list and not any(t.lower() in line.lower() for t in tag_list):
                continue
            out.append(line)
        return out

    # ── Per-strategy status rollup ────────────────────────────────────────

    @app.get("/strategies/status")
    def strategies_status():
        """Per-strategy: enabled flag, signal/position counts, PnL."""
        state = _state_ref
        try:
            from strategy.strategy_registry import STRATEGY_IDS, STRATEGY_META, is_enabled
        except Exception:
            return {"strategies": []}

        rollup = {sid: {"active": 0, "closed": 0, "failed": 0,
                        "pnl_realized": 0.0, "pnl_unrealized": 0.0}
                  for sid in STRATEGY_IDS}
        try:
            with state["locks"]["positions"]:
                for p in state["positions"]["positions"]:
                    pd  = p.get("position_details", {})
                    sid = pd.get("strategy_id", "leaderboard_overtake")
                    if sid not in rollup:
                        continue
                    status = pd.get("status", "")
                    ps = p.get("position_stats", {})
                    if status == "ACTIVE":
                        rollup[sid]["active"] += 1
                        rollup[sid]["pnl_unrealized"] += ps.get("pnl", 0.0)
                    elif status == "CLOSED":
                        rollup[sid]["closed"] += 1
                        rollup[sid]["pnl_realized"] += ps.get("final_pnl", 0.0)
                    elif status == "FAILED":
                        rollup[sid]["failed"] += 1
        except (KeyError, TypeError):
            pass

        out = []
        for sid in STRATEGY_IDS:
            r = rollup[sid]
            out.append({
                "id":          sid,
                "name":        STRATEGY_META[sid]["name"],
                "description": STRATEGY_META[sid]["description"],
                "enabled":     is_enabled(state, sid),
                "active":      r["active"],
                "closed":      r["closed"],
                "failed":      r["failed"],
                "pnl_realized":   round(r["pnl_realized"], 2),
                "pnl_unrealized": round(r["pnl_unrealized"], 2),
            })
        return {"strategies": out}

    # ── Static IP management (Upstox /v2/user/ip) ─────────────────────────

    def _access_token() -> str:
        auth_header = _state_ref.get("config", {}).get("headers", {}).get("Authorization", "")
        return auth_header.replace("Bearer ", "") if auth_header else ""

    @app.get("/control/static_ip")
    def get_static_ip():
        """Current registered static IPs + this server's public IP."""
        import requests as _rq
        token = _access_token()
        if not token:
            raise HTTPException(400, "No access token yet (authenticate first)")
        public_ip = ""
        try:
            public_ip = _rq.get("https://api.ipify.org", timeout=5).text.strip()
        except Exception:
            pass
        try:
            resp = _rq.get(
                "https://api.upstox.com/v2/user/ip",
                headers={"Authorization": f"Bearer {token}", "Accept": "application/json"},
                timeout=10,
            )
            parsed = resp.json()
            if resp.status_code == 200 and parsed.get("status") == "success":
                return {"ok": True, "registered": parsed.get("data"), "public_ip": public_ip}
            return {"ok": False, "message": f"HTTP {resp.status_code}: {parsed}",
                    "public_ip": public_ip}
        except Exception as e:
            return {"ok": False, "message": str(e), "public_ip": public_ip}

    @app.post("/control/static_ip")
    def update_static_ip(body: dict):
        """Update the registered static IP.

        WARNING (Upstox API contract): a successful update INVALIDATES all
        access tokens and is rate-limited to once per calendar week. The
        frontend requires typed confirmation before calling this.
        """
        import requests as _rq
        token = _access_token()
        if not token:
            raise HTTPException(400, "No access token yet (authenticate first)")
        primary = str(body.get("primary_ip", "")).strip()
        if not primary:
            raise HTTPException(400, "primary_ip required")
        payload = {"primary_ip": primary}
        secondary = str(body.get("secondary_ip", "")).strip()
        if secondary:
            payload["secondary_ip"] = secondary
        try:
            resp = _rq.put(
                "https://api.upstox.com/v2/user/ip",
                headers={"Authorization": f"Bearer {token}",
                         "Accept": "application/json",
                         "Content-Type": "application/json"},
                json=payload, timeout=10,
            )
            parsed = resp.json()
            if resp.status_code == 200 and parsed.get("status") == "success":
                d = parsed.get("data") or {}
                _log.warning(f"STATIC IP UPDATED to {primary} — "
                             f"tokens_invalidated={d.get('access_tokens_invalidated')}")
                return {"ok": True, "data": d,
                        "tokens_invalidated": bool(d.get("access_tokens_invalidated", False))}
            return {"ok": False, "message": f"HTTP {resp.status_code}: {parsed}"}
        except Exception as e:
            return {"ok": False, "message": str(e)}

    # ── WebSocket push (frontend live updates without polling) ───────────

    @app.websocket("/ws")
    async def ws_endpoint(websocket: WebSocket):
        """Topic-based push channel. Client subscribes with
        {"subscribe": ["status", "leaderboard", "option_flow", "positions", "summary"]}.
        Falls back gracefully — the REST polling endpoints stay untouched."""
        import asyncio
        from fastapi import WebSocketDisconnect

        await websocket.accept()
        topics = {"status"}
        reader_task = None

        async def _reader():
            nonlocal topics
            while True:
                msg = await websocket.receive_json()
                subs = msg.get("subscribe")
                if isinstance(subs, list):
                    topics = set(str(t) for t in subs) or {"status"}

        try:
            reader_task = asyncio.create_task(_reader())
            last_sent: dict = {}
            while True:
                payloads = _ws_collect(_state_ref, topics)
                for topic, payload in payloads.items():
                    fingerprint = json.dumps(payload, sort_keys=True, default=str)
                    if last_sent.get(topic) != fingerprint:
                        await websocket.send_json({"topic": topic, "data": payload})
                        last_sent[topic] = fingerprint
                await asyncio.sleep(1.0)
        except (WebSocketDisconnect, Exception):
            pass
        finally:
            if reader_task is not None:
                reader_task.cancel()

    return app


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _set_nested(d: dict, key_path: str, value) -> None:
    keys = key_path.split(".")
    for k in keys[:-1]:
        if not isinstance(d.get(k), dict):
            d[k] = {}
        d = d[k]
    d[keys[-1]] = value


def _ws_collect(state: dict, topics: set) -> dict:
    """Build payloads for the subscribed /ws topics. Read-only; every section
    is individually guarded so a sparse early-startup state never breaks the
    push loop."""
    out: dict = {}

    if "status" in topics:
        try:
            system = state.get("system", {})
            active = []
            with state["locks"]["positions"]:
                active = [_slim_position(p) for p in state["positions"]["positions"]
                          if p.get("position_details", {}).get("status") == "ACTIVE"]
            out["status"] = {
                "is_running":       system.get("is_running", False),
                "trading_active":   system.get("trading_active", True),
                "manual_pause":     system.get("manual_pause", False),
                "session_date":     system.get("session_date", ""),
                "market_status":    system.get("market_status", "CLOSED"),
                "scheduler_phase":  system.get("scheduler_phase", "N/A"),
                "mode":             state.get("config", {}).get("strategy", {})
                                         .get("trading_mode", {}).get("mode", "paper"),
                "active_positions": len(active),
                "positions_active": active,
                "broker_name":      system.get("broker_profile", {}).get("user_name", ""),
                "broker_email":     system.get("broker_profile", {}).get("email", ""),
                "auto_continue_daily": state.get("config", {}).get("daily_scheduler", {})
                                            .get("auto_continue_daily", False),
            }
        except Exception:
            pass

    if "leaderboard" in topics:
        try:
            with state["locks"]["market_data"]:
                lb = state["market_data"].get("leaderboard", {})
                out["leaderboard"] = {
                    "top_gainers":  list(lb.get("top_gainers", [])),
                    "top_losers":   list(lb.get("top_losers", [])),
                    "last_updated": lb.get("last_updated", 0.0),
                    "nifty_index":  dict(state["market_data"].get("nifty_index", {})),
                }
        except Exception:
            pass

    if "option_flow" in topics:
        try:
            with state["locks"]["market_data"]:
                flow = state["market_data"].get("option_flow", {})
                out["option_flow"] = {
                    "rows":              list(flow.get("rows", {}).values()),
                    "overtake_history":  list(flow.get("overtake_history", []))[-100:],
                    "last_updated":      flow.get("last_updated", 0.0),
                }
        except Exception:
            pass

    if "summary" in topics:
        try:
            date = state.get("system", {}).get("session_date", "") or \
                   datetime.now(_IST).strftime("%Y-%m-%d")
            strats = ROOT / "data" / date / "strategies"
            if strats.exists():
                for d in sorted(strats.iterdir()):
                    sp = d / "day_summary.json"
                    if sp.exists():
                        out["summary"] = json.loads(sp.read_text(encoding="utf-8"))
                        break
        except Exception:
            pass

    if "orders" in topics:
        try:
            updates = state.get("orders_stream", {}).get("updates")
            if updates is not None:
                out["orders"] = list(updates)[-50:]
        except Exception:
            pass

    return out


def _broker_profile_watchdog(state: dict) -> None:
    """Populate system.broker_profile if it's empty (e.g. after a restart the
    pre-market fetch never re-ran, leaving the Account card blank). Retries
    quietly until a token exists and the fetch succeeds; then hourly."""
    while True:
        try:
            profile = state.get("system", {}).get("broker_profile", {})
            token   = state.get("config", {}).get("headers", {}).get("Authorization", "")
            if token and not profile.get("user_name"):
                from utils.premarket_checks import _fetch_broker_profile
                _fetch_broker_profile(state)
                if state.get("system", {}).get("broker_profile", {}).get("user_name"):
                    _log.info("broker profile hydrated (watchdog)")
        except Exception:
            pass
        time.sleep(60 if not state.get("system", {}).get("broker_profile", {}).get("user_name")
                   else 3600)


def _summarize_preflight(result):
    """Compact summary of preflight result for API responses."""
    if not result:
        return None
    return {
        "passed": result.get("passed", False),
        "checks": [
            {"name": name, "ok": ok, "detail": detail}
            for name, ok, detail in result.get("results", [])
        ],
    }


def _apply_system_to_ssot(state: dict, sys_cfg: dict) -> None:
    """Mirror relevant system_configs sections into the flat SSOT."""
    try:
        with state["locks"]["config"]:
            cfg = state["config"]
            for key in ("api_server", "gui_auth"):
                if key in sys_cfg:
                    cfg[key] = sys_cfg[key]
            mkt = sys_cfg.get("market", {})
            if mkt:
                cfg["ignore_market_hours"] = mkt.get(
                    "ignore_market_hours", cfg.get("ignore_market_hours", False))
                if "timing" in mkt:
                    cfg.setdefault("timing", {}).update(mkt["timing"])
    except Exception:
        pass
