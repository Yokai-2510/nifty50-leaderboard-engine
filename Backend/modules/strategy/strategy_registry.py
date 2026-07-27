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
        "name":        "TRIAD Flow-Structure",
        "description": "Price decides direction, flow confirms, structure vetoes. "
                       "Six sign-based signals (VWAP side, rank velocity, DV, DA, "
                       "put-write floor, no call-write ceiling) — enters on CONFIRM "
                       "unanimity or a TRAP capitulation; exits when the alignment "
                       "breaks. No tunable signal constants.",
    },
    "odc": {
        "name":        "Opening Drive Capture",
        "description": "The new bootstrap: observes all 50 stocks live in the "
                       "first minute, enters only names that lock BOTH "
                       "cross-sectional momentum quality (efficiency, "
                       "displacement, flow intensity all above the field) AND "
                       "three-vote direction unanimity (spot drive, CE/PE "
                       "premium divergence, aggressor flow) with an "
                       "uncertainty veto. Event-driven: strong opens confirm "
                       "in seconds; if nothing qualifies, nothing trades.",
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
        # TRIAD has no tunable signal constants — signals are signs and
        # cross-sectional ranks. What lives here: regime toggles, capacity,
        # and MEASUREMENT/RISK scales (persistence window, maturation, caps).
        block["entry"] = {
            # Trade full core agreement + continuation qualifiers (fires only
            # when the qualified regime FORMS).
            "confirm_enabled":     True,
            # Trade trapped-crowd capitulations (one fire per episode).
            "trap_enabled":        True,
            # Concurrent capacity per side; also the cross-sectional selection
            # size when more stocks qualify than slots remain.
            "max_bullish_stocks":  2,
            "max_bearish_stocks":  2,
            # Re-enter a stock after its position closed (fresh alignment only).
            "allow_reentry":       True,
            # Daily entry budget per symbol — a round trip has a fixed real
            # cost, so trade count itself must be bounded.
            "max_entries_per_symbol":   2,
        }
        block["exit"] = {
            # v4: exactly TWO signal exits, both keyed to levels/structure
            # (the v3 dv-flip exit keyed on a per-tick derivative that flips
            # sign nearly every scan — it cut a +56% MFE trade at +4%).
            # SL / trailing / EOD run in the position monitor from second
            # zero and are configured in exit_conditions.
            # thesis break — spot back through the ignition level (breached
            # wall strike, or the frontier price that fired the entry).
            "exit_on_thesis_break":  True,
            # premium divergence — spot makes new favorable extremes while
            # the option's premium fails to follow (2 consecutive scans):
            # the options market is fading the move; exit into strength.
            "exit_on_premium_divergence": True,
            # Noise buffers so a signal exit needs a REAL break, not a single
            # tick of spread/quote bounce (2026-07-24 fired at 0.07% below
            # entry / 0.13% off high). Both %; tune per volatility regime.
            # Rapid-momentum assurance: a real ignition shows progress FAST.
            # No MFE >= momentum_min_mfe_pct within momentum_grace_scans
            # scans => the ignition failed, leave immediately.
            "momentum_grace_scans":      45,
            "momentum_min_mfe_pct":      2.0,
            "thesis_break_buffer_pct":   0.25,  # spot must break ignition by this
            "premium_div_drawdown_pct":  3.0,   # option must be this far below its high
            "premium_div_min_scans":     3,     # for this many consecutive scans
            # Grace period for SIGNAL exits only (hard SL is never delayed).
            # A v2-era key the v3 stamper silently ignored — now honored.
            "min_hold_seconds": 120,
        }
        # Risk envelope validated on this platform's ND trades (92 trades,
        # 4 sessions): winners trough ~-2% then run ~+17%, so the stop must
        # be loose and the trail tight. -12%/no-trail lost; -22% SL with
        # +8%/4% trail netted +36k on the same entries.
        ec = block.get("exit_conditions")
        if isinstance(ec, dict):
            ec["stop_loss"]     = {"enabled": True, "percentage": -22}
            ec["target"]        = {"enabled": False, "percentage": 100}
            ec["trailing_stop"] = {"enabled": True, "activation_pct": 8,
                                   "trail_distance_pct": 4}
    elif sid == "odc":  # the new bootstrap; ships disabled, enable to run
        block["enabled"] = False
        block["entry"] = {
            # Observation + entry window, seconds after the configured market
            # open. Entries are event-driven inside it — a strong-conviction
            # lock at +0:07 or +2:17 fires immediately; the window is only
            # the MAX deadline (300s = 09:20). Long enough to catch
            # dip-then-rip openings, where the real drive starts a minute or
            # two in, against the initial move.
            "entry_window_seconds":  300,
            # Consecutive qualified scans required before a lock (tick-count
            # persistence — guards one-tick flickers, not a clock).
            "min_confirm_scans":     3,
            # Unidirectionality floor: |net move| / path travelled. 1.0 = every
            # tick went the same way (no pullback => no seller supplying the
            # move => thin opposition ahead). Below this the drive is a
            # scribble, not a rapid one-way rise. 0 disables.
            "min_efficiency":        0.65,
            # Stall gate: the drive must still be ADVANCING over the last N
            # scans. Path efficiency does not decay when a move simply stops,
            # so a ripped-then-flat stock would otherwise lock as if live.
            "progress_scans":        3,
            # Max ODC positions taken inside the window; when more lock than
            # slots remain, highest q_score (eff+ret+flow z) wins.
            "max_stocks":            2,
        }
        block["exit"] = {
            # v2: exactly TWO signal exits, both keyed to levels/structure
            # (the old dv-flip exit cut a +12% MFE trade to flat within
            # seconds on 2026-07-20).
            # drive break — spot back through its session OPEN: the opening
            # drive the trade was riding has fully retraced.
            "exit_on_drive_break":   True,
            # premium divergence — spot makes new favorable extremes while
            # the option's premium gives back a meaningful amount, held for
            # several scans. Exit into strength.
            "exit_on_premium_divergence": True,
            # ODC exits are deliberately LOOSE — it rides violent opening
            # momentum. The drive-break buffer scales with the position's own
            # OPENING RANGE (drive_vol_mult × range), floored at drive_min, so
            # the dip-then-rip openings ODC targets are not stopped out on the
            # dip. Premium divergence needs a real give-back over several scans.
            "drive_break_buffer_pct":    0.5,   # min tolerated dip below open
            "drive_break_vol_mult":      0.5,   # × the opening range
            "premium_div_drawdown_pct":  5.0,
            "premium_div_min_scans":     4,
        }
        ec = block.get("exit_conditions")
        if isinstance(ec, dict):
            # Same validated envelope as TRIAD: loose SL, tight trail.
            ec["stop_loss"]     = {"enabled": True, "percentage": -22}
            ec["target"]        = {"enabled": False, "percentage": 100}
            ec["trailing_stop"] = {"enabled": True, "activation_pct": 8,
                                   "trail_distance_pct": 4}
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
