"""State must not survive midnight.

The engine runs as ONE process across days — the daily scheduler loops
IDLE -> PHASE_1 -> PHASE_2 -> reset -> IDLE (next day) — so anything left in
state["strategy"]["state"] is still there tomorrow morning. That has cost whole
sessions:

  2026-07-20..23  ODC's done-latch survived midnight. The strategy took zero
                  entries on the 22nd and 23rd and /screener/odc kept serving
                  the Jul-20 09:15:59 snapshot. Nothing errored.
  same window     TRIAD's session baselines and extremes accumulated across
                  days, decaying CONFIRM 12 -> 2 -> 0 on identical code.

There was no test for the reset at all, and the explicit pop-list it used had
already drifted (nd_threshold_tracker and volume_overtake_tracker were never
added). These tests pin the behaviour by SUFFIX so a strategy added later is
covered automatically.
"""

import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.normpath(os.path.join(_HERE, os.pardir))
for p in (os.path.join(BACKEND, "modules"), BACKEND):
    if p not in sys.path:
        sys.path.insert(0, p)

from utils.initialize_state import initialize_state          # noqa: E402
from services.daily_scheduler import _reset_for_next_day     # noqa: E402


def loaded_state():
    """A state carrying a full day's worth of accumulated strategy memory."""
    st = initialize_state()
    st["config"]["paper_trading"] = {"starting_capital": 500000.0}
    s = st["strategy"]["state"]

    s["odc_tracker"] = {
        "entered": ["INFY", "TCS"],
        "done": True,                       # the latch that froze it for days
        "path": {"INFY": 412.5},
        "prev_ltp": {"INFY": 1180.0},
        "streak": {"INFY": 7},
        "leg_base": {("INFY", "CE", 1180.0): 55.2},
    }
    s["triad_tracker"] = {
        "traded": ["RELIANCE"],
        "sess_hi": {"RELIANCE": 1499.0},    # yesterday's extreme
        "sess_lo": {"RELIANCE": 1401.0},
        "base_chain": {"RELIANCE": {"ce": 1, "pe": 2}},
        "prem_hi": {"RELIANCE": 88.0},
        "entry_counts": {"RELIANCE": 2},
        "prev_regime": {"RELIANCE": "CONFIRM_BULL"},
        "ignition": {"RELIANCE": {"side": "CE", "level": 1450.0}},
    }
    s["nd_threshold_tracker"] = {
        "prev_nd": {"SBIN": -2_400_000.0},  # yesterday's CLOSING net delta
        "traded": ["SBIN"],
        "seeded": True,                     # would skip today's baseline pass
    }
    s["volume_overtake_tracker"] = {
        "last_by_category": {"GAINER": 1.0},
        "last_symbol_ts": {"WIPRO": 1.0},
    }
    s["overtake_churn_tracker"] = {
        "last_by_category": {"GAINER": {"symbol": "WIPRO"}},
        "last_pair_ts": {"GAINER|A|B": 1.0},
        "last_symbol_ts": {"GAINER|WIPRO": 1.0},
    }
    s["market_open_bootstrap_done"] = True
    s["_bootstrap_latch_checked"] = True
    return st


class TestNoStrategyStateSurvivesMidnight(unittest.TestCase):

    def setUp(self):
        self.state = loaded_state()
        self.before = sorted(k for k in self.state["strategy"]["state"]
                             if k.endswith("_tracker"))
        _reset_for_next_day(self.state)
        self.s = self.state["strategy"]["state"]

    def test_the_fixture_actually_had_trackers(self):
        self.assertGreaterEqual(len(self.before), 5, self.before)

    def test_every_tracker_is_gone(self):
        left = [k for k in self.s if k.endswith("_tracker")]
        self.assertEqual(left, [], "survived midnight: %s" % left)

    def test_odc_done_latch_cannot_freeze_the_next_day(self):
        """The exact 2026-07-20..23 failure: done=True froze both the strategy
        and its screener, silently, for two sessions."""
        self.assertIsNone(self.s.get("odc_tracker"))

    def test_nd_threshold_baseline_does_not_cross_midnight(self):
        """prev_nd is what a crossover is measured against, and ND is
        cumulative volume that resets daily. Carrying yesterday's closing value
        into today's open invents a crossing or masks a real one — and `seeded`
        would skip the pass that establishes today's baseline."""
        self.assertIsNone(self.s.get("nd_threshold_tracker"))

    def test_triad_session_extremes_do_not_accumulate(self):
        self.assertIsNone(self.s.get("triad_tracker"))

    def test_bootstrap_latches_are_rearmed(self):
        self.assertFalse(self.s.get("market_open_bootstrap_done"))
        self.assertIsNone(self.s.get("_bootstrap_latch_checked"))

    def test_a_future_strategys_tracker_is_covered_by_construction(self):
        """The previous reset listed trackers by hand and the list drifted —
        nd_threshold and volume_overtake were never added. Matching on the
        suffix means a strategy added later cannot reintroduce this."""
        st = loaded_state()
        st["strategy"]["state"]["some_new_strategy_tracker"] = {"latched": True}
        _reset_for_next_day(st)
        self.assertIsNone(st["strategy"]["state"].get("some_new_strategy_tracker"))

    def test_reset_is_idempotent(self):
        _reset_for_next_day(self.state)
        self.assertEqual([k for k in self.state["strategy"]["state"]
                          if k.endswith("_tracker")], [])

    def test_reset_on_a_clean_state_does_not_raise(self):
        st = initialize_state()
        st["config"]["paper_trading"] = {"starting_capital": 500000.0}
        _reset_for_next_day(st)


class TestTheRestOfTheDayIsAlsoCleared(unittest.TestCase):
    """Guards either side of the tracker fix, so a future edit to this function
    cannot quietly drop them."""

    def setUp(self):
        self.state = loaded_state()
        self.state["positions"]["positions"] = [{"id": "stale"}]
        self.state["strategy"]["overtake_history"] = [{"symbol": "X"}]
        self.state["signals"]["stats"] = {"total_generated": 9, "total_rejected": 3}
        _reset_for_next_day(self.state)

    def test_positions_cleared(self):
        self.assertEqual(self.state["positions"]["positions"], [])

    def test_overtake_history_cleared(self):
        self.assertEqual(self.state["strategy"]["overtake_history"], [])

    def test_signal_stats_zeroed(self):
        self.assertEqual(self.state["signals"]["stats"]["total_generated"], 0)

    def test_paper_capital_reset_to_starting(self):
        cap = self.state["capital"]["paper"]
        self.assertEqual(cap["current_capital"], cap["starting_capital"])
        self.assertEqual(cap["trades_count"], 0)

    def test_engine_stays_reachable_for_the_gui(self):
        self.assertTrue(self.state["system"]["is_running"])
        self.assertFalse(self.state["system"]["trading_active"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
