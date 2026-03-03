"""
entry_filters — all evaluation that happens before a signal is created.

Pipeline (in order, each step can reject and return early):
  1. check_signal_validity     — overtake new_rank must be 1.
  2. check_signal_filters      — stock volume + overtake churn / pair-flip guard.
  3. check_change_pct_threshold — minimum % move from prev_close (custom or auto from 9:10 snapshot).
  4. direction_prediction      — determines CE vs PE from config mode.
  5. check_direction_conflict  — GAINER+BEARISH or LOSER+BULLISH rejects (if reject_on_conflict).
  6. instrument_selection      — picks the option strike (custom or dynamic mode).
  7. check_option_filters      — spread, premium range, and option volume checks.

Functions:
  evaluate_entry              — full filter pipeline for overtake-based signals.
  evaluate_bootstrap_entry    — pipeline for market-open bootstrap (skips steps 1–3).
  check_signal_validity       — overtake new_rank must be 1.
  check_signal_filters        — volume + overtake churn.
  check_change_pct_threshold  — min % change from prev_close; supports auto-premarket mode.
  check_direction_conflict    — rejects direction mismatch with category.
  check_option_filters        — spread, premium, option volume.
  _filter_stock_volume        — stock volume check sub-filter.
  _filter_overtake_churn      — pair-flip and same-symbol cooldown sub-filter.
  _build_pair_key             — canonical sorted pair key for churn tracking.
  _filter_spread              — bid-ask spread sub-filter.
  _filter_premium_range       — option LTP min/max sub-filter.
  _filter_option_volume       — option volume sub-filter.

Notes:
  - Direction logic lives in strategy.direction_prediction (3 modes).
  - Instrument selection lives in strategy.instrument_selection (custom / dynamic).
  - To add a filter: write one function, wire it into the relevant pipeline step.
"""

import time
from typing import Optional


# ---------------------------------------------------------------------------
# EntryDecision — result returned by evaluate_entry
# ---------------------------------------------------------------------------

class EntryDecision:
    def __init__(self, passed: bool, option_type: str, strike: int,
                 option: dict, reject_reason: str, direction: str = ""):
        self.passed        = passed
        self.option_type   = option_type   # "CE" or "PE"
        self.strike        = strike
        self.option        = option
        self.reject_reason = reject_reason
        self.direction     = direction     # "BULLISH" / "BEARISH" / "NEUTRAL"


# ---------------------------------------------------------------------------
# Orchestrators
# ---------------------------------------------------------------------------

def evaluate_entry(state: dict, symbol: str, category: str, overtake: dict) -> EntryDecision:
    # Full filter pipeline for overtake-based signals. Returns on first failure.
    from data_management.websocket_data import get_option_ring_buffers_ref
    from strategy.direction_prediction  import predict_direction
    from strategy.instrument_selection  import select_instrument

    filters_cfg = state["config"]["strategy"]["entry_filters"]
    dir_cfg     = state["config"]["strategy"]["direction_prediction"]

    with state["locks"]["market_data"]:
        stock = state["market_data"]["stocks"].get(symbol, {})
        ltp   = stock.get("ltp", 0.0)

    if ltp <= 0:
        return EntryDecision(False, "", 0, {}, "NO_LTP")

    # 1. Signal validity
    valid, reason = check_signal_validity(overtake, state["config"]["strategy"])
    if not valid:
        return EntryDecision(False, "", 0, {}, reason)

    # 2. Signal filters (volume + overtake churn / pair-flip)
    with state["locks"]["market_data"]:
        stocks_snap = state["market_data"]["stocks"]
    passed, reason = check_signal_filters(state, overtake, stocks_snap, filters_cfg)
    if not passed:
        return EntryDecision(False, "", 0, {}, reason)

    # 3. Change % threshold filter
    passed, reason = check_change_pct_threshold(state, symbol, category,
                                                filters_cfg.get("change_pct_threshold", {}))
    if not passed:
        return EntryDecision(False, "", 0, {}, reason)

    # 4. Direction prediction → CE or PE
    option_ring_buffers        = get_option_ring_buffers_ref() or {}
    option_type, direction     = predict_direction(state, symbol, category, option_ring_buffers)

    # 5. Direction conflict check
    passed, reason = check_direction_conflict(direction, category, dir_cfg)
    if not passed:
        return EntryDecision(False, option_type, 0, {}, reason, direction)

    # 6. Instrument selection (picks the strike)
    option, strike, reason = select_instrument(state, symbol, option_type, ltp, option_ring_buffers)
    if option is None:
        return EntryDecision(False, option_type, 0, {}, reason, direction)

    # 7. Option-level filters
    passed, reason = check_option_filters(option, filters_cfg)
    if not passed:
        return EntryDecision(False, option_type, strike, {}, reason, direction)

    return EntryDecision(True, option_type, strike, option, "", direction)


def evaluate_bootstrap_entry(state: dict, symbol: str, category: str) -> EntryDecision:
    # Bootstrap pipeline: skips signal validity and signal filters (no overtake event).
    from data_management.websocket_data import get_option_ring_buffers_ref
    from strategy.direction_prediction  import predict_direction
    from strategy.instrument_selection  import select_instrument

    filters_cfg = state["config"]["strategy"]["entry_filters"]
    dir_cfg     = state["config"]["strategy"]["direction_prediction"]

    with state["locks"]["market_data"]:
        stock = state["market_data"]["stocks"].get(symbol, {})
        ltp   = stock.get("ltp", 0.0)

    if ltp <= 0:
        return EntryDecision(False, "", 0, {}, "NO_LTP")

    option_ring_buffers    = get_option_ring_buffers_ref() or {}
    option_type, direction = predict_direction(state, symbol, category, option_ring_buffers)

    passed, reason = check_direction_conflict(direction, category, dir_cfg)
    if not passed:
        return EntryDecision(False, option_type, 0, {}, reason, direction)

    option, strike, reason = select_instrument(state, symbol, option_type, ltp, option_ring_buffers)
    if option is None:
        return EntryDecision(False, option_type, 0, {}, reason, direction)

    passed, reason = check_option_filters(option, filters_cfg)
    if not passed:
        return EntryDecision(False, option_type, strike, {}, reason, direction)

    return EntryDecision(True, option_type, strike, option, "", direction)


# ---------------------------------------------------------------------------
# Step 1 — Signal validity
# ---------------------------------------------------------------------------

def check_signal_validity(overtake: dict, strategy_cfg: dict) -> tuple:
    # Checks that the overtake is meaningful enough to act on.
    if not overtake:
        return True, ""
    if overtake.get("new_rank", 0) != 1:
        return False, "NOT_RANK_1"
    return True, ""


# ---------------------------------------------------------------------------
# Step 2 — Signal filters
# ---------------------------------------------------------------------------

def check_signal_filters(state: dict, overtake: dict, stocks: dict, filters_cfg: dict) -> tuple:
    # Applies stock-level and overtake-level filters.
    passed, reason = _filter_stock_volume(overtake, stocks, filters_cfg.get("volume", {}))
    if not passed:
        return False, reason

    passed, reason = _filter_overtake_churn(
        state,
        overtake,
        filters_cfg.get("discard_overtakes", {})
    )
    if not passed:
        return False, reason

    return True, ""


def _filter_stock_volume(overtake: dict, stocks: dict, vol_cfg: dict) -> tuple:
    if not vol_cfg.get("enabled", False):
        return True, ""

    symbol  = overtake.get("symbol", "")
    volume  = stocks.get(symbol, {}).get("volume", 0)
    min_vol = vol_cfg.get("min_stock_volume", 10000)

    if volume < min_vol:
        return False, f"LOW_STOCK_VOLUME:{volume}"
    return True, ""


def _filter_overtake_churn(state: dict, overtake: dict, churn_cfg: dict) -> tuple:
    # Rejects repeated rank-1 ping-pong events (A↔B flips) and fast re-entries.
    if not churn_cfg.get("enabled", False):
        return True, ""

    symbol         = overtake.get("symbol", "")
    previous_rank1 = overtake.get("previous_rank_1", "")
    category       = overtake.get("category", "")
    now            = float(overtake.get("timestamp", time.time()))

    if not symbol or not previous_rank1 or not category:
        return True, ""

    reject_pair_flip = churn_cfg.get("reject_pair_flip", True)
    pair_cooldown    = float(churn_cfg.get("pair_cooldown_seconds", 0.0))
    symbol_cooldown  = float(churn_cfg.get("symbol_cooldown_seconds", 0.0))

    pair_key   = _build_pair_key(category, symbol, previous_rank1)
    symbol_key = f"{category}|{symbol}"
    reject     = ""

    with state["locks"]["strategy"]:
        strategy_state = state["strategy"]["state"]
        tracker = strategy_state.setdefault(
            "overtake_churn_tracker",
            {
                "last_by_category": {},
                "last_pair_ts":     {},
                "last_symbol_ts":   {}
            }
        )

        last_by_category = tracker.setdefault("last_by_category", {})
        last_pair_ts     = tracker.setdefault("last_pair_ts", {})
        last_symbol_ts   = tracker.setdefault("last_symbol_ts", {})

        if symbol_cooldown > 0:
            prev_symbol_ts = float(last_symbol_ts.get(symbol_key, 0.0))
            age            = now - prev_symbol_ts
            if prev_symbol_ts > 0 and age < symbol_cooldown:
                reject = f"OVERTAKE_SYMBOL_COOLDOWN:{symbol}:{age:.2f}s"

        if not reject and pair_cooldown > 0:
            prev_pair_ts = float(last_pair_ts.get(pair_key, 0.0))
            age          = now - prev_pair_ts
            if prev_pair_ts > 0 and age < pair_cooldown:
                reject = f"OVERTAKE_PAIR_COOLDOWN:{symbol}/{previous_rank1}:{age:.2f}s"

        if not reject and reject_pair_flip:
            last_evt = last_by_category.get(category)
            if last_evt:
                same_pair         = last_evt.get("pair_key", "") == pair_key
                opposite_rotation = (
                    last_evt.get("symbol", "") == previous_rank1 and
                    last_evt.get("previous_rank_1", "") == symbol
                )
                if same_pair and opposite_rotation:
                    reject = f"OVERTAKE_PAIR_FLIP:{symbol}<->{previous_rank1}"

        # Update tracker even on rejection so repeated churn stays blocked.
        last_by_category[category] = {
            "timestamp":       now,
            "symbol":          symbol,
            "previous_rank_1": previous_rank1,
            "pair_key":        pair_key
        }
        last_pair_ts[pair_key]     = now
        last_symbol_ts[symbol_key] = now

    return (reject == ""), reject


def _build_pair_key(category: str, symbol_a: str, symbol_b: str) -> str:
    left, right = sorted((symbol_a, symbol_b))
    return f"{category}|{left}|{right}"


# ---------------------------------------------------------------------------
# Step 3 — Change % threshold filter
# ---------------------------------------------------------------------------

def check_change_pct_threshold(state: dict, symbol: str, category: str, cfg: dict) -> tuple:
    # Rejects signals where the stock hasn't moved enough from prev_close.
    # mode "custom":       uses gainer_min_pct / loser_min_pct from config.
    # mode "auto_premarket": uses the #1 gainer/loser % from the 09:10 settlement snapshot.
    if not cfg.get("enabled", False):
        return True, ""

    with state["locks"]["market_data"]:
        stock      = state["market_data"]["stocks"].get(symbol, {})
        ltp        = stock.get("ltp", 0.0)
        prev_close = stock.get("prev_close", 0.0)

    if prev_close <= 0 or ltp <= 0:
        return True, ""

    change_pct = abs((ltp - prev_close) / prev_close * 100)
    mode       = cfg.get("mode", "custom")

    if mode == "auto_premarket":
        threshold = _get_premarket_threshold(state, category)
    else:
        key       = "gainer_min_pct" if category == "GAINER" else "loser_min_pct"
        threshold = cfg.get(key, 0.5)

    if change_pct < threshold:
        return False, f"CHANGE_PCT_BELOW_THRESHOLD:{change_pct:.2f}%<{threshold:.2f}%"
    return True, ""


def _get_premarket_threshold(state: dict, category: str) -> float:
    # Reads the pre-market settlement leaderboard for the #1 threshold.
    with state["locks"]["market_data"]:
        lb = state["market_data"].get("pre_settlement_leaderboard", {})

    if not lb:
        return 0.5  # safe fallback if snapshot not yet taken

    if category == "GAINER":
        return abs(lb.get("top_gainer_pct", 0.5))
    else:
        return abs(lb.get("top_loser_pct", 0.5))


# ---------------------------------------------------------------------------
# Step 5 — Direction conflict check
# ---------------------------------------------------------------------------

def check_direction_conflict(direction: str, category: str, dir_cfg: dict) -> tuple:
    # Rejects if direction contradicts the overtake category (when reject_on_conflict=true).
    if not dir_cfg.get("reject_on_conflict", True):
        return True, ""

    if category == "GAINER" and direction == "BEARISH":
        return False, "DIRECTION_CONFLICT_GAINER_BEARISH"
    if category == "LOSER" and direction == "BULLISH":
        return False, "DIRECTION_CONFLICT_LOSER_BULLISH"
    return True, ""


# ---------------------------------------------------------------------------
# Step 7 — Option-level filters
# ---------------------------------------------------------------------------

def check_option_filters(option: dict, filters_cfg: dict) -> tuple:
    # Runs all option-level filters. Returns (passed, reject_reason).
    passed, reason = _filter_spread(option, filters_cfg.get("spread", {}))
    if not passed:
        return False, reason

    passed, reason = _filter_premium_range(option, filters_cfg.get("premium", {}))
    if not passed:
        return False, reason

    passed, reason = _filter_option_volume(option, filters_cfg.get("volume", {}))
    if not passed:
        return False, reason

    return True, ""


def _filter_spread(option: dict, spread_cfg: dict) -> tuple:
    # Rejects options with excessive bid-ask spread (low liquidity).
    if not spread_cfg.get("enabled", True):
        return True, ""

    best_bid = option.get("best_bid", {}).get("price", 0.0)
    best_ask = option.get("best_ask", {}).get("price", 0.0)

    if spread_cfg.get("reject_zero_bid", True) and best_bid <= 0:
        return False, "ZERO_BID"
    if spread_cfg.get("reject_zero_ask", True) and best_ask <= 0:
        return False, "ZERO_ASK"

    if best_ask > 0:
        spread_pct = (best_ask - best_bid) / best_ask * 100
        max_spread = spread_cfg.get("max_spread_pct", 3.0)
        if spread_pct > max_spread:
            return False, f"SPREAD_TOO_WIDE:{spread_pct:.2f}%"

    return True, ""


def _filter_premium_range(option: dict, premium_cfg: dict) -> tuple:
    # Rejects options outside the configured LTP range.
    if not premium_cfg.get("enabled", True):
        return True, ""

    ltp     = option.get("ltpc", {}).get("ltp", 0.0)
    min_ltp = premium_cfg.get("min_ltp", 0.0)
    max_ltp = premium_cfg.get("max_ltp", float("inf"))

    if ltp < min_ltp:
        return False, f"PREMIUM_TOO_LOW:{ltp:.2f}<{min_ltp}"
    if ltp > max_ltp:
        return False, f"PREMIUM_TOO_HIGH:{ltp:.2f}>{max_ltp}"
    return True, ""


def _filter_option_volume(option: dict, vol_cfg: dict) -> tuple:
    if not vol_cfg.get("enabled", False):
        return True, ""

    volume  = option.get("volume", 0)
    min_vol = vol_cfg.get("min_option_volume", 100)
    if volume < min_vol:
        return False, f"LOW_OPTION_VOLUME:{volume}"
    return True, ""
