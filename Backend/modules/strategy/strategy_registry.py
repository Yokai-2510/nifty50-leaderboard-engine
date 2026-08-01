"""
strategy_registry — per-strategy configuration: schema, migration, and accessors.

The platform runs four independent strategies. Each owns a FULL config block
under strategy_configs.json → "strategies" — enabled flag, direction logic,
entry gates, instrument selection, exit conditions, and position sizing are
all segregated per strategy. Nothing is shared at runtime except market data.

Strategies:
  bootstrap             — Market-open entries (09:15) on the top gainer + loser.
  leaderboard_overtake  — TG/TL price-leaderboard rank-1 overtake entries.
  volume_overtake       — Flow-Ratio (option volume) leaderboard rank-1 overtake
                          entries. Ships disabled by default.
  nd_threshold          — Net-Delta threshold CROSSING entries (rank-independent)
                          with immediate exit when ND re-enters the band.
                          Ships disabled by default.

Migration safety (DO NOT BREAK contract):
  ensure_strategy_configs seeds every block from the pre-existing GLOBAL
  sections (entry_filters.bootstrap_orders, leaderboard.enabled,
  direction_prediction, instrument_selection, exit_conditions, positions), so
  the first boot after deploy behaves exactly like the boot before it. Legacy
  global sections stay in place and remain the fallback for any key a block
  is missing.

Functions:
  ensure_strategy_configs — build/complete cfg["strategies"]; returns True if changed.
  strategy_cfg            — the raw block for one strategy id.
  is_enabled              — per-strategy enabled flag (legacy-aware fallback).
  direction_cfg_for       — direction block {mode, params...} with global fallback.
  instrument_selection_for— instrument_selection block with global fallback.
  exit_conditions_for     — exit_conditions block with global fallback.
  positions_cfg_for       — sizing block merged over the global positions section.
"""

import copy
from typing import Any, Dict

# volume_overtake retired 2026-07-15 (superseded by TRIAD). Its code and any
# saved config block remain on disk but it is never scheduled or shown.
STRATEGY_IDS = ("bootstrap", "leaderboard_overtake", "nd_threshold", "triad", "odc")

STRATEGY_META = {
    "bootstrap": {
        "name":        "Bootstrap Orders",
        "description": "Enters the top gainer (CE) and top loser (PE) at market open, "
                       "gated on the first live post-open tick of the stock and the "
                       "selected strike (optionally every subscribed strike).",
    },
    "leaderboard_overtake": {
        "name":        "TG/TL Leaderboard Overtake",
        "description": "Enters when a new symbol takes rank 1 on the top-gainer or "
                       "top-loser price leaderboard (classic rank momentum).",
    },
    "triad": {
        "name":        "TRIAD Pullback Continuation",
        "description": "Buys an established directional leg at the moment it RESUMES "
                       "after a healthy pause. Selection is a percentile rank of a "
                       "composite over four independent families (tape structure, "
                       "participation and impact, option book intent, option "
                       "repricing) — never a chain of mandatory conditions. The entry "
                       "requires the pullback to have happened on LIGHTER volume than "
                       "the leg: a retracement on falling volume is profit-taking "
                       "into thin opposition, one on rising volume is real opposing "
                       "supply. Every trade must clear a cost gate that prices the "
                       "specific strike it would buy.",
    },
    "odc": {
        "name":        "Opening Drive Capture",
        "description": "Buys the few stocks whose opening move is a genuine, "
                       "participated, one-directional break out of the opening range. "
                       "Session VWAP, session ATR and per-stock volume baselines are "
                       "meaningless in the first minutes, so ODC substitutes "
                       "references that ARE valid at the open: the opening range for "
                       "VWAP, its width for ATR, and each stock's OWN volume rate "
                       "during that range as the participation baseline. The window is "
                       "a deadline, not a delay — a stock that qualifies at +20s is "
                       "entered at +20s.",
    },
    "nd_threshold": {
        "name":        "Net Delta Threshold",
        "description": "Crossing-based flow strategy: enters CE the moment a stock's "
                       "Net Delta crosses ABOVE +threshold, PE when it crosses BELOW "
                       "-threshold — independent of leaderboard rank — and exits the "
                       "instant Net Delta falls back inside the band.",
    },
}

# Direction modes selectable per strategy. Direction ONLY decides CE vs PE and
# NEVER discards a signal (NEUTRAL falls back to the category default). Anything
# that gates whether to enter lives in Entry Filters, not here — so the old
# "confirm"/"composite" modes are gone (their agreement checks are now filters).
DIRECTION_MODES = {
    "bootstrap": [
        "gap_direction", "post_settlement_bias", "strike_imbalance", "opening_flow",
    ],
    "leaderboard_overtake": [
        "gap_direction", "post_settlement_bias", "nd_direction",
    ],
    "nd_threshold": [
        "nd_direction", "gap_direction", "post_settlement_bias", "strike_imbalance",
    ],
    # triad: direction is decided by PRICE (VWAP side); no selectable mode.
    "triad": [],
    # odc: direction from three-vote unanimity; no selectable mode.
    "odc": [],
}

# Direction modes that were removed (were really filters or duplicates). Any
# saved config referencing one is remapped to the strategy's default so the UI
# never shows an invalid selection.
_REMOVED_MODES = {"basic", "flow_confirm", "velocity_confirm", "momentum_confirmed", "composite"}
_DEFAULT_MODE = {
    "bootstrap": "gap_direction",
    "leaderboard_overtake": "gap_direction",
    "nd_threshold": "nd_direction",
    "triad": "price",   # fixed — never user-selectable
    "odc":   "votes",   # fixed — never user-selectable
}


# ---------------------------------------------------------------------------
# Seeding / migration
# ---------------------------------------------------------------------------

def _seed_direction(sid: str, scfg: Dict[str, Any]) -> Dict[str, Any]:
    # Direction picks CE vs PE only. Default is gap_direction (a superset of the
    # old category mapping) for stock strategies, fr_side for volume.
    g = scfg.get("direction_prediction", {})
    block = {
        "mode":                 _DEFAULT_MODE.get(sid, "gap_direction"),
        "post_settlement_bias": copy.deepcopy(g.get("post_settlement_bias", {})),
        "strike_imbalance":     {"threshold": 0.15},
        "opening_flow":         {"min_abs_nd": 0},
        "gap_direction":        {"threshold_pct": 0.0},
        "nd_direction":         {"min_abs_nd": 0},
        "fr_side":              {"min_fr_gap": 0.0},
    }
    block["post_settlement_bias"].pop("_doc", None)
    return block


def _seed_entry_filters() -> Dict[str, Any]:
    # Flow-based gating that decides whether to ENTER (direction never discards).
    return {
        "flow_agreement":         {"enabled": False, "min_abs_nd": 0},
        "velocity_agreement":     {"enabled": False, "min_abs_dv": 0},
        "acceleration_agreement": {"enabled": False, "min_abs_da": 0},
    }


def _seed_block(sid: str, scfg: Dict[str, Any]) -> Dict[str, Any]:
    entry_filters = scfg.get("entry_filters", {})
    bootstrap_g   = entry_filters.get("bootstrap_orders", {})
    positions_g   = scfg.get("positions", {})

    block: Dict[str, Any] = {
        "name":        STRATEGY_META[sid]["name"],
        "description": STRATEGY_META[sid]["description"],
        "trading_mode": {"mode": scfg.get("trading_mode", {}).get("mode", "paper")},
        "direction":   _seed_direction(sid, scfg),
        "entry_filters": _seed_entry_filters(),
        "instrument_selection": copy.deepcopy(scfg.get("instrument_selection", {})),
        "exit_conditions":      copy.deepcopy(scfg.get("exit_conditions", {})),
        "positions": {
            "position_size_lots":       positions_g.get("position_size_lots", 1),
            "max_positions_per_symbol": positions_g.get("max_positions_per_symbol", 1),
        },
    }
    # Every strategy inherits both order-safety guards. A block seeded
    # before these existed would otherwise be the one strategy able to
    # price an order at a giveaway, or to open a position moments before
    # its own EOD square-off.
    op = block.get("instrument_selection", {}).get("order_placement")
    if isinstance(op, dict):
        op.setdefault("max_limit_deviation_pct", 10.0)
    eod = block.get("exit_conditions", {}).get("eod_exit")
    if isinstance(eod, dict):
        eod.setdefault("entry_cutoff_seconds", 120)

    # Strip _doc noise from deep copies (the UI renders its own hints)
    for section in ("instrument_selection", "exit_conditions"):
        if isinstance(block[section], dict):
            block[section].pop("_doc", None)
            for v in block[section].values():
                if isinstance(v, dict):
                    v.pop("_doc", None)

    if sid == "bootstrap":
        block["enabled"] = bool(bootstrap_g.get("enabled", True))
        block["entry"] = {
            "wait_for_first_tick":       bool(bootstrap_g.get("wait_for_first_tick", True)),
            "wait_for_all_stocks":       False,
            "all_stocks_timeout_seconds": 30,
            "wait_for_all_strikes":      False,
            "all_strikes_timeout_seconds": 30,
            "fire_after_seconds":        3,
            "entry_window_seconds":      180,
        }
    elif sid == "leaderboard_overtake":
        block["enabled"] = bool(scfg.get("leaderboard", {}).get("enabled", True))
        block["entry"] = {
            # Overtake churn / % threshold / premium filters remain the global
            # entry_filters pipeline — listed here for UI discoverability only.
            "uses_global_entry_filters": True,
        }
    elif sid == "triad":  # ships disabled; flip on when ready
        block["enabled"] = False
        # No tunable signal constants: signals are percentile ranks over four
        # families. What lives here is capacity, the selection thresholds, and
        # the cost gate.
        block["entry"] = {
            # ---- selection
            # Percentile of the composite score required to qualify as TRENDING,
            # and how many consecutive scans it must hold that level.
            "trend_score_pct":        0.80,
            "trend_sustain_scans":    3,
            # Absolute score-percentile floor at entry. With a full 50-name field
            # the rank cap below binds first; this is the guard for a DEGRADED
            # feed, where rank <= 3 of five symbols would wave anything through.
            "entry_score_pct":        0.75,
            # Cross-sectional rank required. Concurrent capacity per side is set
            # by max_bullish_stocks / max_bearish_stocks.
            "top_k":                  3,
            # ---- pullback geometry, as a fraction of the leg
            "retrace_min":            0.20,   # shallower is noise
            "retrace_max":            0.60,   # deeper means the leg is broken
            # THE core condition: median pullback participation must be below
            # this multiple of the median LEG participation. A retracement on
            # falling volume is profit-taking into thin opposition; one on rising
            # volume is genuine opposing supply and often marks a reversal.
            "pullback_vol_ratio":     0.80,
            # Participation must return for the resumption to count.
            "resume_part_min":        1.00,
            # A pause that never resumes is not a pause; and a leg that
            # neither extends nor retraces into the pullback band has
            # fizzled. Both bounds are GEOMETRIC. A score floor cannot do
            # this job: the score is depressed on scan one of every
            # pullback, so a floor made the PULLBACK state unreachable.
            "pullback_max_scans":     300,
            "trend_stall_scans":      180,
            # ---- episode hysteresis
            # A symbol that has traded cannot re-fire until its score has cooled
            # for this many scans. Without it a ranked system re-enters the same
            # move repeatedly and compounds one wrong read.
            "episode_release_pct":    0.50,
            "episode_release_scans":  3,
            # ---- breakout concession: a leg that keeps leading but never pulls
            # back. Looser path in, so it carries its own efficiency floor.
            "breakout_enabled":       True,
            "breakout_top_k":         2,
            "breakout_scans":         120,
            "breakout_min_eff":       0.70,
            # ---- measurement windows
            "window_scans":           60,     # rolling window for all metrics
            "book_max_spread_pct":    5.0,    # wider quotes carry no intent
            # ---- cost gate. A trade must be able to pay its own round trip.
            # target move = max(atr_multiple x ATR_leg,
            #                   leg_fraction x |current leg|, target_floor_pct)
            # Calibration matters: at one unit of 15-min ATR (~0.4%) an ATM
            # option returns ~4% against a ~7.8% requirement, so EVERY candidate
            # in the universe would be rejected and the strategy would run all
            # day without firing once. The target must be the LEG it intends to
            # capture (~1% of spot), not the noise floor.
            "cost_multiple":          3.0,
            "charges_pct":            0.40,
            "slippage_pct":           0.10,
            "atr_multiple":           2.0,
            "leg_fraction":           0.50,
            "target_floor_pct":       0.50,
            "strike_max_spread_pct":  5.0,
            # Only an ACTIVELY contradicting option reading blocks a trade;
            # absent or neutral data never does. Requiring unanimity is what made
            # roughly half the universe untradeable.
            "veto_pct":               0.10,
            # ---- capacity
            "max_bullish_stocks":     3,
            "max_bearish_stocks":     3,
            "max_entries_per_symbol": 3,
            "max_entries_per_day":    0,      # 0 = unlimited
            "allow_reentry":          True,
            # Sizes the confidence multiplier recorded on each signal; |ND| at or
            # above this counts as a strong flow reading. 0 disables.
            "nd_confidence_floor":    0,
        }
        block["exit"] = {
            # Exactly TWO signal exits, both keyed to STRUCTURE. Thin option flow
            # flips dv's sign on nearly every scan, and keying an exit to it
            # produced 2-6s holds that cut a +56% MFE trade at +4%.
            # 1. spot back through the level the entry was built on: the pullback
            #    extreme for a resumption, the leg origin for a breakout.
            "exit_on_structure_break":    True,
            "structure_break_buffer_pct": 0.25,
            # 2. score AND participation both fall away for this many consecutive
            #    scans, counted only AFTER min_hold. Requires BOTH, so one quiet
            #    tick cannot trigger it, and ~90 scans so a brief lull cannot
            #    either. At 5 this exit closed 3 of 5 trades at exactly 61s with
            #    MFE 0.00% — five seconds of "fade" is noise, not a verdict.
            "exit_on_momentum_collapse":  True,
            "collapse_score_pct":         0.40,
            "collapse_participation":     0.80,
            "collapse_min_scans":         90,
            # Grace period for SIGNAL exits only; hard SL is never delayed.
            "min_hold_seconds":           60,
        }
        ec = block.get("exit_conditions")
        if isinstance(ec, dict):
            ec["stop_loss"]     = {"enabled": True, "percentage": -22}
            ec["target"]        = {"enabled": False, "percentage": 100}
            ec["trailing_stop"] = {"enabled": True, "activation_pct": 8,
                                   "trail_distance_pct": 4}
            # ONE peak-trail only. trailing_target is independent of
            # target.enabled and is checked BEFORE trailing_stop, so leaving it
            # on gives the position two trails and the nearer level governs.
            ec["trailing_target"] = {"enabled": False, "activation_pct": 40,
                                     "extend_distance_pct": 5,
                                     "max_extension_pct": 80}
            # Backstop only — hold time is emergent. TRIAD rides a leg for
            # minutes to hours, so its backstop is much longer than ODC's.
            ec["time_exit"] = {"enabled": True, "holding_seconds": 9200}
    elif sid == "odc":  # the new bootstrap; ships disabled, enable to run
        block["enabled"] = False
        block["entry"] = {
            # ---- window structure, seconds after the configured market open.
            # The opening range forms over or_seconds; entries are allowed until
            # entry_window_seconds. The window is a DEADLINE, not a delay - a
            # stock that qualifies at +20s is entered at +20s.
            "or_seconds":             75.0,
            "entry_window_seconds":   900.0,   # 09:15 -> 09:30
            "window_scans":           20,      # the open moves fast
            # ---- selection. The open is noisy, so demand a clear leader.
            "top_k":                  2,
            "entry_score_pct":        0.90,
            # Participation against the stock's OWN volume rate during the
            # opening range. A cross-sectional median would be structurally
            # biased: a habitually heavy name sits above the field median every
            # day regardless of whether anything is happening in it.
            "min_participation":      1.20,
            # Efficiency percentile of the field: the break must be clean.
            "min_eff_pct":            0.65,
            # Spot must clear the range edge by this much to count as a break.
            "break_buffer_pct":       0.05,
            "veto_pct":               0.10,
            # Opening books are legitimately wider than mid-session ones.
            "book_max_spread_pct":    8.0,
            # ---- capacity
            "max_entries":            6,
            "max_concurrent":         3,
            "max_per_direction":      2,
            "nd_confidence_floor":    0,
            # ---- cost gate. The opening range's own width replaces the ATR that
            # does not exist yet. This is what makes the very wide opening books
            # (80%+ spreads occur) unselectable regardless of signal quality.
            "cost_multiple":          3.0,
            "charges_pct":            0.40,
            "slippage_pct":           0.10,
            "or_width_multiple":      1.50,
            "escape_fraction":        0.50,
            "target_floor_pct":       0.50,
            "strike_max_spread_pct":  8.0,
        }
        block["exit"] = {
            # Deliberately LOOSER than TRIAD's: ODC rides violent opening
            # momentum and a tight exit clips exactly the burst it exists for.
            # 1. spot returns through the FAR side of the opening range. This
            #    tolerates a dip back INTO the range on purpose - ODC's best
            #    entries frequently dip before they run (dip-then-rip), and a
            #    bare "back through the break level" rule stops those out at the
            #    worst possible moment.
            "exit_on_structure_break":       True,
            "structure_break_buffer_pct":    0.25,
            # 2. participation below its opening baseline AND score below the
            #    field median, for this many consecutive scans.
            # Counted only AFTER min_hold — see the note on TRIAD's.
            "exit_on_participation_collapse": True,
            "collapse_score_pct":            0.50,
            "collapse_participation":        1.00,
            "collapse_min_scans":            90,
            "min_hold_seconds":              30,
        }
        ec = block.get("exit_conditions")
        if isinstance(ec, dict):
            # Same validated envelope as TRIAD: loose SL, tight trail.
            ec["stop_loss"]     = {"enabled": True, "percentage": -22}
            ec["target"]        = {"enabled": False, "percentage": 100}
            # Deliberately looser than TRIAD's: ODC rides violent opening
            # momentum and a tight trail clips exactly the burst it exists for.
            ec["trailing_stop"] = {"enabled": True, "activation_pct": 8,
                                   "trail_distance_pct": 5}
            # ONE peak-trail only. trailing_target is independent of
            # target.enabled and is checked before trailing_stop, so leaving it
            # on gives the position two trails and the nearer level wins.
            ec["trailing_target"] = {"enabled": False, "activation_pct": 10,
                                     "extend_distance_pct": 5,
                                     "max_extension_pct": 30}
            # ODC rides the opening burst; if it has not resolved in ~80
            # minutes the premise is stale.
            ec["time_exit"] = {"enabled": True, "holding_seconds": 4800}
    else:  # nd_threshold — crossing strategy, ships disabled
        block["enabled"] = False
        # The side is decided purely by which threshold was crossed, so this
        # strategy has NO direction method (the UI hides its Direction tab).
        block["entry"] = {
            # Bullish CE fires when ND crosses ABOVE this (contracts; +20 lakh).
            "bullish_nd_threshold":  2000000,
            # Bearish PE fires when ND crosses BELOW this (contracts; −20 lakh).
            "bearish_nd_threshold": -2000000,
            # When many stocks cross at once, rank by ND strength and take only
            # the strongest this many (concurrent cap per side).
            "max_bullish_stocks":    2,
            "max_bearish_stocks":    2,
            # Allow a stock to be traded again (on a FRESH crossover) after its
            # previous position closed. Off = one trade per stock per session.
            "allow_reentry":         True,
            # Exit the instant ND falls back past the entry threshold (CE: ND <
            # bullish; PE: ND > bearish). Standard exit_conditions apply on top.
            "exit_on_threshold":     True,
        }

    return block


def _normalize_modes(state: Dict[str, Any]) -> bool:
    # (a) Remap any saved direction.mode that references a removed mode to the
    #     strategy default, so the UI never shows an invalid selection.
    # (b) Repair an incoherent bootstrap fire window: a window shorter than the
    #     all-strikes wait (or the AMO latency floor) can never fire — this is
    #     the footgun that killed bootstrap on 2026-07-07 (window was 1s). Bump
    #     it to a sane value instead of silently never firing.
    changed = False
    strategies = state["config"].get("strategy", {}).get("strategies", {})
    for sid, block in strategies.items():
        if not isinstance(block, dict):
            continue
        d = block.get("direction")
        if isinstance(d, dict) and d.get("mode") in _REMOVED_MODES:
            d["mode"] = _DEFAULT_MODE.get(sid, "gap_direction")
            changed = True

    boot = strategies.get("bootstrap", {})
    entry = boot.get("entry") if isinstance(boot, dict) else None
    if isinstance(entry, dict):
        fire_after = float(entry.get("fire_after_seconds", 3) or 0)
        all_wait   = float(entry.get("all_strikes_timeout_seconds", 30) or 0)
        window     = float(entry.get("entry_window_seconds", 180) or 0)
        floor = max(fire_after + all_wait + 30.0, 60.0)
        if window < floor:
            entry["entry_window_seconds"] = 180
            changed = True
    return changed


def ensure_strategy_configs(state: Dict[str, Any]) -> bool:
    # Builds or completes cfg["strategies"]. Never overwrites existing values —
    # only fills missing keys — so user edits survive restarts and upgrades.
    scfg = state["config"].setdefault("strategy", {})
    strategies = scfg.get("strategies")
    changed = False

    if not isinstance(strategies, dict):
        strategies = {}
        changed = True

    for sid in STRATEGY_IDS:
        seed = _seed_block(sid, scfg)
        if sid not in strategies or not isinstance(strategies.get(sid), dict):
            strategies[sid] = seed
            changed = True
        else:
            if _fill_missing(strategies[sid], seed):
                changed = True

    scfg["strategies"] = strategies
    # Remap any removed direction modes to the current defaults.
    if _normalize_modes(state):
        changed = True
    return changed


def _fill_missing(dst: Dict[str, Any], seed: Dict[str, Any]) -> bool:
    # Recursively add keys present in seed but absent in dst. Existing values win.
    changed = False
    for key, seed_val in seed.items():
        if key not in dst:
            dst[key] = copy.deepcopy(seed_val)
            changed = True
        elif isinstance(seed_val, dict) and isinstance(dst.get(key), dict):
            if _fill_missing(dst[key], seed_val):
                changed = True
    return changed


# ---------------------------------------------------------------------------
# Accessors — every getter falls back to the legacy global section, so the
# system keeps working even if a block is deleted from the config file.
# ---------------------------------------------------------------------------

def strategy_cfg(state: Dict[str, Any], sid: str) -> Dict[str, Any]:
    return state["config"].get("strategy", {}).get("strategies", {}).get(sid, {})


def is_enabled(state: Dict[str, Any], sid: str) -> bool:
    block = strategy_cfg(state, sid)
    if "enabled" in block:
        return bool(block["enabled"])
    # Legacy fallbacks (pre-migration config files)
    scfg = state["config"].get("strategy", {})
    if sid == "bootstrap":
        return bool(scfg.get("entry_filters", {}).get("bootstrap_orders", {}).get("enabled", False))
    if sid == "leaderboard_overtake":
        return bool(scfg.get("leaderboard", {}).get("enabled", True))
    return False  # volume_overtake: never on unless explicitly enabled


def direction_cfg_for(state: Dict[str, Any], sid: str) -> Dict[str, Any]:
    block = strategy_cfg(state, sid).get("direction")
    if isinstance(block, dict) and block.get("mode"):
        return block
    return state["config"].get("strategy", {}).get("direction_prediction", {})


def instrument_selection_for(state: Dict[str, Any], sid: str) -> Dict[str, Any]:
    block = strategy_cfg(state, sid).get("instrument_selection")
    if isinstance(block, dict) and block:
        return block
    return state["config"].get("strategy", {}).get("instrument_selection", {})


def exit_conditions_for(state: Dict[str, Any], sid: str) -> Dict[str, Any]:
    block = strategy_cfg(state, sid).get("exit_conditions")
    if isinstance(block, dict) and block:
        return block
    return state["config"].get("strategy", {}).get("exit_conditions", {})


def trading_mode_for(state: Dict[str, Any], sid: str) -> Dict[str, Any]:
    # Per-strategy paper/live mode. The mode comes from the strategy block (or
    # the global section as fallback); the derived booleans follow from it, with
    # require_broker_confirmation inherited from the global section for live.
    g = state["config"].get("strategy", {}).get("trading_mode", {})
    block = strategy_cfg(state, sid).get("trading_mode") or {}
    mode = str(block.get("mode") or g.get("mode", "paper")).lower()
    live = mode == "live"
    return {
        "mode": mode,
        "place_actual_orders": live,
        "require_broker_confirmation": bool(g.get("require_broker_confirmation", True)) if live else False,
    }


def positions_cfg_for(state: Dict[str, Any], sid: str) -> Dict[str, Any]:
    # Global positions section (worker counts, timeouts, monitor cadence)
    # merged with the strategy's own sizing keys on top.
    merged = dict(state["config"].get("strategy", {}).get("positions", {}))
    block = strategy_cfg(state, sid).get("positions")
    if isinstance(block, dict):
        merged.update({k: v for k, v in block.items() if v is not None})
    return merged
