"""Unit tests for the shared scoring engine.

These pin the behaviour that broke previous versions in ways live observation
could not catch: metrics that decay inside their own window, missing data
treated as disqualifying, and a cost gate calibrated so tightly that nothing
in the universe could ever pass it.

Run:  python -m unittest discover -s Backend/tests
"""

import importlib.util
import os
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_P = os.path.normpath(os.path.join(_HERE, os.pardir, "modules", "strategy",
                                   "scoring.py"))
if not os.path.exists(_P):
    _P = os.path.join(_HERE, "scoring.py")
_spec = importlib.util.spec_from_file_location("scoring", _P)
sc = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sc)


class TestPercentileRank(unittest.TestCase):

    def test_monotonic_and_bounded(self):
        r = sc.pct_rank({"a": 1.0, "b": 2.0, "c": 3.0})
        self.assertEqual(r["a"], 0.0)
        self.assertEqual(r["c"], 1.0)
        self.assertTrue(0.0 < r["b"] < 1.0)

    def test_ties_share_average_rank(self):
        r = sc.pct_rank({"a": 5.0, "b": 5.0, "c": 9.0})
        self.assertEqual(r["a"], r["b"])
        self.assertGreater(r["c"], r["a"])

    def test_outlier_does_not_distort(self):
        """The reason percentiles are used instead of z-scores: one stock
        moving enormously must not flatten the ranking of the rest."""
        r = sc.pct_rank({"a": 1.0, "b": 2.0, "c": 3.0, "huge": 1000.0})
        self.assertEqual(r["huge"], 1.0)
        # a, b, c stay evenly separated despite the outlier
        self.assertAlmostEqual(r["b"] - r["a"], r["c"] - r["b"], places=6)

    def test_single_and_empty(self):
        self.assertEqual(sc.pct_rank({"only": 4.0}), {"only": 0.5})
        self.assertEqual(sc.pct_rank({}), {})


class TestRollingEfficiency(unittest.TestCase):

    def test_straight_move_is_one(self):
        self.assertAlmostEqual(sc.rolling_efficiency([100, 101, 102, 103]), 1.0)

    def test_zigzag_is_low(self):
        eff = sc.rolling_efficiency([100, 105, 99, 104, 100])
        self.assertLess(eff, 0.2)

    def test_does_not_decay_when_move_stalls(self):
        """A ROLLING window must forget old path. The since-open version kept
        accumulating path, so its ratio collapsed through the session and a
        floor on it eventually rejected the entire universe."""
        # window that contains only the flat part
        self.assertIsNone(sc.rolling_efficiency([102, 102, 102, 102]))
        # a fresh directional window scores high regardless of earlier chop
        self.assertAlmostEqual(sc.rolling_efficiency([102, 103, 104]), 1.0)

    def test_flat_is_unknown_not_zero(self):
        self.assertIsNone(sc.rolling_efficiency([100, 100, 100]))


class TestRealizedVol(unittest.TestCase):
    """The fallback normaliser, used until a 1-minute ATR accumulates."""

    def test_available_from_three_samples(self):
        self.assertIsNone(sc.realized_vol_pct([100.0, 100.5]))
        self.assertIsNotNone(sc.realized_vol_pct([100.0, 100.5, 101.0]))

    def test_scales_with_volatility(self):
        calm = sc.realized_vol_pct([100.0, 100.1, 100.2, 100.3])
        wild = sc.realized_vol_pct([100.0, 101.0, 102.0, 103.0])
        self.assertGreater(wild, calm)

    def test_one_jump_does_not_set_the_scale(self):
        """Median, not mean. A single 10% print in an otherwise quiet window
        must not inflate the normaliser - that would divide every subsequent
        return by a huge number and rank the stock as motionless exactly when
        it started moving."""
        spots = [100.0, 100.1, 100.2, 100.3, 110.0]
        v = sc.realized_vol_pct(spots)
        self.assertLess(v, 1.0)                 # mean-based would be ~5.0
        self.assertGreater(v, 0.0)

    def test_flat_window_is_unknown(self):
        self.assertIsNone(sc.realized_vol_pct([100.0, 100.0, 100.0, 100.0]))


class TestMissingDataIsUnknown(unittest.TestCase):

    def test_mean_of_present_ignores_none(self):
        self.assertAlmostEqual(sc.mean_of_present([0.2, None, 0.8]), 0.5)

    def test_all_missing_returns_none(self):
        self.assertIsNone(sc.mean_of_present([None, None]))

    def test_a_missing_family_does_not_penalise(self):
        """Composite over 4 families where one is absent must equal the mean of
        the 3 present, NOT a lower number. Treating absence as zero is what
        made half the universe untradeable in the previous design."""
        both = sc.mean_of_present([0.9, 0.9, 0.9, None])
        self.assertAlmostEqual(both, 0.9)


class TestBookImbalance(unittest.TestCase):

    def _leg(self, b, a, bq, aq):
        return {"bid_price": b, "ask_price": a, "bid_qty": bq, "ask_qty": aq}

    def test_bid_heavy_is_positive(self):
        legs = [self._leg(100, 101, 900, 100)]
        self.assertGreater(sc.book_imbalance(legs, 5.0), 0)

    def test_ask_heavy_is_negative(self):
        legs = [self._leg(100, 101, 100, 900)]
        self.assertLess(sc.book_imbalance(legs, 5.0), 0)

    def test_wide_book_is_excluded_as_unknown(self):
        """On a very wide book the quoted sizes are defensive placeholders, not
        intent. Including them would inject noise on exactly the volatile
        names that matter most."""
        legs = [self._leg(12, 30, 900, 100)]          # 86% spread
        self.assertIsNone(sc.book_imbalance(legs, 5.0))

    def test_crossed_book_ignored(self):
        legs = [self._leg(105, 100, 500, 500)]
        self.assertIsNone(sc.book_imbalance(legs, 5.0))


class TestCostGateCalibration(unittest.TestCase):
    """The defect that would have silently disabled the whole strategy."""

    def setUp(self):
        # Realistic measured conditions: 1.88% spread, ~0.4% charges,
        # 0.1% modelled slippage per leg.
        self.rt = sc.round_trip_cost_pct(1.88, 0.4, 0.1)
        self.spot = 1000.0
        self.premium = 50.0        # 5% of spot, ATM
        self.delta = 0.5
        self.gamma = 0.002

    def test_round_trip_excludes_the_limit_cushion(self):
        # spread + charges + 2x slippage = 1.88 + 0.4 + 0.2
        self.assertAlmostEqual(self.rt, 2.48, places=2)

    def test_noise_floor_move_fails_the_gate(self):
        """0.4% of spot (one 15-min ATR unit) returns ~4% on an ATM option,
        which cannot clear a 3x gate on a ~2.5% cost. This is the calibration
        that would have rejected every candidate, every scan, all day."""
        move = self.spot * 0.004
        er = sc.expected_option_return_pct(self.delta, self.gamma, self.premium, move)
        self.assertLess(er, 5.0)
        ok, reason = sc.cost_gate(er, self.rt, 3.0)
        self.assertFalse(ok)
        self.assertIn("COST_GATE", reason)

    def test_target_leg_move_passes_the_gate(self):
        """A real 1% leg returns ~10% on the same option and clears the gate."""
        move = self.spot * 0.01
        er = sc.expected_option_return_pct(self.delta, self.gamma, self.premium, move)
        self.assertGreater(er, 9.0)
        ok, _ = sc.cost_gate(er, self.rt, 3.0)
        self.assertTrue(ok)

    def test_target_move_uses_the_leg_not_the_noise_floor(self):
        """target_move must not collapse to the ATR term when a real leg exists."""
        m = sc.target_move_abs(self.spot, atr_leg_pct=0.4, leg_size_pct=2.0,
                               atr_multiple=2.0, leg_fraction=0.5, floor_pct=0.5)
        # max(2x0.4=0.8, 0.5x2.0=1.0, 0.5) = 1.0% of spot
        self.assertAlmostEqual(m, self.spot * 0.01, places=6)

    def test_target_move_has_a_floor(self):
        m = sc.target_move_abs(self.spot, atr_leg_pct=0.05, leg_size_pct=0.05,
                               atr_multiple=2.0, leg_fraction=0.5, floor_pct=0.5)
        self.assertAlmostEqual(m, self.spot * 0.005, places=6)

    def test_gamma_helps_larger_moves(self):
        small = sc.expected_option_return_pct(0.5, 0.01, 50.0, 5.0)
        big = sc.expected_option_return_pct(0.5, 0.01, 50.0, 20.0)
        # quadratic term makes the big move MORE than 4x the small move
        self.assertGreater(big, 4.0 * small)


class TestStrikeSelection(unittest.TestCase):

    def _c(self, strike, prem, d, g, bid, ask, aq=1000, iv=20.0):
        return {"strike": strike, "premium": prem, "delta": d, "gamma": g,
                "bid_price": bid, "ask_price": ask, "ask_qty": aq, "iv": iv}

    def test_rejects_wide_spread_strikes(self):
        cands = [self._c(100, 50, 0.5, 0.002, 12, 30)]     # 86% spread
        self.assertIsNone(sc.select_strike(cands, 10.0, 0.4, 0.1, 5.0, None, 0))

    def test_rejects_insufficient_quoted_size(self):
        cands = [self._c(100, 50, 0.5, 0.002, 49.5, 50.5, aq=5)]
        self.assertIsNone(sc.select_strike(cands, 10.0, 0.4, 0.1, 5.0, None, 100))

    def test_prefers_better_reward_per_cost(self):
        cheap_otm = self._c(1050, 20, 0.30, 0.004, 19.8, 20.2)
        atm = self._c(1000, 50, 0.50, 0.002, 49.5, 50.5)
        best = sc.select_strike([atm, cheap_otm], 10.0, 0.4, 0.1, 5.0, None, 0)
        self.assertIsNotNone(best)
        # lower premium with decent delta gives more % per rupee of move
        self.assertEqual(best["strike"], 1050)

    def test_iv_penalty_demotes_expensive_vol(self):
        a = self._c(1000, 50, 0.5, 0.002, 49.5, 50.5, iv=90.0)
        b = self._c(1010, 50, 0.5, 0.002, 49.5, 50.5, iv=10.0)
        best = sc.select_strike([a, b], 10.0, 0.4, 0.1, 5.0, 80.0, 0)
        self.assertEqual(best["strike"], 1010)

    def test_near_worthless_premium_not_selected_over_sane_one(self):
        """A 0.30 premium where one tick is 17% must not win on raw % return."""
        junk = self._c(1200, 0.30, 0.02, 0.0001, 0.25, 0.35)   # 33% spread
        sane = self._c(1000, 50, 0.5, 0.002, 49.5, 50.5)
        best = sc.select_strike([junk, sane], 10.0, 0.4, 0.1, 5.0, None, 0)
        self.assertEqual(best["strike"], 1000)


class TestFillModel(unittest.TestCase):

    def test_buy_fills_at_ask_not_at_aggressive_limit(self):
        """NSE fills a marketable limit at the RESTING order's price. Filling
        at the aggressive limit overstates cost badly - measured live fills
        came in ~0.9% BELOW the ask."""
        p = sc.model_fill_price("BUY", bid=49.0, ask=50.0, ltp=49.5, slippage_pct=0.1)
        self.assertAlmostEqual(p, 50.0 * 1.001, places=6)

    def test_sell_fills_at_bid(self):
        p = sc.model_fill_price("SELL", bid=49.0, ask=50.0, ltp=49.5, slippage_pct=0.1)
        self.assertAlmostEqual(p, 49.0 * 0.999, places=6)

    def test_falls_back_to_ltp_without_a_book(self):
        p = sc.model_fill_price("BUY", bid=0, ask=0, ltp=49.5, slippage_pct=0.1)
        self.assertAlmostEqual(p, 49.5 * 1.001, places=6)

    def test_no_book_no_ltp_is_unknown(self):
        self.assertIsNone(sc.model_fill_price("BUY", 0, 0, 0, 0.1))


class TestVolumeRate(unittest.TestCase):

    def test_rate_from_cumulative(self):
        self.assertAlmostEqual(sc.volume_rate([1000.0, 1600.0], 60.0), 10.0)

    def test_counter_reset_is_unknown(self):
        self.assertIsNone(sc.volume_rate([5000.0, 100.0], 60.0))

    def test_insufficient_samples_is_unknown(self):
        self.assertIsNone(sc.volume_rate([1000.0], 60.0))


if __name__ == "__main__":
    unittest.main(verbosity=2)
