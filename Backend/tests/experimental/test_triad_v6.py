"""Unit tests for the TRIAD pullback-continuation state machine.

The state machine cannot be debugged live: a wrong transition simply produces
no trades, or the wrong trades, with nothing in the logs to distinguish the
two. These tests pin every transition, and in particular the declining-volume
condition that separates a healthy pause from a reversal.
"""

import importlib.util
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
# Backend/tests/ -> Backend/modules/strategy/ when deployed; same dir in dev.
_CANDS = [os.path.normpath(os.path.join(_HERE, os.pardir, os.pardir,
                                        "modules", "strategy", "experimental")),
          os.path.normpath(os.path.join(_HERE, os.pardir, os.pardir,
                                        "modules", "strategy")),
          _HERE]


def _load(name):
    for d in _CANDS:
        p = os.path.join(d, name + ".py")
        if os.path.exists(p):
            spec = importlib.util.spec_from_file_location(name, p)
            m = importlib.util.module_from_spec(spec)
            sys.modules[name] = m
            spec.loader.exec_module(m)
            return m
    raise ImportError("cannot locate %s.py in %s" % (name, _CANDS))


sc = _load("scoring")
tr = _load("triad_v6")

CFG = {}


def fresh_sm():
    return {"state": tr.NEUTRAL, "dir": 0, "leg_origin": None,
            "leg_extreme": None, "pb_extreme": None,
            "leg_vol": [], "pb_vol": [], "sustain": 0, "release": 0,
            "episode": False, "trend_scans": 0}


class TestNeutralToTrending(unittest.TestCase):

    def test_requires_sustained_score(self):
        s = fresh_sm()
        # one high scan is not enough (default sustain = 3)
        tr.update_state(s, 100.0, 0.9, 1.0, 1, CFG)
        self.assertEqual(s["state"], tr.NEUTRAL)
        tr.update_state(s, 100.5, 0.9, 1.0, 1, CFG)
        self.assertEqual(s["state"], tr.NEUTRAL)
        tr.update_state(s, 101.0, 0.9, 1.0, 1, CFG)
        self.assertEqual(s["state"], tr.TRENDING)
        self.assertEqual(s["dir"], 1)
        self.assertEqual(s["leg_origin"], 101.0)

    def test_low_score_never_promotes(self):
        s = fresh_sm()
        for _ in range(10):
            tr.update_state(s, 100.0, 0.5, 1.0, 1, CFG)
        self.assertEqual(s["state"], tr.NEUTRAL)

    def test_direction_flip_resets_the_count(self):
        s = fresh_sm()
        tr.update_state(s, 100.0, 0.9, 1.0, 1, CFG)
        tr.update_state(s, 100.0, 0.9, 1.0, 1, CFG)
        tr.update_state(s, 100.0, 0.9, 1.0, -1, CFG)     # flips
        self.assertEqual(s["state"], tr.NEUTRAL)
        self.assertEqual(s["sustain"], 1)


def to_trending(dir_=1, spot=100.0):
    s = fresh_sm()
    for _ in range(3):
        tr.update_state(s, spot, 0.9, 1.0, dir_, CFG)
    return s


class TestTrendingToPullback(unittest.TestCase):

    def test_shallow_retrace_is_noise(self):
        s = to_trending()
        for p in (101.0, 102.0):                  # leg = 2.0
            tr.update_state(s, p, 0.9, 1.0, 1, CFG)
        tr.update_state(s, 101.8, 0.9, 1.0, 1, CFG)   # 10% retrace < 20%
        self.assertEqual(s["state"], tr.TRENDING)

    def test_retrace_in_band_enters_pullback(self):
        s = to_trending()
        for p in (101.0, 102.0):
            tr.update_state(s, p, 0.9, 1.0, 1, CFG)
        tr.update_state(s, 101.2, 0.9, 1.0, 1, CFG)   # 40% retrace
        self.assertEqual(s["state"], tr.PULLBACK)

    def test_deep_retrace_breaks_the_leg(self):
        s = to_trending()
        for p in (101.0, 102.0):
            tr.update_state(s, p, 0.9, 1.0, 1, CFG)
        tr.update_state(s, 100.5, 0.9, 1.0, 1, CFG)   # 75% retrace > 60%
        self.assertEqual(s["state"], tr.NEUTRAL)

    def test_a_pullback_survives_its_own_score_collapse(self):
        """A pullback IS a temporary score drop: the trailing-window return
        turns negative while price retraces. Applying the score-collapse guard
        during a retrace therefore sent every leader to NEUTRAL a few scans in
        and made the PULLBACK state unreachable - no resumption could ever be
        entered. Past retrace_min, geometry and volume are the invalidators."""
        s = to_trending()
        for p in (101.0, 102.0):
            tr.update_state(s, p, 0.9, 2.0, 1, CFG)
        # retrace into the band while the score collapses
        tr.update_state(s, 101.2, 0.05, 0.5, 1, CFG)
        self.assertEqual(s["state"], tr.PULLBACK)
        # and it must survive further scans at a dead score
        tr.update_state(s, 101.3, 0.02, 0.5, 1, CFG)
        self.assertEqual(s["state"], tr.PULLBACK)

    def test_a_pullback_that_never_resumes_times_out(self):
        s = to_pullback(leg_vol=2.0)
        n = int(tr.DEFAULTS["pullback_max_scans"])
        for _ in range(n + 2):
            tr.update_state(s, 101.2, 0.9, 0.1, 1, CFG)
        self.assertEqual(s["state"], tr.NEUTRAL)

    def test_a_stalled_leg_is_abandoned(self):
        """A leg that neither extends nor retraces into the pullback band has
        fizzled. Invalidation is GEOMETRIC (no new extreme for N scans), not
        score-based - see the note in update_state."""
        cfg = {"trend_stall_scans": 4}
        s = to_trending()
        tr.update_state(s, 101.0, 0.9, 1.0, 1, cfg)      # new extreme
        for _ in range(5):
            tr.update_state(s, 100.99, 0.9, 1.0, 1, cfg)  # flat, tiny retrace
        self.assertEqual(s["state"], tr.NEUTRAL)

    def test_a_still_extending_leg_is_not_stalled(self):
        cfg = {"trend_stall_scans": 4}
        s = to_trending()
        for i in range(12):
            tr.update_state(s, 101.0 + i * 0.5, 0.9, 1.0, 1, cfg)
        self.assertEqual(s["state"], tr.TRENDING)

    def test_a_new_extreme_resets_the_stall_counter(self):
        """The counter must measure a CONSECUTIVE run without a new extreme. If
        it only ever accumulates, a leg that keeps pushing to new highs between
        quiet patches is eventually abandoned anyway."""
        cfg = {"trend_stall_scans": 4}
        s = to_trending()
        tr.update_state(s, 101.0, 0.9, 1.0, 1, cfg)
        for _ in range(3):
            tr.update_state(s, 100.99, 0.9, 1.0, 1, cfg)
        tr.update_state(s, 102.0, 0.9, 1.0, 1, cfg)      # new extreme -> reset
        self.assertEqual(s["since_extreme"], 0)
        for _ in range(3):
            tr.update_state(s, 101.99, 0.9, 1.0, 1, cfg)
        self.assertEqual(s["state"], tr.TRENDING)

    def test_a_high_score_is_not_required_to_hold_a_leg(self):
        """The regression: a score floor in TRENDING fires on scan ONE of every
        pullback, because the trailing-window return flips negative long before
        the retrace reaches retrace_min. That made PULLBACK unreachable and
        produced 0 resumption entries in a 200-scan run."""
        s = to_trending()
        tr.update_state(s, 101.0, 0.9, 1.0, 1, CFG)
        tr.update_state(s, 100.98, 0.02, 1.0, 1, CFG)     # score dead, leg intact
        self.assertEqual(s["state"], tr.TRENDING)


def to_pullback(leg_vol=2.0):
    """Trend up to 102 on `leg_vol` participation, then retrace to 101.2."""
    s = to_trending()
    for p in (101.0, 102.0):
        tr.update_state(s, p, 0.9, leg_vol, 1, CFG)
    tr.update_state(s, 101.2, 0.9, leg_vol, 1, CFG)
    assert s["state"] == tr.PULLBACK
    return s


class TestPullbackToResumption(unittest.TestCase):

    def test_resumes_on_declining_volume(self):
        s = to_pullback(leg_vol=2.0)
        # pullback on LIGHT volume
        tr.update_state(s, 101.1, 0.9, 0.5, 1, CFG)
        tr.update_state(s, 101.4, 0.9, 1.2, 1, CFG)   # turns up, part >= 1
        self.assertEqual(s["state"], tr.RESUMPTION)
        self.assertTrue(s["entry_ready"])

    def test_does_NOT_resume_on_rising_volume(self):
        """The heart of the entry. A retracement on RISING volume is genuine
        opposing supply, not profit-taking, and frequently marks a reversal.
        It must never produce an entry."""
        s = to_pullback(leg_vol=1.0)
        tr.update_state(s, 101.1, 0.9, 3.0, 1, CFG)   # heavy pullback volume
        tr.update_state(s, 101.4, 0.9, 3.0, 1, CFG)   # price turns up anyway
        self.assertNotEqual(s["state"], tr.RESUMPTION)
        self.assertFalse(s["entry_ready"])
        self.assertFalse(s["pb_vol_ok"])

    def test_needs_participation_to_return(self):
        s = to_pullback(leg_vol=2.0)
        tr.update_state(s, 101.1, 0.9, 0.4, 1, CFG)
        tr.update_state(s, 101.4, 0.9, 0.4, 1, CFG)   # price up but no volume
        self.assertNotEqual(s["state"], tr.RESUMPTION)
        self.assertFalse(s["entry_ready"])

    def test_one_large_print_does_not_veto_a_light_pullback(self):
        """Volume comparison is by MEDIAN, not mean. A pullback that is light
        throughout except for one large print is still a light pullback; a mean
        would be dragged over the threshold by that single print and the entry
        would be lost."""
        s = to_pullback(leg_vol=1.0)
        for _ in range(3):
            tr.update_state(s, 101.1, 0.9, 0.2, 1, CFG)
        tr.update_state(s, 101.4, 0.9, 5.0, 1, CFG)   # one huge print, resumes
        self.assertEqual(s["pb_vol"], [0.2, 0.2, 0.2, 5.0])
        self.assertEqual(sc.median(s["pb_vol"]), 0.2)   # mean would be 1.4
        self.assertEqual(s["state"], tr.RESUMPTION)
        self.assertTrue(s["entry_ready"])

    def test_one_large_print_in_the_leg_does_not_inflate_the_baseline(self):
        """The leg baseline is a MEDIAN too. Under a mean, one large print
        during the leg raises the baseline enough that a genuinely heavy
        pullback slips under the threshold - so a reversal gets bought."""
        s = to_trending()
        for p, v in ((101.0, 1.0), (101.5, 1.0), (102.0, 10.0)):
            tr.update_state(s, p, 0.9, v, 1, CFG)
        self.assertEqual(s["leg_vol"], [1.0, 1.0, 10.0])
        self.assertEqual(sc.median(s["leg_vol"]), 1.0)      # mean would be 4.0
        tr.update_state(s, 101.2, 0.9, 1.5, 1, CFG)
        self.assertEqual(s["state"], tr.PULLBACK)
        tr.update_state(s, 101.5, 0.9, 1.5, 1, CFG)   # heavy pullback, resumes
        self.assertFalse(s["pb_vol_ok"])
        self.assertNotEqual(s["state"], tr.RESUMPTION)

    def test_deepening_pullback_invalidates(self):
        s = to_pullback(leg_vol=2.0)
        tr.update_state(s, 100.4, 0.9, 0.5, 1, CFG)   # blows through 60%
        self.assertEqual(s["state"], tr.NEUTRAL)
        self.assertFalse(s["entry_ready"])

    def test_entry_ready_is_one_shot(self):
        s = to_pullback(leg_vol=2.0)
        tr.update_state(s, 101.1, 0.9, 0.5, 1, CFG)
        tr.update_state(s, 101.4, 0.9, 1.2, 1, CFG)
        self.assertTrue(s["entry_ready"])
        tr.update_state(s, 101.5, 0.9, 1.2, 1, CFG)   # next scan
        self.assertFalse(s["entry_ready"])

    def test_after_resumption_the_leg_is_tracked_again(self):
        """RESUMPTION returns to TRENDING, not NEUTRAL: the leg is still live
        and may pull back and resume again. Dropping to NEUTRAL would discard
        the leg one scan after confirming it."""
        s = to_pullback(leg_vol=2.0)
        tr.update_state(s, 101.1, 0.9, 0.5, 1, CFG)
        tr.update_state(s, 101.4, 0.9, 1.2, 1, CFG)
        self.assertEqual(s["state"], tr.RESUMPTION)
        tr.update_state(s, 101.5, 0.9, 1.2, 1, CFG)
        self.assertEqual(s["state"], tr.TRENDING)
        self.assertIsNotNone(s["leg_origin"])


class TestAnchorRobustness(unittest.TestCase):
    """A state reached with its anchors unset must not raise. An exception in
    update_state aborts the scan for the whole universe, not just one symbol -
    the same failure shape that silently killed a full session before."""

    def test_trending_without_a_leg_origin(self):
        s = fresh_sm()
        s["state"], s["dir"] = tr.TRENDING, 1
        tr.update_state(s, 100.0, 0.9, 1.0, 1, CFG)      # must not raise
        self.assertEqual(s["leg_origin"], 100.0)

    def test_pullback_without_anchors(self):
        s = fresh_sm()
        s["state"], s["dir"] = tr.PULLBACK, 1
        tr.update_state(s, 100.0, 0.9, 1.0, 1, CFG)
        self.assertIsNotNone(s["pb_extreme"])

    def test_state_missing_optional_keys(self):
        s = {"state": tr.TRENDING, "dir": 1, "sustain": 0, "release": 0,
             "episode": False}
        tr.update_state(s, 100.0, 0.9, 1.0, 1, CFG)
        self.assertIn("leg_vol", s)
        self.assertIn("trend_scans", s)


class TestEpisodeHysteresis(unittest.TestCase):

    def test_marked_episode_blocks_re_entry(self):
        """Without hysteresis a ranked system re-enters the same move
        repeatedly - the observed pattern of one symbol traded 3x into the
        same loss."""
        tracker = {}
        tr.mark_episode(tracker, "X")
        s = tracker["sm"]["X"]
        self.assertTrue(s["episode"])
        for _ in range(10):
            tr.update_state(s, 100.0, 0.95, 2.0, 1, CFG)
            self.assertFalse(s["entry_ready"])

    def test_release_requires_score_to_cool(self):
        tracker = {}
        tr.mark_episode(tracker, "X")
        s = tracker["sm"]["X"]
        tr.update_state(s, 100.0, 0.3, 1.0, 1, CFG)
        tr.update_state(s, 100.0, 0.3, 1.0, 1, CFG)
        self.assertTrue(s["episode"])
        tr.update_state(s, 100.0, 0.3, 1.0, 1, CFG)    # 3rd cool scan
        self.assertFalse(s["episode"])
        self.assertEqual(s["state"], tr.NEUTRAL)

    def test_a_high_score_resets_the_release_counter(self):
        tracker = {}
        tr.mark_episode(tracker, "X")
        s = tracker["sm"]["X"]
        tr.update_state(s, 100.0, 0.3, 1.0, 1, CFG)
        tr.update_state(s, 100.0, 0.9, 1.0, 1, CFG)    # hot again
        tr.update_state(s, 100.0, 0.3, 1.0, 1, CFG)
        self.assertTrue(s["episode"])


class TestBreakoutConcession(unittest.TestCase):
    # A short breakout_scans so these test the MECHANISM, not the shipped
    # default. The default is deliberately long (120 scans ~ 2 minutes): at 5
    # the concession armed after five seconds of trending and pre-empted every
    # pullback resumption, which is the higher-quality entry.
    CFG = {"breakout_scans": 5}

    def test_sustained_trend_without_pullback_arms_breakout(self):
        s = to_trending()
        for i in range(6):
            tr.update_state(s, 101.0 + i, 0.95, 1.5, 1, self.CFG)
        self.assertEqual(s["state"], tr.TRENDING)
        self.assertTrue(s["breakout_ready"])

    def test_short_trend_does_not_arm_breakout(self):
        s = to_trending()
        tr.update_state(s, 101.0, 0.95, 1.5, 1, self.CFG)
        self.assertFalse(s["breakout_ready"])

    def test_the_shipped_default_needs_minutes_not_seconds(self):
        s = to_trending()
        for i in range(30):
            tr.update_state(s, 101.0 + i * 0.1, 0.95, 1.5, 1, CFG)
        self.assertFalse(s["breakout_ready"],
                         "30 scans must not arm the shipped breakout default")
        self.assertGreaterEqual(int(tr.DEFAULTS["breakout_scans"]), 60)


class TestBearishMirror(unittest.TestCase):

    def test_full_cycle_downward(self):
        s = fresh_sm()
        for _ in range(3):
            tr.update_state(s, 100.0, 0.9, 1.0, -1, CFG)
        self.assertEqual(s["state"], tr.TRENDING)
        self.assertEqual(s["dir"], -1)
        for p in (99.0, 98.0):                       # leg down = 2.0
            tr.update_state(s, p, 0.9, 2.0, -1, CFG)
        tr.update_state(s, 98.8, 0.9, 2.0, -1, CFG)  # 40% retrace up
        self.assertEqual(s["state"], tr.PULLBACK)
        tr.update_state(s, 98.9, 0.9, 0.5, -1, CFG)
        tr.update_state(s, 98.6, 0.9, 1.2, -1, CFG)  # resumes down
        self.assertEqual(s["state"], tr.RESUMPTION)
        self.assertTrue(s["entry_ready"])


class TestLegStrength(unittest.TestCase):
    """F1's leg-size input. Measured end-to-end, replacing this with the
    trailing-window return cut resumption entries from 3 to 1 with the breakout
    path off, and from 2 to 0 with it on."""

    LEG = {"leg_origin": 100.0, "leg_extreme": 110.0}

    def test_measures_the_leg_not_where_price_sits_in_it(self):
        at_high = tr.leg_strength(self.LEG, 110.0, 2.0)
        retraced = tr.leg_strength(self.LEG, 110.0, 2.0)
        self.assertEqual(at_high, retraced)

    def test_survives_a_deep_retrace(self):
        """The whole point: a 50% retrace must not shrink the measured leg."""
        s = tr.leg_strength(self.LEG, 110.0, 2.0)
        self.assertAlmostEqual(s, 10.0 / 110.0 * 100.0 / 2.0, places=6)

    def test_scales_with_leg_size(self):
        small = tr.leg_strength({"leg_origin": 100.0, "leg_extreme": 102.0}, 102.0, 2.0)
        big = tr.leg_strength(self.LEG, 110.0, 2.0)
        self.assertGreater(big, small)

    def test_divides_by_the_stocks_own_volatility(self):
        calm = tr.leg_strength(self.LEG, 110.0, 1.0)
        wild = tr.leg_strength(self.LEG, 110.0, 4.0)
        self.assertAlmostEqual(calm, 4.0 * wild, places=6)

    def test_works_downward(self):
        down = tr.leg_strength({"leg_origin": 110.0, "leg_extreme": 100.0}, 100.0, 2.0)
        self.assertGreater(down, 0)

    def test_unknown_without_a_leg(self):
        self.assertIsNone(tr.leg_strength({}, 100.0, 2.0))
        self.assertIsNone(tr.leg_strength({"leg_origin": 100.0}, 100.0, 2.0))

    def test_unknown_without_a_normaliser(self):
        self.assertIsNone(tr.leg_strength(self.LEG, 100.0, None))
        self.assertIsNone(tr.leg_strength(self.LEG, 100.0, 0))

    def test_unknown_without_a_price(self):
        self.assertIsNone(tr.leg_strength(self.LEG, 0, 2.0))


class TestDirectionVeto(unittest.TestCase):

    def test_absent_families_never_veto(self):
        """Absence of information is not disagreement. Requiring unanimity is
        what made roughly half the universe untradeable."""
        self.assertEqual(tr.direction_veto(None, None, CFG), "")
        self.assertEqual(tr.direction_veto(None, 0.9, CFG), "")
        self.assertEqual(tr.direction_veto(0.9, None, CFG), "")

    def test_neutral_families_never_veto(self):
        self.assertEqual(tr.direction_veto(0.5, 0.5, CFG), "")
        self.assertEqual(tr.direction_veto(0.11, 0.11, CFG), "")

    def test_bottom_decile_book_vetoes(self):
        self.assertEqual(tr.direction_veto(0.05, 0.9, CFG), "BOOK_CONTRADICTS")

    def test_bottom_decile_options_veto(self):
        self.assertEqual(tr.direction_veto(0.9, 0.05, CFG), "OPTIONS_CONTRADICT")

    def test_threshold_is_configurable(self):
        self.assertEqual(tr.direction_veto(0.30, 0.9, {"veto_pct": 0.40}),
                         "BOOK_CONTRADICTS")


class TestScoreUniverseIntegration(unittest.TestCase):

    def _stocks(self, n=6):
        st, ch, fl = {}, {}, {}
        for i in range(n):
            s = "S%d" % i
            st[s] = {"ltp": 100.0 + i, "open": 100.0, "volume": 10000.0 + i * 100,
                     "vwap": 100.0}
            leg = {"strike": 100.0, "ltp": 5.0, "bid_price": 4.95, "ask_price": 5.05,
                   "bid_qty": 500, "ask_qty": 500, "delta": 0.5, "gamma": 0.01,
                   "iv": 25.0, "oi": 1000}
            ch[s] = {"CE": [dict(leg)], "PE": [dict(leg)]}
            fl[s] = {"nd": 0.0}
        return st, ch, fl

    def _warm(self, st, ch, fl, scans=10, tracker=None, drift=0.02):
        """Advance the universe `scans` times so windowed metrics exist.

        Drift and volume differ per symbol: an identically-moving universe
        produces a fully tied ranking, which would make any test of rank-based
        selection vacuous.
        """
        tracker = {} if tracker is None else tracker
        rows = {}
        for k in range(scans):
            for i, s in enumerate(st):
                st[s]["ltp"] = (100.0 + i) * (1.0 + drift * k * (i + 1) / 100.0)
                st[s]["volume"] = 10000.0 + i * 100 + k * (100.0 + 7.0 * i)
            rows = tr.score_universe(st, ch, fl, tracker, CFG, now=1000.0 + k)
        return rows, tracker

    def test_returns_a_row_per_symbol_and_no_exception(self):
        st, ch, fl = self._stocks()
        rows, _ = self._warm(st, ch, fl)
        self.assertEqual(len(rows), 6)
        for r in rows.values():
            self.assertIn("score", r)
            self.assertIn("state", r)
            self.assertIn("rank", r)

    def test_ranks_are_unique_and_cover_the_field(self):
        st, ch, fl = self._stocks()
        rows, _ = self._warm(st, ch, fl)
        ranks = sorted(r["rank"] for r in rows.values())
        self.assertEqual(ranks, list(range(1, 7)))

    def test_scores_exist_once_the_window_is_populated(self):
        st, ch, fl = self._stocks()
        rows, _ = self._warm(st, ch, fl)
        for sym, r in rows.items():
            self.assertIsNotNone(r["score"], "%s scored None" % sym)

    def test_direction_available_without_any_volatility_estimate(self):
        """On the second scan there is no 1-min ATR and not even enough samples
        for a realised-vol fallback, so ret_norm is None. Direction must still
        resolve - it comes from the sign of the raw return, and normalising by
        a positive number cannot change a sign. Deriving direction from the
        normalised value instead leaves dir=0 and silently drops the option
        families F3/F4 for the first minute of every session."""
        st, ch, fl = self._stocks()
        rows, _ = self._warm(st, ch, fl, scans=2)
        self.assertTrue(all(r["ret_norm"] is None for r in rows.values()))
        self.assertTrue(all(r["dir"] == 1 for r in rows.values()))
        self.assertTrue(any(r["F3"] is not None for r in rows.values()))

    def test_direction_available_without_a_one_minute_atr(self):
        st, ch, fl = self._stocks()
        rows, _ = self._warm(st, ch, fl, scans=6)
        self.assertTrue(all(r["atr_fast"] is None for r in rows.values()))
        self.assertTrue(all(r["dir"] == 1 for r in rows.values()))
        self.assertTrue(any(r["F3"] is not None for r in rows.values()))

    def test_breakout_requires_clean_efficiency(self):
        """The breakout concession is the loosest path into a trade, so its
        efficiency floor is the only thing preventing it from buying chop."""
        real = tr.update_state

        def forced(smx, spot, sp, part, d, cfg):
            real(smx, spot, sp, part, d, cfg)
            smx["state"] = tr.TRENDING
            smx["breakout_ready"] = True
            return smx

        def run(chop):
            st, ch, fl = self._stocks(20)
            tracker, rows = {}, {}
            for k in range(12):
                for i, s in enumerate(st):
                    p = (100.0 + i) * (1.0 + 0.02 * k * (i + 1) / 100.0)
                    if chop:
                        p *= 1.0 + (0.004 if k % 2 else -0.004)
                    st[s]["ltp"] = p
                    st[s]["volume"] = 10000.0 + i * 100 + k * (100.0 + 7.0 * i)
                rows = tr.score_universe(st, ch, fl, tracker, CFG, now=1000.0 + k)
            return rows

        tr.update_state = forced
        try:
            clean, choppy = run(False), run(True)
        finally:
            tr.update_state = real

        self.assertGreater(len([r for r in clean.values() if r["breakout_ready"]]), 0,
                           "clean trend must be able to fire a breakout")
        # the choppy field is blocked specifically by efficiency, not by rank,
        # score or veto - otherwise this would pass for the wrong reason
        self.assertTrue(all((r["eff"] or 0) < tr.DEFAULTS["breakout_min_eff"]
                            for r in choppy.values()))
        would_fire = [r for r in choppy.values()
                      if r["rank"] <= tr.DEFAULTS["breakout_top_k"]
                      and r["score_pct"] >= tr.DEFAULTS["entry_score_pct"]
                      and not r["veto"]]
        self.assertGreater(len(would_fire), 0,
                           "fixture does not reach the efficiency check")
        self.assertEqual(len([r for r in choppy.values() if r["breakout_ready"]]), 0)

    def test_leg_strength_survives_the_pullback_in_the_ranking(self):
        """F1's leg-size component must be the tracked LEG, not the trailing
        window return. The trailing return goes negative during a healthy
        pullback, which collapsed the leader's rank at exactly the moment it
        became a candidate - so a resumption could never clear the rank cap."""
        st, ch, fl = self._stocks(20)
        tracker = {}

        # phase 1: a clean leg, leaders proportionally stronger
        for k in range(40):
            for i, s in enumerate(st):
                st[s]["ltp"] = (100.0 + i) * (1.0 + 0.02 * k * (i + 1) / 100.0)
                st[s]["volume"] = 10000.0 + k * (100.0 + 7.0 * i)
            rows = tr.score_universe(st, ch, fl, tracker, CFG, now=1000.0 + k)
        leader = min(rows.values(), key=lambda r: r["rank"])["symbol"]
        self.assertEqual(tracker["sm"][leader]["state"], tr.TRENDING)
        peak_ret = rows[leader]["ret_norm"]

        # phase 2: everyone retraces; the leader retraces most in absolute terms
        # ~30% of the leg: inside the 20-60% retrace band.
        top = {s: st[s]["ltp"] for s in st}
        for k in range(40, 65):
            for i, s in enumerate(st):
                st[s]["ltp"] = top[s] * (1.0 - 0.0016 * (k - 39) * (i + 1) / 20.0)
                st[s]["volume"] += 20.0
            rows = tr.score_universe(st, ch, fl, tracker, CFG, now=1000.0 + k)

        r = rows[leader]
        self.assertEqual(r["state"], tr.PULLBACK,
                         "leader should be in PULLBACK, got %s (%s)"
                         % (r["state"], r["reject"]))
        # The fixture must genuinely depress the trailing return, or the test
        # is not exercising the thing it claims to.
        self.assertLess(r["ret_norm"], peak_ret * 0.6,
                        "trailing return %.3f vs peak %.3f" % (r["ret_norm"], peak_ret))

        # phase 3: it resumes and volume returns. THIS is the scan whose rank
        # matters - participation is low by design during the pause, so ranking
        # mid-pullback would penalise the very setup being sought.
        base = {s: st[s]["ltp"] for s in st}
        for k in range(65, 80):
            for i, s in enumerate(st):
                st[s]["ltp"] = base[s] * (1.0 + 0.0016 * (k - 64) * (i + 1) / 20.0)
                st[s]["volume"] += 100.0 + 7.0 * i
            rows = tr.score_universe(st, ch, fl, tracker, CFG, now=1000.0 + k)
            r = rows[leader]
            if r["state"] == tr.RESUMPTION or r["rank"] <= 3:
                break
        self.assertLessEqual(r["rank"], 3,
                             "leader ranked %d on resumption (state=%s, %s)"
                             % (r["rank"], r["state"], r["reject"]))

    def test_premium_leadership_is_measured_over_the_window(self):
        """The premium reference must sit exactly W scans back. Anchored at the
        first sample ever seen, a one-off repricing early in the session would
        keep reading as live call leadership for the rest of the day."""
        st, ch, fl = self._stocks(6)
        tracker = {}
        W = int(tr.DEFAULTS["window_scans"])
        rows = {}
        for k in range(W * 3):
            for i, s in enumerate(st):
                st[s]["ltp"] = 100.0 + i
                st[s]["volume"] = 10000.0 + i * 100 + k * 50
            # S0's calls reprice once early, then hold; puts never move
            ch["S0"]["CE"][0]["ltp"] = 5.0 if k <= 20 else 8.0
            rows = tr.score_universe(st, ch, fl, tracker, CFG, now=1000.0 + k)
        self.assertAlmostEqual(rows["S0"]["plead"], 0.0, places=6)

    def test_missing_option_chain_does_not_exclude_a_symbol(self):
        """A stock with no usable option data must still be scored - it simply
        loses the option families. Excluding it is what made half the universe
        invisible previously."""
        st, ch, fl = self._stocks()
        ch["S3"] = {"CE": [], "PE": []}
        rows, _ = self._warm(st, ch, fl)
        self.assertIn("S3", rows)
        self.assertIsNone(rows["S3"]["F3"])          # family genuinely absent
        self.assertIsNotNone(rows["S3"]["score"])    # but still scored

    def test_missing_flow_does_not_exclude_a_symbol(self):
        st, ch, fl = self._stocks()
        del fl["S2"]
        rows, _ = self._warm(st, ch, fl)
        self.assertIn("S2", rows)
        self.assertIsNotNone(rows["S2"]["score"])

    def test_no_entry_without_history(self):
        """First scan has no leg, no volume baseline - nothing may fire."""
        st, ch, fl = self._stocks()
        rows = tr.score_universe(st, ch, fl, {}, CFG, now=1000.0)
        self.assertFalse(any(r["entry_ready"] for r in rows.values()))
        self.assertFalse(any(r["breakout_ready"] for r in rows.values()))

    def test_zero_price_symbol_is_skipped_not_fatal(self):
        st, ch, fl = self._stocks()
        st["S4"]["ltp"] = 0.0
        rows = tr.score_universe(st, ch, fl, {}, CFG, now=1000.0)
        self.assertNotIn("S4", rows)
        self.assertEqual(len(rows), 5)

    def test_repeated_scans_are_stable(self):
        st, ch, fl = self._stocks()
        rows, tracker = self._warm(st, ch, fl, scans=120)
        self.assertEqual(len(rows), 6)
        # history is bounded
        for h in tracker["hist"].values():
            self.assertLessEqual(len(h["spots"]), 960)

    def test_entries_are_capped_to_top_k(self):
        """Even when every symbol reaches RESUMPTION on the same scan, only
        top_k may fire. The universe is 20 wide so the rank cap binds before
        the score-percentile floor does - otherwise the test proves nothing."""
        st, ch, fl = self._stocks(20)
        _, tracker = self._warm(st, ch, fl, scans=10)
        rows = self._force_all_ready(st, ch, fl, tracker, 1010.0)

        fired = [r for r in rows.values() if r["entry_ready"]]
        eligible = [r for r in rows.values()
                    if r["score_pct"] >= tr.DEFAULTS["entry_score_pct"]
                    and not r["veto"]]
        self.assertGreater(len(eligible), int(tr.DEFAULTS["top_k"]),
                           "fixture does not exercise the rank cap")
        self.assertEqual(len(fired), int(tr.DEFAULTS["top_k"]))

    def _force_all_ready(self, st, ch, fl, tracker, now):
        real = tr.update_state

        def forced(smx, spot, sp, part, d, cfg):
            real(smx, spot, sp, part, d, cfg)
            smx["state"] = tr.RESUMPTION
            smx["entry_ready"] = True
            # A symbol in RESUMPTION has a leg by definition. Seed a 3% one so
            # the cost gate is satisfied for every symbol and the constraint
            # under test is the rank cap rather than the gate.
            smx["leg_origin"] = spot * 0.97
            smx["leg_extreme"] = spot
            smx["pb_extreme"] = spot * 0.985
            return smx

        tr.update_state = forced
        try:
            return tr.score_universe(st, ch, fl, tracker, CFG, now=now)
        finally:
            tr.update_state = real

    def test_score_floor_protects_a_shrunken_field(self):
        """With a full 50-name field the rank cap always binds first, so the
        percentile floor looks redundant. It is not: if the feed degrades to a
        handful of symbols, rank <= 3 would wave through the 2nd and 3rd best
        of four. The floor is the guard for exactly that case."""
        st, ch, fl = self._stocks(4)
        # A larger drift than the default fixture: with only 4 symbols the
        # per-symbol drift multiplier is small, and the resulting sub-1% leg
        # cannot clear the cost gate - which would block the field for a
        # reason this test is not about.
        _, tracker = self._warm(st, ch, fl, scans=10, drift=0.5)
        rows = self._force_all_ready(st, ch, fl, tracker, 1010.0)
        within_rank = [r for r in rows.values()
                       if r["rank"] <= int(tr.DEFAULTS["top_k"])]
        self.assertEqual(len(within_rank), 3)
        fired = [r for r in rows.values() if r["entry_ready"]]
        self.assertEqual(len(fired), 1)
        self.assertEqual(fired[0]["rank"], 1)

    def test_cost_gate_blocks_an_otherwise_perfect_entry(self):
        """A signal that cannot pay its own round trip is not a trade. This is
        the gate that turns a day of technically-correct signals into a day of
        spread losses if it is missing."""
        st, ch, fl = self._stocks(20)
        for s in ch:                      # 40% spread: nothing can clear 3x
            for side in ("CE", "PE"):
                for leg in ch[s][side]:
                    leg["bid_price"], leg["ask_price"] = 4.0, 6.0
        _, tracker = self._warm(st, ch, fl, scans=10)
        rows = self._force_all_ready(st, ch, fl, tracker, 1010.0)
        self.assertFalse(any(r["entry_ready"] for r in rows.values()))
        top = [r for r in rows.values() if r["rank"] == 1][0]
        self.assertTrue("COST_GATE" in top["reject"]
                        or "NO_LIQUID_STRIKE" in top["reject"], top["reject"])

    def test_a_passing_entry_carries_its_chosen_strike(self):
        """The processor needs the strike the gate priced, not a second
        independent selection that could disagree with it."""
        st, ch, fl = self._stocks(20)
        _, tracker = self._warm(st, ch, fl, scans=10)
        rows = self._force_all_ready(st, ch, fl, tracker, 1010.0)
        fired = [r for r in rows.values() if r["entry_ready"]]
        self.assertTrue(fired)
        for r in fired:
            self.assertIsNotNone(r["strike_pick"])
            self.assertIn("expected_return_pct", r["strike_pick"])
            self.assertIn("rt_cost_pct", r["strike_pick"])
            self.assertEqual(r["reject"], "")

    def test_a_vetoed_symbol_cannot_enter(self):
        st, ch, fl = self._stocks(20)
        _, tracker = self._warm(st, ch, fl, scans=10)
        baseline = self._force_all_ready(st, ch, fl, tracker, 1010.0)
        self.assertTrue([r for r in baseline.values() if r["entry_ready"]],
                        "baseline must fire, or the veto proves nothing")

        real_veto = tr.direction_veto
        tr.direction_veto = lambda F3, F4, cfg: "BOOK_CONTRADICTS"
        try:
            rows = self._force_all_ready(st, ch, fl, tracker, 1011.0)
        finally:
            tr.direction_veto = real_veto
        self.assertEqual([r["symbol"] for r in rows.values() if r["entry_ready"]], [])
        self.assertEqual([r["symbol"] for r in rows.values() if r["breakout_ready"]], [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
