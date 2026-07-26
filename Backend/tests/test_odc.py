"""Unit tests for odc.compute_scan — the ODC (S6) lock logic.

ODC fires inside the first seconds after 09:15 and gets exactly one chance
per day, so its gate logic cannot be debugged live: a misfire costs the whole
window until tomorrow. These tests pin the behaviour that live observation
cannot practically check, including three defects found during development:

  * efficiency exceeding 1.0 when the path skipped the open->first-tick leg
  * the early-lock deadlock (all-monotonic field => eff z collapses to 0)
  * the both-sides-rising uncertainty veto

Run:  python -m unittest discover -s Backend/tests
"""

import importlib.util
import os
import unittest

_ODC = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                    os.pardir, "modules", "strategy", "odc.py")
_spec = importlib.util.spec_from_file_location("odc", os.path.normpath(_ODC))
odc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(odc)


# ── helpers ──────────────────────────────────────────────────────────────

def field(leader_ltp=102.0, leader_dv=5000.0, leader_ce=10.0, leader_pe=-5.0,
          n_others=4):
    """A universe with one obvious leader and n_others quiet names.

    The quiet names exist to give the cross-sectional z-scores something to
    rank against — ODC has no fixed thresholds, so a leader is only a leader
    relative to a field.
    """
    stocks = {"LEAD": {"ltp": leader_ltp, "open": 100.0}}
    flow = {"LEAD": {"dv": leader_dv}}
    prem = {"LEAD": (leader_ce, leader_pe)}
    for i in range(n_others):
        s = "Q%d" % i
        stocks[s] = {"ltp": 100.1, "open": 100.0}
        flow[s] = {"dv": 100.0}
        prem[s] = (0.5, 0.2)
    return stocks, flow, prem


def scan(stocks, flow, prem, tracker=None, min_confirm=1):
    tracker = {} if tracker is None else tracker
    return odc.compute_scan(stocks, flow, prem, tracker, min_confirm), tracker


# ── efficiency ───────────────────────────────────────────────────────────

class TestEfficiency(unittest.TestCase):

    def test_efficiency_is_bounded_zero_to_one(self):
        """Regression: path seeded from the OPEN, not the first observed tick.

        Seeding from the first tick left the open->first-tick leg out of the
        denominator while it stayed in the numerator, so efficiency could
        exceed 1.0 — a nonsense ratio that also flattered the eff z-score.
        """
        stocks, flow, prem = field()
        tracker = {}
        for ltp in (101.0, 103.0, 102.0, 105.0, 104.5, 106.0):
            stocks["LEAD"]["ltp"] = ltp
            rows, tracker = scan(stocks, flow, prem, tracker)
            eff = rows["LEAD"]["eff"]
            self.assertGreaterEqual(eff, 0.0, "efficiency went negative")
            self.assertLessEqual(eff, 1.0, "efficiency exceeded 1.0 at ltp=%s" % ltp)

    def test_first_scan_has_a_path(self):
        """A straight drive from the open is perfectly efficient on scan 1.

        If the path were empty on the first scan, eff would be 0.0 and every
        lock would be delayed by a scan for no reason.
        """
        stocks, flow, prem = field(leader_ltp=102.0)
        rows, _ = scan(stocks, flow, prem)
        self.assertEqual(rows["LEAD"]["eff"], 1.0)

    def test_zigzag_is_less_efficient_than_straight_drive(self):
        """Same net displacement, more path travelled => lower efficiency."""
        straight, flow, prem = field(leader_ltp=100.0)
        t_s = {}
        for ltp in (101.0, 102.0, 103.0):          # monotonic
            straight["LEAD"]["ltp"] = ltp
            rows_s, t_s = scan(straight, flow, prem, t_s)

        zig, flow2, prem2 = field(leader_ltp=100.0)
        t_z = {}
        for ltp in (105.0, 99.0, 103.0):           # same endpoint, longer path
            zig["LEAD"]["ltp"] = ltp
            rows_z, t_z = scan(zig, flow2, prem2, t_z)

        self.assertEqual(rows_s["LEAD"]["spot"], rows_z["LEAD"]["spot"])
        self.assertGreater(rows_s["LEAD"]["eff"], rows_z["LEAD"]["eff"])


# ── the early-lock deadlock ──────────────────────────────────────────────

class TestEarlyLockDeadlock(unittest.TestCase):

    def test_uniform_efficiency_field_still_locks(self):
        """Regression: eff gate is >= 0, not > 0.

        In the first scans nearly every stock is still monotonic (too few
        ticks to zigzag), so efficiency ties near 1.0 across the field and its
        z-score collapses to exactly 0 for everyone. A strict `> 0` there read
        "carries no information yet" as "disqualified" and blocked every early
        lock — precisely the trades ODC exists to take.
        """
        stocks, flow, prem = field()
        rows, _ = scan(stocks, flow, prem, min_confirm=1)
        self.assertEqual(rows["LEAD"]["eff_z"], 0.0,
                         "test premise: the field should be tied on efficiency")
        self.assertTrue(rows["LEAD"]["locked"],
                        "a tied-efficiency field must not block the lock")

    def test_quiet_names_do_not_lock(self):
        """The gate still discriminates: only the leader qualifies."""
        stocks, flow, prem = field()
        rows, _ = scan(stocks, flow, prem, min_confirm=1)
        for sym in rows:
            if sym != "LEAD":
                self.assertFalse(rows[sym]["locked"], "%s should not lock" % sym)


# ── direction: three-vote unanimity ──────────────────────────────────────

class TestDirection(unittest.TestCase):

    def test_unanimous_bullish(self):
        rows, _ = scan(*field(leader_ltp=102.0, leader_dv=5000.0,
                              leader_ce=10.0, leader_pe=-5.0))
        r = rows["LEAD"]
        self.assertEqual(r["votes"], (1, 1, 1))
        self.assertEqual(r["direction"], 1)
        self.assertTrue(r["locked"])

    def test_unanimous_bearish(self):
        rows, _ = scan(*field(leader_ltp=98.0, leader_dv=-5000.0,
                              leader_ce=-5.0, leader_pe=10.0))
        r = rows["LEAD"]
        self.assertEqual(r["votes"], (-1, -1, -1))
        self.assertEqual(r["direction"], -1)
        self.assertTrue(r["locked"])

    def test_flow_disagreeing_blocks_direction(self):
        """Spot up + premium up but flow selling => no direction, no lock."""
        rows, _ = scan(*field(leader_ltp=102.0, leader_dv=-5000.0,
                              leader_ce=10.0, leader_pe=-5.0))
        r = rows["LEAD"]
        self.assertEqual(r["votes"], (1, 1, -1))
        self.assertEqual(r["direction"], 0)
        self.assertFalse(r["locked"])

    def test_premium_disagreeing_blocks_direction(self):
        rows, _ = scan(*field(leader_ltp=102.0, leader_dv=5000.0,
                              leader_ce=-10.0, leader_pe=5.0))
        r = rows["LEAD"]
        self.assertEqual(r["direction"], 0)
        self.assertFalse(r["locked"])

    def test_flat_spot_gives_no_direction(self):
        """A zero vote is not agreement — unanimity requires a real sign."""
        rows, _ = scan(*field(leader_ltp=100.0, leader_dv=5000.0))
        self.assertEqual(rows["LEAD"]["direction"], 0)
        self.assertFalse(rows["LEAD"]["locked"])

    def test_uncertainty_veto_blocks_lock(self):
        """CE and PE premiums BOTH rising = uncertainty repricing, not a
        directional drive, even when all three votes agree."""
        rows, _ = scan(*field(leader_ltp=102.0, leader_dv=5000.0,
                              leader_ce=10.0, leader_pe=5.0))
        r = rows["LEAD"]
        self.assertEqual(r["direction"], 1, "votes still agree")
        self.assertTrue(r["uncertainty"])
        self.assertFalse(r["locked"], "uncertainty must veto the lock")


# ── persistence ──────────────────────────────────────────────────────────

class TestPersistence(unittest.TestCase):

    def test_lock_requires_consecutive_confirming_scans(self):
        stocks, flow, prem = field()
        tracker = {}
        for i in (1, 2):
            rows, tracker = scan(stocks, flow, prem, tracker, min_confirm=3)
            self.assertEqual(rows["LEAD"]["streak"], i)
            self.assertFalse(rows["LEAD"]["locked"], "locked early at scan %d" % i)
        rows, tracker = scan(stocks, flow, prem, tracker, min_confirm=3)
        self.assertEqual(rows["LEAD"]["streak"], 3)
        self.assertTrue(rows["LEAD"]["locked"])

    def test_streak_resets_on_a_disqualifying_scan(self):
        """Persistence must be CONSECUTIVE — a flicker restarts the count."""
        stocks, flow, prem = field()
        tracker = {}
        rows, tracker = scan(stocks, flow, prem, tracker, min_confirm=3)
        self.assertEqual(rows["LEAD"]["streak"], 1)

        flow["LEAD"]["dv"] = -5000.0                      # votes now disagree
        rows, tracker = scan(stocks, flow, prem, tracker, min_confirm=3)
        self.assertEqual(rows["LEAD"]["streak"], 0)

        flow["LEAD"]["dv"] = 5000.0                       # agreement returns
        rows, tracker = scan(stocks, flow, prem, tracker, min_confirm=3)
        self.assertEqual(rows["LEAD"]["streak"], 1, "streak must restart, not resume")
        self.assertFalse(rows["LEAD"]["locked"])


# ── degenerate inputs ────────────────────────────────────────────────────

class TestDegenerateInputs(unittest.TestCase):

    def test_non_positive_ltp_is_skipped(self):
        stocks, flow, prem = field()
        stocks["DEAD"] = {"ltp": 0.0, "open": 100.0}
        flow["DEAD"] = {"dv": 0.0}
        prem["DEAD"] = (0.0, 0.0)
        rows, _ = scan(stocks, flow, prem)
        self.assertNotIn("DEAD", rows, "a zero-LTP feed row must not be ranked")

    def test_universe_too_small_for_zscores_locks_nothing(self):
        """Under 3 names the z-scores are undefined and return 0, so the
        displacement/flow gates (strict > 0) correctly refuse to fire."""
        stocks = {"A": {"ltp": 102.0, "open": 100.0},
                  "B": {"ltp": 100.1, "open": 100.0}}
        flow = {"A": {"dv": 5000.0}, "B": {"dv": 100.0}}
        prem = {"A": (10.0, -5.0), "B": (0.5, 0.2)}
        rows, _ = scan(stocks, flow, prem)
        self.assertFalse(any(r["locked"] for r in rows.values()))

    def test_missing_open_falls_back_to_spot(self):
        """No open => net displacement is 0 => no spot vote => no lock.
        Must not divide by zero."""
        stocks, flow, prem = field()
        stocks["LEAD"] = {"ltp": 102.0, "open": 0.0}
        rows, _ = scan(stocks, flow, prem)
        r = rows["LEAD"]
        self.assertEqual(r["open"], 102.0)
        self.assertEqual(r["direction"], 0)
        self.assertFalse(r["locked"])

    def test_missing_flow_and_premium_rows_are_tolerated(self):
        """The feeds are independent; a symbol can be missing from either."""
        stocks, _, _ = field()
        rows, _ = scan(stocks, {}, {})
        self.assertIn("LEAD", rows)
        self.assertFalse(any(r["locked"] for r in rows.values()))


if __name__ == "__main__":
    unittest.main(verbosity=2)
