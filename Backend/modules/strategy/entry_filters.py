"""
entry_filters — all evaluation that happens before a signal is created.

Pipeline (in order, each step can reject and return early):
  1. check_signal_validity     — overtake new_rank must be 1.
  2. check_signal_filters      — overtake churn / pair-flip guard.
  3. check_change_pct_threshold — minimum % move from prev_close (custom or auto from 9:10 snapshot).
  4. direction_prediction      — determines CE vs PE from config mode.
  5. check_direction_conflict  — GAINER+BEARISH or LOSER+BULLISH rejects (if reject_on_conflict).
  6. instrument_selection      — picks the option strike (custom or dynamic mode).
  7. check_option_filters      — premium range check.

Functions:
  evaluate_entry              — full filter pipeline for overtake-based signals.
  evaluate_bootstrap_entry    — pipeline for market-open bootstrap (skips steps 1–3).
  check_signal_validity       — overtake new_rank must be 1.
  check_signal_filters        — overtake churn.
  check_change_pct_threshold  — min % change from prev_close; supports auto-premarket mode.
  check_direction_conflict    — rejects direction mismatch with category.
  check_option_filters        — premium range.
  _filter_overtake_churn      — pair-flip and same-symbol cooldown sub-filter.
  _build_pair_key             — canonical sorted pair key for churn tracking.
  _filter_premium_range       — option LTP min/max sub-filter.

Notes:
  - Direction logic lives in strategy.direction_prediction (3 modes).
  - Instrument selection lives in strategy.instrument_selection (custom / dynamic).
  - To add a filter: write one function, wire it into the relevant pipeline step.
"""

import time
from datetime import datetime
from typing import Optional
from zoneinfo import ZoneInfo

_IST = ZoneInfo("Asia/Kolkata")


# ---------------------------------------------------------------------------
# EntryDecision — result returned by evaluate_entry
# ---------------------------------------------------------------------------

class EntryDecision:
    def __init__(self, passed: bool, option_type: str, strike: int,
                 option: dict, reject_reason: str, direction: str = "",
                 bias_details: dict = None):
        self.passed        = passed
        self.option_type   = option_type   # "CE" or "PE"
        self.strike        = strike
        self.option        = option
        self.reject_reason = reject_reason
        self.direction     = direction     # "BULLISH" / "BEARISH" / "NEUTRAL"
        self.bias_details  = bias_details or {}  # Full bias calculation audit trail


# ---------------------------------------------------------------------------
# Orchestrators
# ---------------------------------------------------------------------------

def _has_eod_runway(state: dict, strategy_id: Optional[str]) -> tuple:
    # An entry with no runway before the EOD force-close pays the round-trip
    # cost (spread + slippage + charges) with zero chance to move before the
    # position monitor closes it again. Measured 2026-07-31: 9 positions
    # entered in the last ~150ms before 15:28:00 were force-closed within
    # 0.07-0.18s of fill, every one a loss.
    #
    # The buffer lives on the strategy's own eod_exit block
    # (entry_cutoff_seconds) so it inherits the global default unless a
    # strategy states its own, the same pattern square_off_time itself uses.
    from strategy.strategy_registry import exit_conditions_for
    if strategy_id:
        ec = exit_conditions_for(state, strategy_id)
    else:
        ec = state["config"]["strategy"].get("exit_conditions", {})
    eod = (ec or {}).get("eod_exit", {})
    if not eod.get("enabled", True):
        return True, ""
    try:
        h, m, s = (int(x) for x in str(eod["square_off_time"]).split(":"))
    except (KeyError, ValueError, TypeError):
        return True, ""
    buffer_s = float(eod.get("entry_cutoff_seconds", 120) or 0)
    if buffer_s <= 0:
        return True, ""
    now = datetime.now(_IST)
    cutoff = now.replace(hour=h, minute=m, second=s, microsecond=0)
    remaining = (cutoff - now).total_seconds()
    if remaining <= buffer_s:
        return False, "TOO_CLOSE_TO_EOD:%.0fs_left" % max(remaining, 0)
    return True, ""

def _resolve_direction_for(state: dict, symbol: str, category: str,
                           strategy_id: Optional[str]) -> tuple:
    # Per-strategy direction when a strategy_id is given; legacy global path
    # otherwise (identical math either way when blocks mirror the globals).
    if strategy_id:
        from strategy.direction_logic import resolve_direction
        from strategy.strategy_registry import direction_cfg_for
        dir_cfg = direction_cfg_for(state, strategy_id)
        option_type, direction, details = resolve_direction(state, symbol, category, dir_cfg)
        return option_type, direction, details, dir_cfg
    from strategy.direction_prediction import predict_direction
    dir_cfg = state["config"]["strategy"]["direction_prediction"]
    option_type, direction, details = predict_direction(state, symbol, category)
    return option_type, direction, details, dir_cfg


def _instrument_cfg_for(state: dict, strategy_id: Optional[str]) -> Optional[dict]:
    if strategy_id:
        from strategy.strategy_registry import instrument_selection_for
        return instrument_selection_for(state, strategy_id)
    return None  # select_instrument falls back to the global section


def evaluate_entry(state: dict, symbol: str, category: str, overtake: dict,
                   strategy_id: Optional[str] = None) -> EntryDecision:
    # Full filter pipeline for overtake-based signals. Returns on first failure.
    from strategy.instrument_selection  import select_instrument

    filters_cfg = state["config"]["strategy"]["entry_filters"]

    ok, reason = _has_eod_runway(state, strategy_id)
    if not ok:
        return EntryDecision(False, "", 0, {}, reason)

    with state["locks"]["market_data"]:
        stock = state["market_data"]["stocks"].get(symbol, {})
        ltp   = stock.get("ltp", 0.0)

    if ltp <= 0:
        return EntryDecision(False, "", 0, {}, "NO_LTP")

    # 1. Signal validity
    valid, reason = check_signal_validity(overtake, state["config"]["strategy"])
    if not valid:
        return EntryDecision(False, "", 0, {}, reason)

    # 2. Signal filters (overtake churn / pair-flip)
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

    # 4. Direction -> CE or PE. Direction NEVER discards; it always resolves to
    #    a side (NEUTRAL falls back to the category default inside resolve).
    option_type, direction, bias_details, dir_cfg = _resolve_direction_for(
        state, symbol, category, strategy_id)

    # 5. Per-strategy Entry Filters (these — not direction — decide whether to
    #    actually enter: flow-agreement, velocity-agreement, etc.).
    passed, reason = check_strategy_entry_filters(state, symbol, option_type, strategy_id)
    if not passed:
        return EntryDecision(False, option_type, 0, {}, reason, direction, bias_details)

    # 6. Instrument selection (picks the strike)
    option, strike, reason = select_instrument(state, symbol, option_type, ltp,
                                               cfg=_instrument_cfg_for(state, strategy_id))
    if option is None:
        return EntryDecision(False, option_type, 0, {}, reason, direction, bias_details)

    # 7. Option-level filters
    passed, reason = check_option_filters(option, filters_cfg)
    if not passed:
        return EntryDecision(False, option_type, strike, {}, reason, direction, bias_details)

    return EntryDecision(True, option_type, strike, option, "", direction, bias_details)


def evaluate_bootstrap_entry(state: dict, symbol: str, category: str,
                             strategy_id: Optional[str] = "bootstrap",
                             forced_side: Optional[str] = None,
                             forced_strike=None) -> EntryDecision:
    # Bootstrap pipeline: skips signal validity and signal filters (no overtake event).
    # forced_side ("CE"/"PE") bypasses the direction method entirely — used by the
    # ND-threshold strategy, where the crossed threshold IS the direction.
    from strategy.instrument_selection  import select_instrument

    filters_cfg = state["config"]["strategy"]["entry_filters"]

    ok, reason = _has_eod_runway(state, strategy_id)
    if not ok:
        return EntryDecision(False, "", 0, {}, reason)

    with state["locks"]["market_data"]:
        stock = state["market_data"]["stocks"].get(symbol, {})
        ltp   = stock.get("ltp", 0.0)

    if ltp <= 0:
        return EntryDecision(False, "", 0, {}, "NO_LTP")

    if forced_side in ("CE", "PE"):
        option_type = forced_side
        direction   = "BULLISH" if forced_side == "CE" else "BEARISH"
        bias_details = {"mode": "nd_threshold_cross", "forced_side": forced_side}
    else:
        option_type, direction, bias_details, dir_cfg = _resolve_direction_for(
            state, symbol, category, strategy_id)

    # Per-strategy Entry Filters decide whether to enter (direction never discards).
    passed, reason = check_strategy_entry_filters(state, symbol, option_type, strategy_id)
    if not passed:
        return EntryDecision(False, option_type, 0, {}, reason, direction, bias_details)

    # forced_strike pins the exact strike the caller already priced. The ranked
    # strategies gate a trade on the expected return of a SPECIFIC strike, so
    # re-deriving one here from strike_reference/strike_offset would mean the
    # gate approves one contract and the platform buys another - and the
    # expected return the trade was justified by would not be the trade's.
    if forced_strike is not None:
        option, strike, reason = _resolve_forced_strike(state, symbol,
                                                        option_type, forced_strike)
    else:
        option, strike, reason = select_instrument(state, symbol, option_type, ltp,
                                                   cfg=_instrument_cfg_for(state, strategy_id))
    if option is None:
        return EntryDecision(False, option_type, 0, {}, reason, direction, bias_details)

    passed, reason = check_option_filters(option, filters_cfg)
    if not passed:
        return EntryDecision(False, option_type, strike, {}, reason, direction, bias_details)

    return EntryDecision(True, option_type, strike, option, "", direction, bias_details)


def _resolve_forced_strike(state: dict, symbol: str, option_type: str,
                           wanted) -> tuple:
    # Resolves an explicitly requested strike out of the live chain.
    # Returns (option_dict, strike_key, reject_reason), matching select_instrument.
    #
    # Matched by KEY first, then by numeric value: the chain is keyed by whatever
    # type the feed produced, so a float rebuilt from a string key would miss and
    # the entry would be silently rejected as absent.
    from strategy.instrument_selection import _validate_option_data

    with state["locks"]["market_data"]:
        chain = dict(state["market_data"]["options"].get(symbol, {})
                     .get(option_type, {}) or {})
    if not chain:
        return None, 0, "NO_OPTION_CHAIN"

    key = wanted
    option = chain.get(wanted)
    if option is None:
        try:
            want_f = float(wanted)
        except (TypeError, ValueError):
            return None, 0, "FORCED_STRIKE_INVALID"
        for k in chain:
            try:
                if abs(float(k) - want_f) < 1e-6:
                    option, key = chain[k], k
                    break
            except (TypeError, ValueError):
                continue
    if option is None:
        return None, wanted, "FORCED_STRIKE_ABSENT"

    valid, reason = _validate_option_data(option)
    if not valid:
        return None, key, reason
    return option, key, ""


# ---------------------------------------------------------------------------
# Per-strategy Entry Filters — the ONLY place direction-adjacent gating lives.
# Direction decides the side; these decide whether to actually enter.
# ---------------------------------------------------------------------------

def check_strategy_entry_filters(state: dict, symbol: str, option_type: str,
                                 strategy_id: Optional[str]) -> tuple:
    # Applies the strategy's own flow-based entry filters. Each is independently
    # toggled and rejects with a reason when the flow disagrees with the side
    # that direction picked. Returns (passed, reject_reason).
    if not strategy_id:
        return True, ""
    from strategy.strategy_registry import strategy_cfg
    ef = strategy_cfg(state, strategy_id).get("entry_filters", {})
    if not ef:
        return True, ""

    with state["locks"]["market_data"]:
        row = dict(state["market_data"].get("option_flow", {}).get("rows", {}).get(symbol, {}))

    want_bull = option_type == "CE"

    fa = ef.get("flow_agreement", {})
    if fa.get("enabled", False):
        nd = float(row.get("nd", 0) or 0)
        min_abs = float(fa.get("min_abs_nd", 0) or 0)
        agrees = (nd > 0) if want_bull else (nd < 0)
        if not agrees or abs(nd) < min_abs:
            return False, f"FLOW_DISAGREES_ND:{nd:.0f}"

    va = ef.get("velocity_agreement", {})
    if va.get("enabled", False):
        dv = float(row.get("dv", 0) or 0)
        min_abs = float(va.get("min_abs_dv", 0) or 0)
        agrees = (dv > 0) if want_bull else (dv < 0)
        if not agrees or abs(dv) < min_abs:
            return False, f"VELOCITY_DISAGREES_DV:{dv:.1f}"

    aa = ef.get("acceleration_agreement", {})
    if aa.get("enabled", False):
        da = float(row.get("da", 0) or 0)
        min_abs = float(aa.get("min_abs_da", 0) or 0)
        agrees = (da > 0) if want_bull else (da < 0)
        if not agrees or abs(da) < min_abs:
            return False, f"ACCEL_DISAGREES_DA:{da:.2f}"

    return True, ""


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
    # Applies overtake-level filters.
    passed, reason = _filter_overtake_churn(
        state,
        overtake,
        filters_cfg.get("discard_overtakes", {})
    )
    if not passed:
        return False, reason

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
    # Removed from UI — defaults to disabled (always passes).
    if not dir_cfg.get("reject_on_conflict", False):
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
    passed, reason = _filter_premium_range(option, filters_cfg.get("premium", {}))
    if not passed:
        return False, reason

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
