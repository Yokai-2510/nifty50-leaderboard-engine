"""Invariants on the live config and the order/fill chain.

Deliberately scoped to EXECUTION, not to any strategy's signal parameters. The
live strategies have version-specific tunables in their own blocks; assertions about a particular generation's knobs belong with
that generation (see tests/experimental/). What is asserted here holds no matter
which strategy version is wired in.

Each guard exists because its absence cost real money:

  * leaderboard_overtake shipped stop_loss = +10. `pnl_pct <= percentage` is
    then true on the first evaluated tick, so 70+ trades closed instantly at a
    pure round-trip spread loss.
  * Nothing gated entries against a strategy's own square-off, so 15 positions
    opened at 15:28:00.1xx and were force-closed ~100ms later.
  * Limit prices were the raw top of book with no reference to fair value, so
    a junk bid sold a position at 42% of its mark (ULTRACEMCO, -63.67% booked
    on a -13.55% move).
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

from strategy import strategy_registry as registry                    # noqa: E402
from strategy.strategy_utils import calculate_paper_charges           # noqa: E402
from strategy.order_management import _paper_fill_price               # noqa: E402
from strategy.instrument_selection import (                           # noqa: E402
    calculate_entry_limit_price, calculate_exit_limit_price)

CFG_PATH = os.path.join(BACKEND, "source", "strategy_configs.json")


def load():
    with io.open(CFG_PATH, encoding="utf-8") as f:
        return json.load(f)


def config_sids(cfg):
    # Every block on disk, including retired ones (volume_overtake). A retired
    # block is still re-enablable from the UI, so its execution guards matter.
    return sorted(cfg.get("strategies", {}))


def seeded_sids(cfg):
    # Only strategies the registry still declares — _seed_block raises for a
    # retired id because it is absent from STRATEGY_META.
    return [s for s in registry.STRATEGY_IDS if s in cfg.get("strategies", {})]


class TestLiveConfigMatchesTheRegistry(unittest.TestCase):
    """_seed_block only FILLS missing keys and load_configs writes the merge
    back, so a key the registry no longer declares survives on disk forever.
    Structure is checked, not values: percentages are meant to be tuned live."""

    def setUp(self):
        self.cfg = load()

    def test_entry_and_exit_key_sets_match_the_registry(self):
        for sid in ("triad", "odc"):
            seed = registry._seed_block(sid, self.cfg)
            live = self.cfg["strategies"][sid]
            for section in ("entry", "exit"):
                expected = set(seed.get(section, {}))
                if (sid, section) == ("odc", "entry"):
                    # v5 consumes two settings beyond the base registry schema.
                    # Require both settings and their docs. Other drift still fails.
                    expected.update({"require_real_open", "max_option_spread_pct",
                                     "_doc_g0", "_doc_g4"})
                    self.assertIsInstance(live[section]["require_real_open"], bool)
                    spread = live[section]["max_option_spread_pct"]
                    if spread is not None:
                        self.assertGreater(spread, 0)
                self.assertEqual(set(live.get(section, {})), expected,
                                 "%s.%s drifted from the registry" % (sid, section))

    def test_every_expected_exit_condition_section_exists(self):
        for sid in seeded_sids(self.cfg):
            seed = registry._seed_block(sid, self.cfg).get("exit_conditions") or {}
            live = self.cfg["strategies"][sid]["exit_conditions"]
            for k in seed:
                self.assertIn(k, live, "%s exit_conditions missing %r" % (sid, k))


class TestExitConditionSanity(unittest.TestCase):

    def setUp(self):
        self.cfg = load()

    def test_enabled_stop_loss_is_negative(self):
        """`pnl_pct <= percentage` — a positive stop fires on nearly every
        tick. leaderboard_overtake shipped +10 and lost 70+ trades to it."""
        for sid in config_sids(self.cfg):
            sl = self.cfg["strategies"][sid]["exit_conditions"]["stop_loss"]
            if sl.get("enabled"):
                self.assertLess(float(sl["percentage"]), 0,
                                "%s stop_loss=%s is not negative"
                                % (sid, sl["percentage"]))

    def test_enabled_target_is_positive(self):
        for sid in config_sids(self.cfg):
            tg = self.cfg["strategies"][sid]["exit_conditions"]["target"]
            if tg.get("enabled"):
                self.assertGreater(float(tg["percentage"]), 0, sid)

    def test_every_strategy_has_an_eod_entry_cutoff(self):
        for sid in config_sids(self.cfg):
            eod = self.cfg["strategies"][sid]["exit_conditions"].get("eod_exit", {})
            if eod.get("enabled", True):
                self.assertGreater(float(eod.get("entry_cutoff_seconds", 0)), 0,
                                   "%s can open a position moments before its "
                                   "own square-off" % sid)

    def test_trail_arms_above_a_realistic_round_trip(self):
        """A trail arming below the cost of getting in and out books a loss as
        a 'trailing stop win'. ~2.5% is the measured round trip."""
        for sid in config_sids(self.cfg):
            ts = self.cfg["strategies"][sid]["exit_conditions"].get("trailing_stop", {})
            if ts.get("enabled"):
                self.assertGreater(float(ts["activation_pct"]), 2.5,
                                   "%s trail arms at %s%%" % (sid, ts["activation_pct"]))


class TestOrderPlacementIsLegalAndGuarded(unittest.TestCase):

    def setUp(self):
        self.cfg = load()

    def _op(self, sid):
        return self.cfg["strategies"][sid]["instrument_selection"]["order_placement"]

    def test_only_what_nse_permits_for_stock_options(self):
        """LIMIT and the Delivery/NRML product only. MARKET and MIS are
        rejected outright, and MIS would also mean no broker auto-square-off."""
        for sid in config_sids(self.cfg):
            self.assertEqual(self._op(sid)["order_type"], "LIMIT", sid)
            self.assertEqual(self._op(sid)["product"], "D", sid)

    def test_orders_cross_the_spread_for_an_instant_fill(self):
        for sid in config_sids(self.cfg):
            op = self._op(sid)
            self.assertEqual(op["entry_price_source"], "ask", sid)
            self.assertEqual(op["exit_price_source"], "bid", sid)
            self.assertGreater(float(op["entry_slippage_buffer_pct"]), 0, sid)
            self.assertEqual(op["entry_validity"], "IOC", sid)

    def test_every_strategy_has_the_fair_value_clamp(self):
        for sid in config_sids(self.cfg):
            self.assertGreater(float(self._op(sid).get("max_limit_deviation_pct", 0)), 0,
                               "%s can price an order at a giveaway" % sid)

    def test_modelled_slippage_is_far_below_the_order_cushion(self):
        """The cushion buys fill certainty and is not money. Conflating them
        made the paper book charge ~2.4% of premium per trade in fiction."""
        for sid in config_sids(self.cfg):
            op = self._op(sid)
            self.assertLess(float(op["paper_slippage_pct"]),
                            float(op["entry_slippage_buffer_pct"]) / 5.0, sid)


class TestFillChain(unittest.TestCase):
    """Order price, modelled fill and realised cost must agree."""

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
        for sid in config_sids(self.cfg):
            op = self._op(sid)
            s = float(op["paper_slippage_pct"]) / 100.0
            e = calculate_entry_limit_price(op, self.opt)
            x = calculate_exit_limit_price(op, self.opt)
            buy = _paper_fill_price(op, "BUY", self.bid, self.ask, self.MID, e)
            sell = _paper_fill_price(op, "SELL", self.bid, self.ask, self.MID, x)
            self.assertAlmostEqual(buy, self.ask * (1 + s), delta=0.02, msg=sid)
            self.assertAlmostEqual(sell, self.bid * (1 - s), delta=0.02, msg=sid)

    def test_the_fill_is_never_the_aggressive_limit(self):
        for sid in config_sids(self.cfg):
            op = self._op(sid)
            order = calculate_entry_limit_price(op, self.opt)
            fill = _paper_fill_price(op, "BUY", self.bid, self.ask, self.MID, order)
            self.assertLess(fill, order, sid)

    def test_round_trip_is_the_spread_plus_charges_not_the_cushion(self):
        for sid in config_sids(self.cfg):
            op = self._op(sid)
            e = calculate_entry_limit_price(op, self.opt)
            x = calculate_exit_limit_price(op, self.opt)
            buy = _paper_fill_price(op, "BUY", self.bid, self.ask, self.MID, e)
            sell = _paper_fill_price(op, "SELL", self.bid, self.ask, self.MID, x)
            charges = calculate_paper_charges(buy, sell, self.QTY)
            booked = (100.0 * (buy - sell) / buy) + (100.0 * charges / (buy * self.QTY))
            self.assertLess(booked, self.SPREAD + 1.0,
                            "%s books %.2f%% on a %.1f%% spread" % (sid, booked, self.SPREAD))


class TestChargeSchedule(unittest.TestCase):
    """Rates verified against the user's official Upstox charge table."""

    def test_stt_is_the_2026_rate_not_the_old_one(self):
        """STT is 0.15% sell-side from 01-Apr-2026. An earlier version used
        0.0125%, understating the single largest charge 12x."""
        T = 100000.0
        c = calculate_paper_charges(1.0, 1.0, int(T))
        variable = c - 40.0 - (40.0 * 0.18)
        expect = T * (0.0015 + 2 * 0.0003553 + 2 * 0.000001 + 0.00003) \
            + (T * 2 * 0.0003553) * 0.18
        self.assertAlmostEqual(variable, expect, delta=1.0)

    def test_round_trip_is_about_forty_basis_points_at_the_median_ticket(self):
        c = calculate_paper_charges(55.67, 55.67, 535)
        self.assertAlmostEqual(100.0 * c / (55.67 * 535), 0.40, delta=0.06)

    def test_small_tickets_cost_proportionally_more(self):
        big = 100.0 * calculate_paper_charges(100.0, 100.0, 500) / 50000.0
        small = 100.0 * calculate_paper_charges(20.0, 20.0, 250) / 5000.0
        self.assertGreater(small, big)

    def test_zero_and_negative_inputs_are_not_fatal(self):
        self.assertEqual(calculate_paper_charges(0, 10, 100), 0.0)
        self.assertEqual(calculate_paper_charges(10, 0, 100), 0.0)
        self.assertEqual(calculate_paper_charges(10, 10, 0), 0.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)
