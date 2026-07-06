"""
strategy_registry — per-strategy configuration: schema, migration, and accessors.

The platform runs three independent strategies. Each owns a FULL config block
under strategy_configs.json → "strategies" — enabled flag, direction logic,
entry gates, instrument selection, exit conditions, and position sizing are
all segregated per strategy. Nothing is shared at runtime except market data.

Strategies:
  bootstrap             — Market-open entries (09:15) on the top gainer + loser.
  leaderboard_overtake  — TG/TL price-leaderboard rank-1 overtake entries.
  volume_overtake       — Flow-Ratio (option volume) leaderboard rank-1 overtake
                          entries. NEW — ships disabled by default.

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

STRATEGY_IDS = ("bootstrap", "leaderboard_overtake", "volume_overtake")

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
    "volume_overtake": {
        "name":        "Volume Ratio Overtake",
        "description": "Enters when a new symbol takes rank 1 on the option-volume "
                       "Flow-Ratio leaderboard (aggressor-classified CE/PE flow).",
    },
}

# Direction modes selectable per strategy. Every mode is available to every
# strategy; these lists are what the UI offers as sensible choices.
DIRECTION_MODES = {
    "bootstrap": [
        "basic", "post_settlement_bias", "strike_imbalance", "opening_flow", "gap_direction",
    ],
    "leaderboard_overtake": [
        "basic", "post_settlement_bias", "flow_confirm", "nd_direction", "velocity_confirm",
    ],
    "volume_overtake": [
        "fr_side", "nd_direction", "momentum_confirmed", "composite",
    ],
}


# ---------------------------------------------------------------------------
# Seeding / migration
# ---------------------------------------------------------------------------

def _seed_direction(scfg: Dict[str, Any]) -> Dict[str, Any]:
    # Seed from the global direction_prediction section → identical behavior.
    g = scfg.get("direction_prediction", {})
    block = {
        "mode":          g.get("mode", "basic"),
        "allow_neutral": g.get("allow_neutral", False),
        "post_settlement_bias": copy.deepcopy(g.get("post_settlement_bias", {})),
        # New-mode parameters (used only when the matching mode is selected)
        "strike_imbalance": {"threshold": 0.15},
        "opening_flow":     {"min_abs_nd": 0},
        "gap_direction":    {"threshold_pct": 0.0},
        "flow_confirm":     {"min_abs_nd": 0},
        "velocity_confirm": {"min_abs_dv": 0.0},
        "fr_side":          {"min_fr_gap": 0.0},
        "momentum_confirmed": {"min_fr_gap": 0.0},
        "composite":        {"min_votes": 2},
    }
    block["post_settlement_bias"].pop("_doc", None)
    return block


def _seed_block(sid: str, scfg: Dict[str, Any]) -> Dict[str, Any]:
    entry_filters = scfg.get("entry_filters", {})
    bootstrap_g   = entry_filters.get("bootstrap_orders", {})
    positions_g   = scfg.get("positions", {})

    block: Dict[str, Any] = {
        "name":        STRATEGY_META[sid]["name"],
        "description": STRATEGY_META[sid]["description"],
        "direction":   _seed_direction(scfg),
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
            "wait_for_first_tick":  bool(bootstrap_g.get("wait_for_first_tick", True)),
            "wait_for_all_strikes": False,
            "entry_window_seconds": 60,
        }
    elif sid == "leaderboard_overtake":
        block["enabled"] = bool(scfg.get("leaderboard", {}).get("enabled", True))
        block["entry"] = {
            # Overtake churn / % threshold / premium filters remain the global
            # entry_filters pipeline — listed here for UI discoverability only.
            "uses_global_entry_filters": True,
        }
    else:  # volume_overtake — NEW strategy, ships disabled
        block["enabled"] = False
        block["direction"]["mode"] = "fr_side"
        block["entry"] = {
            "min_total_volume":        5000,
            "cooldown_seconds":        120,
            "symbol_cooldown_seconds": 300,
            "min_fr_gap":              0.0,
        }

    return block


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


def positions_cfg_for(state: Dict[str, Any], sid: str) -> Dict[str, Any]:
    # Global positions section (worker counts, timeouts, monitor cadence)
    # merged with the strategy's own sizing keys on top.
    merged = dict(state["config"].get("strategy", {}).get("positions", {}))
    block = strategy_cfg(state, sid).get("positions")
    if isinstance(block, dict):
        merged.update({k: v for k, v in block.items() if v is not None})
    return merged
