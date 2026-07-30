"""
exit_condition — exit condition evaluation and trailing SL/target state management.

Flow:
  1. evaluate_exit_criteria runs all exit checks in priority order on each monitor tick.
  2. First triggered condition wins and returns (True, trigger_name).
  3. update_trailing_sl and update_trailing_target are called separately each tick
     to arm/advance their respective levels.

Exit conditions (in priority order):
  STOP_LOSS       — hard floor; exit immediately if pnl_pct <= stop_loss.percentage.
  TARGET          — lock in profit when pnl_pct >= target.percentage (or max_extension_pct
                    ceiling when trailing_target is enabled).
  TRAILING_TARGET — pullback exit once trailing target is armed (activation_pct reached).
  TRAILING_SL     — current_ltp <= trailing_sl_level (only once armed at activation_pct).
  TIME_EXIT       — holding_time_seconds > time_exit.holding_seconds.
  EOD_SQUAREOFF   — current time >= eod_exit.square_off_time.
  DYNAMIC_EXIT    — reserved for future dynamic exit logic (currently a no-op stub).

Functions:
  evaluate_exit_criteria  — runs all checks; returns (triggered, trigger_name | None).
  update_trailing_sl      — arms TSL at activation_pct; advances peak; sets trail level.
  update_trailing_target  — arms trailing target at activation_pct; extends level upward.

Position key paths (new categorical schema):
  pnl_pct                   → position["position_stats"]["pnl_pct"]
  current_ltp               → position["position_stats"]["current_ltp"]
  trailing_sl_active        → position["position_stats"]["trailing_sl_active"]
  trailing_sl_level         → position["position_stats"]["trailing_sl_level"]
  trailing_sl_peak          → position["position_stats"]["trailing_sl_peak"]
  trailing_target_active    → position["position_stats"]["trailing_target_active"]
  trailing_target_level     → position["position_stats"]["trailing_target_level"]
  trailing_target_peak      → position["position_stats"]["trailing_target_peak"]
  holding_time_seconds      → position["position_stats"]["holding_time_seconds"]

Notes:
  - Config path: state["config"]["strategy"]["exit_conditions"].
  - trailing_sl_level only moves up — once armed it never resets down.
  - trailing_target_level only moves up — once armed it never resets down.
  - trailing_target is INDEPENDENT of target.enabled: _check_trailing_target only
    tests trailing_target.enabled and whether it has armed. Enabling both it and
    trailing_stop gives a position two peak-trails, and whichever has the nearer
    level ends the trade — trailing_target is checked first, so it wins ties.
    Enable one of them, not both.
  - To add a new condition: write the function, append to checks list in evaluate_exit_criteria.
"""

from datetime import datetime, time as dt_time
from zoneinfo import ZoneInfo

_IST = ZoneInfo("Asia/Kolkata")


def evaluate_exit_criteria(position: dict, exits_cfg: dict) -> tuple:
    # Runs all exit checks in priority order. Returns on the first trigger.
    checks = [
        _check_stop_loss,
        _check_profit_target,
        _check_trailing_target,
        _check_trailing_sl,
        _check_time_exit,
        _check_eod_squareoff,
        _check_dynamic_exit,
    ]

    for check in checks:
        triggered, trigger_name = check(position, exits_cfg)
        if triggered:
            return True, trigger_name

    return False, None


# ---------------------------------------------------------------------------
# Individual exit condition functions
# Each returns (triggered: bool, trigger_name: str | None)
# ---------------------------------------------------------------------------

def _check_stop_loss(position: dict, cfg: dict) -> tuple:
    # Hard floor — exit immediately if loss exceeds threshold.
    sl_cfg = cfg.get("stop_loss", {})
    if not sl_cfg.get("enabled", True):
        return False, None
    if position["position_stats"]["pnl_pct"] <= sl_cfg["percentage"]:
        return True, "STOP_LOSS"
    return False, None


def _check_profit_target(position: dict, cfg: dict) -> tuple:
    # Lock in profit when target percentage is reached.
    # When trailing_target is enabled: skip normal exit; only trigger at max_extension ceiling.
    tgt_cfg = cfg.get("target", {})
    trl_cfg = cfg.get("trailing_target", {})
    if not tgt_cfg.get("enabled", True):
        return False, None

    pnl_pct = position["position_stats"]["pnl_pct"]

    if trl_cfg.get("enabled", False):
        # Trailing target mode — exit only at the ceiling, not at normal target.
        if pnl_pct >= trl_cfg.get("max_extension_pct", 50.0):
            return True, "TARGET"
        return False, None

    # Normal mode
    if pnl_pct >= tgt_cfg["percentage"]:
        return True, "TARGET"
    return False, None


def _check_trailing_target(position: dict, cfg: dict) -> tuple:
    # Only active once trailing target has been armed (activation_pct reached).
    trl_cfg = cfg.get("trailing_target", {})
    if not trl_cfg.get("enabled", False):
        return False, None
    stats = position["position_stats"]
    if not stats.get("trailing_target_active"):
        return False, None
    if stats["current_ltp"] <= stats["trailing_target_level"]:
        return True, "TRAILING_TARGET"
    return False, None


def _check_trailing_sl(position: dict, cfg: dict) -> tuple:
    # Only active once trailing SL has been armed (activation_pct reached).
    trail_cfg = cfg.get("trailing_stop", {})
    if not trail_cfg.get("enabled", True):
        return False, None
    stats = position["position_stats"]
    if not stats.get("trailing_sl_active"):
        return False, None
    if stats["current_ltp"] <= stats["trailing_sl_level"]:
        return True, "TRAILING_SL"
    return False, None


def _check_time_exit(position: dict, cfg: dict) -> tuple:
    # Exits when the position has been held longer than the configured limit.
    time_cfg = cfg.get("time_exit", {})
    if not time_cfg.get("enabled", True):
        return False, None
    if position["position_stats"]["holding_time_seconds"] > time_cfg["holding_seconds"]:
        return True, "TIME_EXIT"
    return False, None


def _check_eod_squareoff(position: dict, cfg: dict) -> tuple:
    # Forces close of all positions at end-of-day to prevent overnight risk.
    eod_cfg = cfg.get("eod_exit", {})
    if not eod_cfg.get("enabled", True):
        return False, None
    h, m, s = map(int, eod_cfg["square_off_time"].split(":"))
    if datetime.now(_IST).time() >= dt_time(h, m, s):
        return True, "EOD_SQUAREOFF"
    return False, None


def _check_dynamic_exit(position: dict, cfg: dict) -> tuple:
    # Reserved for future dynamic exit logic.
    # Enable via exit_conditions.dynamic_exit.enabled = true.
    dyn_cfg = cfg.get("dynamic_exit", {})
    if not dyn_cfg.get("enabled", False):
        return False, None
    # TODO: implement dynamic exit logic (e.g. momentum reversal detection)
    return False, None


# ---------------------------------------------------------------------------
# Trailing SL state update — called each monitor tick (not an exit check itself)
# ---------------------------------------------------------------------------

def update_trailing_sl(position: dict, trail_cfg: dict) -> None:
    # Arms trailing SL when activation_pct is reached.
    # Once armed, the trail level only moves up — never resets down.
    if not trail_cfg.get("enabled", True):
        return

    activation_pct = trail_cfg["activation_pct"]
    trail_pct      = trail_cfg["trail_distance_pct"]
    stats          = position["position_stats"]

    if stats["pnl_pct"] < activation_pct:
        return

    current_ltp = stats["current_ltp"]

    if not stats["trailing_sl_active"]:
        stats["trailing_sl_active"] = True
        stats["trailing_sl_peak"]   = current_ltp

    if current_ltp > stats["trailing_sl_peak"]:
        stats["trailing_sl_peak"] = current_ltp

    stats["trailing_sl_level"] = round(
        stats["trailing_sl_peak"] * (1 - trail_pct / 100), 4
    )


# ---------------------------------------------------------------------------
# Trailing Target state update — called each monitor tick (not an exit check itself)
# ---------------------------------------------------------------------------

def update_trailing_target(position: dict, trl_cfg: dict) -> None:
    # Arms trailing target when activation_pct is reached.
    # Once armed, the trail level only moves up — never resets down.
    if not trl_cfg.get("enabled", False):
        return

    activation_pct  = trl_cfg.get("activation_pct", 15.0)
    extend_distance = trl_cfg.get("extend_distance_pct", 5.0)
    stats           = position["position_stats"]

    if stats["pnl_pct"] < activation_pct:
        return

    current_ltp = stats["current_ltp"]

    if not stats["trailing_target_active"]:
        stats["trailing_target_active"] = True
        stats["trailing_target_peak"]   = current_ltp

    if current_ltp > stats["trailing_target_peak"]:
        stats["trailing_target_peak"] = current_ltp

    new_level = round(stats["trailing_target_peak"] * (1 - extend_distance / 100), 4)
    # Level only moves up — never decreases
    if new_level > stats["trailing_target_level"]:
        stats["trailing_target_level"] = new_level
