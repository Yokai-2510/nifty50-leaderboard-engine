"""Invariants on the live config and the fill chain.

These exist because the same defect class bit twice in one session:

  * _seed_block only FILLS missing keys, and load_configs writes the merged
    result back, so obsolete values survive a rewrite indefinitely. TRIAD ran
    with stop_loss -10 / target ON for a full session after the registry had
    declared -22 / target OFF.
  * Syncing live to the seed then pulled trailing_target=ENABLED out of the
    shared base block into TRIAD, giving it two peak-trails — trailing_target is
    checked BEFORE trailing_stop, so it silently becomes the governing exit.

A drifted config produces no error and no log line. It just trades differently
from the strategy that was designed and reviewed.
"""

import io
import json
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
BACKEND = os.path.normpath(os.path.join(_HERE, os.pardir))
for p in (os.path.join(BACKEND, "modules"), BACKEND):
    if p not in sys.path:
        sys.path.insert(0, p)

from strategy import scoring as sc                                    # noqa: E402
from strategy import strategy_registry as registry                    # noqa: E402
from strategy.strategy_utils import calculate_paper_charges           # noqa: E402
from strategy.order_management import _paper_fill_price               # noqa: E402
from strategy.instrument_selection import (                           # noqa: E402
    calculate_entry_limit_price, calculate_exit_limit_price)

CFG_PATH = os.path.join(BACKEND, "source", "strategy_configs.json")
RANKED = ("triad", "odc")


def load():
    with io.open(CFG_PATH, encoding="utf-8") as f:
        return json.load(f)


class TestLiveConfigMatchesTheRegistry(unittest.TestCase):
    """The registry is the declared design. The live file is what actually
    trades. When they disagree, the design is not what is running."""

    def setUp(self):
        self.cfg = load()

    def test_entry_keys_match_exactly(self):
        for sid in RANKED:
            seed = registry._seed_block(sid, self.cfg)["entry"]
            live = self.cfg["strategies"][sid]["entry"]
            self.assertEqual(sorted(live), sorted(seed),
                             "%s entry keys drifted from the registry" % sid)

    def test_exit_keys_match_exactly(self):
        for sid in RANKED:
            seed = registry._seed_block(sid, self.cfg)["exit"]
            live = self.cfg["strategies"][sid]["exit"]
            self.assertEqual(sorted(live), sorted(seed),
                             "%s exit keys drifted from the registry" % sid)

    def test_exit_conditions_has_every_expected_section(self):
        # STRUCTURE only, not values: stop_loss/target/trailing percentages are
        # meant to be live-tunable from the frontend, and the platform is
        # explicitly designed so user edits survive restarts (config_loader).
        # A missing SECTION is still a real defect (something reads it
        # unconditionally); a different NUMBER in a tunable field is not.
        for sid in RANKED:
            seed = registry._seed_block(sid, self.cfg).get("exit_conditions") or {}
            live = self.cfg["strategies"][sid]["exit_conditions"]
            for k in seed:
                self.assertIn(k, live,
                              "%s exit_conditions missing section %r" % (sid, k))


class TestExitEnvelopeIsCoherent(unittest.TestCase):

    def setUp(self):
        self.cfg = load()

    def test_exactly_one_peak_trail_per_strategy(self):
        """trailing_target is independent of target.enabled and is evaluated
        BEFORE trailing_stop, so enabling both gives two trails and the nearer
        level governs — usually not the one that was tuned."""
        for sid in RANKED:
            ec = self.cfg["strategies"][sid]["exit_conditions"]
            on = [k for k in ("trailing_stop", "trailing_target")
                  if ec.get(k, {}).get("enabled")]
            self.assertEqual(len(on), 1,
                             "%s has %d peak-trails enabled: %s" % (sid, len(on), on))

    def test_the_hard_stop_is_looser_than_the_structural_stop(self):
        """The structural exit is the primary one. A hard stop tighter than the
        structure it is backing up would pre-empt it on every trade."""
        for sid in RANKED:
            ec = self.cfg["strategies"][sid]["exit_conditions"]
            sl = abs(float(ec["stop_loss"]["percentage"]))
            buf = float(self.cfg["strategies"][sid]["exit"]["structure_break_buffer_pct"])
            # buffer is on SPOT; on a ~0.5-delta option whose premium is ~5% of
            # spot, a 1% spot move is ~10% of premium, so scale by 10.
            self.assertGreater(sl, buf * 10.0,
                               "%s stop_loss %.0f%% is inside its structural "
                               "buffer (%.2f%% spot ~ %.1f%% premium)"
                               % (sid, sl, buf, buf * 10.0))

    def test_no_fixed_profit_target(self):
        """Both specs say hold time and exit level are emergent; a fixed target
        truncates exactly the large moves the strategies exist to capture."""
        for sid in RANKED:
            self.assertFalse(
                self.cfg["strategies"][sid]["exit_conditions"]["target"]["enabled"],
                "%s has a fixed profit target enabled" % sid)

    def test_trail_arms_above_the_round_trip_cost(self):
        """A trail that arms below the cost of the round trip books a loss as a
        'trailing stop win'."""
        for sid in RANKED:
            ec = self.cfg["strategies"][sid]["exit_conditions"]
            e = self.cfg["strategies"][sid]["entry"]
            rt = sc.round_trip_cost_pct(1.9, e["charges_pct"], e["slippage_pct"])
            self.assertGreater(float(ec["trailing_stop"]["activation_pct"]), rt,
                               "%s trail arms at %.1f%% but a round trip costs %.2f%%"
                               % (sid, ec["trailing_stop"]["activation_pct"], rt))

    def test_the_fade_exit_needs_a_real_fade_not_a_lull(self):
        """collapse_min_scans is in ~1s scans. At 5 it meant five seconds of
        fade, which closed 3 of 5 trades at exactly 61s with MFE 0.00% — the
        fade counter was pre-armed during min_hold and fired the instant the
        grace expired."""
        for sid in RANKED:
            n = int(self.cfg["strategies"][sid]["exit"]["collapse_min_scans"])
            self.assertGreaterEqual(n, 30,
                                    "%s collapse_min_scans=%d is a lull, not a "
                                    "verdict" % (sid, n))

    def test_odc_backstop_is_shorter_than_triads(self):
        """ODC rides the opening burst; TRIAD rides a leg for minutes to hours.
        Sharing an inherited time_exit is how the two got conflated."""
        t = self.cfg["strategies"]["triad"]["exit_conditions"]["time_exit"]["holding_seconds"]
        o = self.cfg["strategies"]["odc"]["exit_conditions"]["time_exit"]["holding_seconds"]
        self.assertGreater(t, o)


class TestOrderPlacementIsLegalAndFillFirst(unittest.TestCase):

    def setUp(self):
        self.cfg = load()

    def test_only_instruments_nse_permits_for_stock_options(self):
        """NSE stock options allow LIMIT orders and the Delivery/NRML product
        only. MARKET and MIS are rejected outright, and MIS also means there is
        no broker auto-square-off to fall back on."""
        for sid in RANKED:
            op = self.cfg["strategies"][sid]["instrument_selection"]["order_placement"]
            self.assertEqual(op["order_type"], "LIMIT", sid)
            self.assertEqual(op["product"], "D", sid)

    def test_orders_cross_the_spread_for_an_instant_fill(self):
        for sid in RANKED:
            op = self.cfg["strategies"][sid]["instrument_selection"]["order_placement"]
            self.assertEqual(op["entry_price_source"], "ask", sid)
            self.assertEqual(op["exit_price_source"], "bid", sid)
            self.assertGreater(float(op["entry_slippage_buffer_pct"]), 0, sid)
            self.assertEqual(op["entry_validity"], "IOC", sid)
            self.assertGreaterEqual(int(op["entry_retry_attempts"]), 1, sid)

    def test_modelled_slippage_is_far_smaller_than_the_order_cushion(self):
        """The cushion buys fill certainty and is not money. Conflating the two
        is what made the paper book charge ~2.4% of premium per trade in
        fictional cost."""
        for sid in RANKED:
            op = self.cfg["strategies"][sid]["instrument_selection"]["order_placement"]
            self.assertLess(float(op["paper_slippage_pct"]),
                            float(op["entry_slippage_buffer_pct"]) / 5.0, sid)


class TestExitConditionSanity(unittest.TestCase):
    """Guards the two bugs found from live 2026-07-31 trade data:
    leaderboard_overtake's stop_loss.percentage was +30 (sign typo), so
    _check_stop_loss (pnl_pct <= percentage) fired on virtually the first
    tick of every trade; and nothing gated entries against the strategy's
    own EOD square-off, so positions were entered milliseconds before
    square-off and force-closed for a pure loss with zero runway."""

    ALL_SIDS = ("bootstrap", "leaderboard_overtake", "volume_overtake",
               "nd_threshold", "triad", "odc")

    def setUp(self):
        self.cfg = load()

    def test_enabled_stop_loss_is_negative(self):
        for sid in self.ALL_SIDS:
            sl = self.cfg["strategies"][sid]["exit_conditions"]["stop_loss"]
            if sl.get("enabled"):
                self.assertLess(float(sl["percentage"]), 0,
                                "%s stop_loss.percentage=%s is not negative - "
                                "pnl_pct <= percentage would fire on nearly "
                                "every trade" % (sid, sl["percentage"]))

    def test_enabled_target_is_positive(self):
        for sid in self.ALL_SIDS:
            tg = self.cfg["strategies"][sid]["exit_conditions"]["target"]
            if tg.get("enabled"):
                self.assertGreater(float(tg["percentage"]), 0, sid)

    def test_every_strategy_has_an_eod_entry_cutoff(self):
        for sid in self.ALL_SIDS:
            ec = self.cfg["strategies"][sid]["exit_conditions"]
            eod = ec.get("eod_exit", {})
            if eod.get("enabled", True):
                self.assertGreater(float(eod.get("entry_cutoff_seconds", 0)), 0,
                                   "%s has no entry cutoff before its own "
                                   "square-off" % sid)


class TestFillChain(unittest.TestCase):
    """Order price, modelled fill, and the cost gate must agree."""

    SPREAD = 1.9
    MID = 55.67           # measured median entry premium
    QTY = 535             # ~the measured median ticket of Rs 29,760

    def setUp(self):
        self.cfg = load()
        self.bid = round(self.MID * (1 - self.SPREAD / 200.0), 2)
        self.ask = round(self.MID * (1 + self.SPREAD / 200.0), 2)
        self.opt = {"ltpc": {"ltp": self.MID},
                    "best_bid": {"price": self.bid},
                    "best_ask": {"price": self.ask}}

    def _op(self, sid):
        return self.cfg["strategies"][sid]["instrument_selection"]["order_placement"]

    def test_buy_fills_at_the_ask_and_sells_at_the_bid(self):
        for sid in RANKED:
            op = self._op(sid)
            s = float(op["paper_slippage_pct"]) / 100.0
            buy = _paper_fill_price(op, "BUY", self.bid, self.ask, self.MID, 999.0)
            sell = _paper_fill_price(op, "SELL", self.bid, self.ask, self.MID, 1.0)
            self.assertAlmostEqual(buy, self.ask * (1 + s), delta=0.02, msg=sid)
            self.assertAlmostEqual(sell, self.bid * (1 - s), delta=0.02, msg=sid)

    def test_the_fill_is_never_the_aggressive_limit(self):
        for sid in RANKED:
            op = self._op(sid)
            order = calculate_entry_limit_price(op, self.opt)
            fill = _paper_fill_price(op, "BUY", self.bid, self.ask, self.MID, order)
            self.assertLess(fill, order, sid)

    def test_paper_round_trip_matches_what_the_gate_assumed(self):
        for sid in RANKED:
            op, e = self._op(sid), self.cfg["strategies"][sid]["entry"]
            buy = _paper_fill_price(op, "BUY", self.bid, self.ask, self.MID, 999.0)
            sell = _paper_fill_price(op, "SELL", self.bid, self.ask, self.MID, 1.0)
            charges = calculate_paper_charges(buy, sell, self.QTY)
            booked = (100.0 * (buy - sell) / buy) + (100.0 * charges / (buy * self.QTY))
            assumed = sc.round_trip_cost_pct(self.SPREAD, e["charges_pct"],
                                             e["slippage_pct"])
            self.assertAlmostEqual(booked, assumed, delta=0.6,
                                   msg="%s: paper books %.2f%%, gate assumed %.2f%%"
                                       % (sid, booked, assumed))
            self.assertGreaterEqual(assumed, booked - 0.05,
                                    "%s: the gate must not assume LESS cost than "
                                    "the book charges" % sid)

    def test_configured_charges_pct_matches_the_real_charge_schedule(self):
        for sid in RANKED:
            e = self.cfg["strategies"][sid]["entry"]
            charges = calculate_paper_charges(self.MID, self.MID, self.QTY)
            actual = 100.0 * charges / (self.MID * self.QTY)
            self.assertAlmostEqual(float(e["charges_pct"]), actual, delta=0.10,
                                   msg="%s charges_pct %.2f vs actual %.3f"
                                       % (sid, e["charges_pct"], actual))

    def test_the_noise_floor_is_rejected_and_the_target_move_passes(self):
        """The calibration that decides whether the strategy trades at all."""
        for sid in RANKED:
            e = self.cfg["strategies"][sid]["entry"]
            need = sc.round_trip_cost_pct(self.SPREAD, e["charges_pct"],
                                          e["slippage_pct"]) * e["cost_multiple"]
            noise = sc.expected_option_return_pct(0.5, 0.002, 50.0, 1000.0 * 0.004)
            target = sc.expected_option_return_pct(0.5, 0.002, 50.0, 1000.0 * 0.010)
            self.assertLess(noise, need, "%s: a 0.4%% move should not pass" % sid)
            self.assertGreaterEqual(target, need,
                                    "%s: a 1%% move must pass (%.1f%% vs %.1f%%)"
                                    % (sid, target, need))


class TestChargeSchedule(unittest.TestCase):
    """Rates verified against the user's official Upstox charge table."""

    def test_stt_is_the_2026_rate_not_the_old_one(self):
        """STT was 0.1% then 0.15% from 01-Apr-2026. An earlier version of this
        code used 0.0125%, understating the single largest charge 12x."""
        T = 100000.0
        c = calculate_paper_charges(1.0, 1.0, int(T))
        # brokerage 40 + gst; strip the fixed part, the rest is rate-driven
        variable = c - 40.0 - (40.0 * 0.18)
        expect = T * (0.0015 + 2 * 0.0003553 + 2 * 0.000001 + 0.00003) \
            + (T * 2 * 0.0003553) * 0.18
        self.assertAlmostEqual(variable, expect, delta=1.0)

    def test_round_trip_is_about_forty_basis_points_at_the_median_ticket(self):
        c = calculate_paper_charges(55.67, 55.67, 535)
        self.assertAlmostEqual(100.0 * c / (55.67 * 535), 0.40, delta=0.06)

    def test_small_tickets_cost_proportionally_more(self):
        """The Rs 40 brokerage is fixed, so it dominates a small ticket. Worth
        knowing before sizing down."""
        big = 100.0 * calculate_paper_charges(100.0, 100.0, 500) / 50000.0
        small = 100.0 * calculate_paper_charges(20.0, 20.0, 250) / 5000.0
        self.assertGreater(small, big)

    def test_zero_and_negative_inputs_are_not_fatal(self):
        self.assertEqual(calculate_paper_charges(0, 10, 100), 0.0)
        self.assertEqual(calculate_paper_charges(10, 0, 100), 0.0)
        self.assertEqual(calculate_paper_charges(10, 10, 0), 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
