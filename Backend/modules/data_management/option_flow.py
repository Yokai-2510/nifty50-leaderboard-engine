"""
option_flow — per-symbol option order-flow analytics and volume-overtake tracking.

This module is data-management only: it aggregates the aggressor-classified
CE/PE buy/sell volume accumulated by websocket_data into per-symbol metrics,
maintains a Flow-Ratio leaderboard, and logs rank-1 overtakes on that
leaderboard ("volume overtakes") — mirroring overtake_tracker semantics.

Metrics per symbol (contracts unless noted):
  nd  Net Delta          = ceΔ − peΔ         (ceΔ = CE buy − CE sell, peΔ likewise)
  dv  Delta Velocity     = ΔND / Δt          (contracts/sec between cycles)
  da  Delta Acceleration = ΔDV / Δt          (contracts/sec² between cycles)
  fr  Flow Ratio         = (CE buy + PE sell + 1) / (CE sell + PE buy + 1)
                           bullish flow ÷ bearish flow; >1 bullish, <1 bearish.
                           +1 smoothing keeps it finite and stable early-session.

Flow:
  1. track_option_flow: thread entry point; drives the update loop each cycle.
  2. update_option_flow: aggregate → metrics → rankings → overtake detection.
  3. detect_volume_overtakes: pure; rank-1 change on the FR leaderboard
     (BULLISH = highest FR, BEARISH = lowest FR), same visibility rule as
     overtake_tracker (new rank-1 must have been previously ranked > 1).

State (under market_data lock):
  state["market_data"]["option_flow"] = {
      "rows":             {symbol: {...metrics...}},
      "bullish_ranking":  [...], "bearish_ranking": [...],
      "overtake_history": [...],   # bounded; served by /analytics/volume_overtakes
      "last_updated":     epoch,
  }

Notes:
  - No strategy logic; analytics/display only. Nothing reads this for trading.
  - Overtakes also append to data/{session_date}/volume_overtakes.csv so the
    log survives restarts (in-memory history is the primary read path).
"""

import csv
import time
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from loguru import logger
from utils.utilities import is_market_active

_IST = ZoneInfo("Asia/Kolkata")
_log = logger.bind(module="OPTFLOW")

ROOT = Path(__file__).resolve().parent.parent.parent   # Backend/

_CSV_FIELDS = [
    "timestamp_ist", "category", "symbol", "old_rank", "new_rank",
    "prev_fr", "curr_fr", "previous_rank_1", "previous_rank_1_fr",
    "nd", "dv", "da", "ce_delta", "pe_delta",
]


def track_option_flow(state: dict) -> None:
    # Thread entry point. Continuously computes flow metrics + volume overtakes.
    cfg = state["config"]["strategy"].get("option_flow", {})
    update_interval = cfg.get("update_interval_ms", 1000) / 1000.0

    while state["system"]["is_running"]:
        try:
            state["system"]["heartbeats"]["option_flow"] = time.time()

            if not is_market_active(state):
                time.sleep(max(update_interval, 0.25))
                continue
            update_option_flow(state)
            time.sleep(update_interval)
        except Exception as e:
            _log.opt(exception=True).error(f"OPTION FLOW ERROR: {e}")
            time.sleep(1)


def update_option_flow(state: dict) -> None:
    # Orchestrator: aggregate flows → per-symbol metrics → rankings → overtakes.
    cfg = state["config"]["strategy"].get("option_flow", {})
    min_total_volume = cfg.get("min_total_volume", 5000)
    max_history      = cfg.get("max_history", 1000)

    now     = time.time()
    now_ist = datetime.fromtimestamp(now, tz=_IST).isoformat(timespec="milliseconds")

    with state["locks"]["market_data"]:
        options = state["market_data"]["options"]
        flow    = state["market_data"].setdefault("option_flow", {
            "rows": {}, "bullish_ranking": [], "bearish_ranking": [],
            "overtake_history": [], "last_updated": 0.0,
        })
        prev_rows     = flow["rows"]
        prev_bullish  = flow["bullish_ranking"]
        prev_bearish  = flow["bearish_ranking"]

        rows = {}
        for symbol, agg in _aggregate_flows(options).items():
            rows[symbol] = compute_metrics(symbol, agg, prev_rows.get(symbol), now)

        bullish, bearish = _rank_by_flow_ratio(rows, min_total_volume, now, now_ist)

        flow["rows"]            = rows
        flow["bullish_ranking"] = bullish
        flow["bearish_ranking"] = bearish
        flow["last_updated"]    = now

    # Overtake detection outside the market_data lock (mirrors leaderboard.py)
    overtakes  = detect_volume_overtakes(prev_bullish, bullish, "BULLISH", now, now_ist)
    overtakes += detect_volume_overtakes(prev_bearish, bearish, "BEARISH", now, now_ist)

    if overtakes:
        with state["locks"]["market_data"]:
            history = state["market_data"]["option_flow"]["overtake_history"]
            history.extend(overtakes)
            del history[:-max_history]
        _persist_overtakes(state, overtakes)


# ---------------------------------------------------------------------------
# Aggregate step
# ---------------------------------------------------------------------------

def _aggregate_flows(options: dict) -> dict:
    # Sums per-strike flow accumulators into per-symbol CE/PE buy/sell totals.
    out = {}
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
            out[symbol] = (ce_buy, ce_sell, pe_buy, pe_sell)
    return out


# ---------------------------------------------------------------------------
# Metrics step
# ---------------------------------------------------------------------------

def compute_metrics(symbol: str, agg: tuple, prev: dict | None, now: float) -> dict:
    # Pure per-symbol metrics: ND, DV, DA, FR from session-cumulative flow totals.
    ce_buy, ce_sell, pe_buy, pe_sell = agg
    ce_delta = ce_buy - ce_sell
    pe_delta = pe_buy - pe_sell
    nd = ce_delta - pe_delta
    fr = (ce_buy + pe_sell + 1) / (ce_sell + pe_buy + 1)

    dv = da = 0.0
    if prev is not None:
        dt = now - prev["computed_at"]
        if dt > 0:
            dv = (nd - prev["nd"]) / dt
            da = (dv - prev["dv"]) / dt

    return {
        "symbol":          symbol,
        "ce_buy_volume":   ce_buy,
        "ce_sell_volume":  ce_sell,
        "ce_delta":        ce_delta,
        "pe_buy_volume":   pe_buy,
        "pe_sell_volume":  pe_sell,
        "pe_delta":        pe_delta,
        "nd":              nd,
        "dv":              round(dv, 2),
        "da":              round(da, 3),
        "fr":              round(fr, 4),
        "total_volume":    ce_buy + ce_sell + pe_buy + pe_sell,
        "computed_at":     now,
    }


def _rank_by_flow_ratio(rows: dict, min_total_volume: int,
                        timestamp_epoch: float, timestamp_ist: str) -> tuple:
    # Ranks eligible symbols by FR. Bullish rank 1 = highest FR; bearish = lowest.
    eligible = [r for r in rows.values() if r["total_volume"] >= min_total_volume]
    by_fr = sorted(eligible, key=lambda r: r["fr"], reverse=True)

    def _with_rank(items):
        return [
            {
                "rank":            idx,
                "symbol":          r["symbol"],
                "fr":              r["fr"],
                "nd":              r["nd"],
                "dv":              r["dv"],
                "da":              r["da"],
                "ce_delta":        r["ce_delta"],
                "pe_delta":        r["pe_delta"],
                "timestamp_epoch": timestamp_epoch,
                "timestamp_ist":   timestamp_ist,
            }
            for idx, r in enumerate(items, start=1)
        ]

    return _with_rank(by_fr), _with_rank(by_fr[::-1])


# ---------------------------------------------------------------------------
# Overtake step
# ---------------------------------------------------------------------------

def detect_volume_overtakes(
    prev_ranking:    list,
    curr_ranking:    list,
    category:        str,
    timestamp_epoch: float,
    timestamp_ist:   str
) -> list:
    # Pure function. Detects when a new symbol takes rank-1 on the FR leaderboard.
    # Same rule as overtake_tracker: the new rank-1 must have been previously
    # visible in the ranking at a rank > 1 (no debut jumps straight to rank 1).
    if not prev_ranking or not curr_ranking:
        return []

    prev_rank1 = prev_ranking[0]["symbol"]
    curr_rank1 = curr_ranking[0]["symbol"]

    if prev_rank1 == curr_rank1:
        return []

    prev_entry_of_new = next(
        (item for item in prev_ranking if item["symbol"] == curr_rank1),
        None
    )

    if prev_entry_of_new is None or prev_entry_of_new["rank"] <= 1:
        return []

    curr = curr_ranking[0]
    prev_leader_now = next(
        (item for item in curr_ranking if item["symbol"] == prev_rank1),
        None
    )

    overtake = {
        "timestamp":         timestamp_epoch,
        "timestamp_ist":     timestamp_ist,
        "category":          category,
        "symbol":            curr_rank1,
        "new_rank":          1,
        "old_rank":          prev_entry_of_new["rank"],
        "prev_fr":           prev_entry_of_new["fr"],
        "curr_fr":           curr["fr"],
        "nd":                curr["nd"],
        "dv":                curr["dv"],
        "da":                curr["da"],
        "ce_delta":          curr["ce_delta"],
        "pe_delta":          curr["pe_delta"],
        "previous_rank_1":   prev_rank1,
        "previous_rank_1_fr": prev_leader_now["fr"] if prev_leader_now else prev_ranking[0]["fr"],
    }

    _log.debug(f"VOLUME OVERTAKE {curr_rank1} ({category}) "
               f"#{prev_entry_of_new['rank']}→#1 | FR {prev_entry_of_new['fr']:.3f}"
               f"→{curr['fr']:.3f}")

    return [overtake]


# ---------------------------------------------------------------------------
# Persistence step
# ---------------------------------------------------------------------------

def _persist_overtakes(state: dict, overtakes: list) -> None:
    # Appends events to data/{session_date}/volume_overtakes.csv (restart-safe log).
    try:
        session_date = state.get("system", {}).get("session_date", "")
        if not session_date:
            session_date = datetime.now(_IST).strftime("%Y-%m-%d")
        day_dir = ROOT / "data" / session_date
        day_dir.mkdir(parents=True, exist_ok=True)
        path = day_dir / "volume_overtakes.csv"
        write_header = not path.exists()
        with open(path, "a", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=_CSV_FIELDS, extrasaction="ignore")
            if write_header:
                writer.writeheader()
            for evt in overtakes:
                writer.writerow(evt)
    except Exception as e:
        _log.warning(f"volume overtake CSV persist failed: {e}")


def load_volume_overtakes_from_disk(state: dict) -> list:
    # Reads today's volume_overtakes.csv (used by the API as a restart fallback).
    try:
        session_date = state.get("system", {}).get("session_date", "")
        if not session_date:
            session_date = datetime.now(_IST).strftime("%Y-%m-%d")
        path = ROOT / "data" / session_date / "volume_overtakes.csv"
        if not path.exists():
            return []
        out = []
        with open(path, "r", encoding="utf-8") as f:
            for row in csv.DictReader(f):
                for k in ("old_rank", "new_rank"):
                    if row.get(k, "").strip():
                        row[k] = int(row[k])
                for k in ("prev_fr", "curr_fr", "previous_rank_1_fr",
                          "nd", "dv", "da", "ce_delta", "pe_delta"):
                    if row.get(k, "").strip():
                        row[k] = float(row[k])
                out.append(row)
        return out
    except Exception:
        return []
