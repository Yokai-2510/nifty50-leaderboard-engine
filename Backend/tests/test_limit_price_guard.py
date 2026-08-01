"""The fair-value clamp on LIMIT order prices.

Reconstructed from the two worst real fills on record, both of which sold at a
fraction of the instrument's own honest mark because the limit was priced off a
raw best_bid that had gone junk:

  2026-07-30 ULTRACEMCO PE  mark 117.50 -> filled 49.38  (booked -63.67% on a
                            move the mark put at only -13.55%)
  2026-07-28 BEL        CE  mark  21.38 -> filled 12.72  (Rs -25,123)

calculate_exit_limit_price returns the price sent to the broker, so in live
mode this is a real order giving away half the position, not a paper artifact.
"""

import importlib.util
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
_CANDS = [os.path.normpath(os.path.join(_HERE, os.pardir, "modules", "strategy")),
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
    raise ImportError(name)


isel = _load("instrument_selection")

CFG = {
    "entry_price_source": "ask", "entry_slippage_buffer_pct": 1.5,
    "exit_price_source": "bid", "exit_slippage_buffer_pct": 1.0,
    "disable_slippage_when_no_orderbook": False,
    "max_limit_deviation_pct": 10.0,
}


def book(bid, ask, ltp=None):
    return {"ltpc": {"ltp": ltp if ltp is not None else (bid + ask) / 2.0},
            "best_bid": {"price": bid, "quantity": 500},
            "best_ask": {"price": ask, "quantity": 500}}


class TestFairValue(unittest.TestCase):

    def test_mid_when_two_sided(self):
        self.assertAlmostEqual(isel.fair_value(book(99.0, 101.0)), 100.0)

    def test_falls_back_to_ltp_when_one_sided(self):
        self.assertAlmostEqual(isel.fair_value({"ltpc": {"ltp": 55.0},
                                                "best_bid": {"price": 0.0},
                                                "best_ask": {"price": 60.0}}), 55.0)

    def test_falls_back_on_a_crossed_book(self):
        self.assertAlmostEqual(isel.fair_value(book(120.0, 100.0, ltp=110.0)), 110.0)

    def test_zero_when_nothing_is_known(self):
        self.assertEqual(isel.fair_value({}), 0.0)


class TestHealthyBookIsUnchanged(unittest.TestCase):
    """The clamp must not alter normal pricing - crossing the spread for a fast
    fill is still the intent."""

    def test_exit_still_crosses_to_the_bid(self):
        b = book(99.0, 101.0)                       # 2% spread, mid 100
        p = isel.calculate_exit_limit_price(CFG, b)
        self.assertAlmostEqual(p, round(99.0 * 0.99, 2))

    def test_entry_still_crosses_to_the_ask(self):
        b = book(99.0, 101.0)
        p = isel.calculate_entry_limit_price(CFG, b)
        self.assertAlmostEqual(p, round(101.0 * 1.015, 2))

    def test_a_moderately_wide_book_is_untouched(self):
        b = book(96.0, 104.0)                       # 8% spread, mid 100
        p = isel.calculate_exit_limit_price(CFG, b)
        self.assertAlmostEqual(p, round(96.0 * 0.99, 2))
        self.assertGreater(p, 100.0 * 0.90)


class TestJunkBookIsClamped(unittest.TestCase):

    def test_the_ultracemco_fill_is_prevented(self):
        """mark 117.50, bid 49.88: the real order went out at 48.91."""
        b = book(49.88, 185.12)                     # mid = 117.50
        p = isel.calculate_exit_limit_price(CFG, b)
        self.assertAlmostEqual(p, round(117.50 * 0.90, 2))
        self.assertGreater(p, 100.0,
                           "must not price anywhere near the junk bid")

    def test_the_bel_fill_is_prevented(self):
        b = book(12.85, 29.91)                      # mid = 21.38
        p = isel.calculate_exit_limit_price(CFG, b)
        self.assertAlmostEqual(p, round(21.38 * 0.90, 2))

    def test_entry_is_clamped_symmetrically(self):
        """The same exposure in reverse: a junk ask means buying at a huge
        premium."""
        b = book(49.88, 185.12)
        p = isel.calculate_entry_limit_price(CFG, b)
        self.assertAlmostEqual(p, round(117.50 * 1.10, 2))
        self.assertLess(p, 150.0)

    def test_clamped_exit_never_exceeds_fair_value(self):
        b = book(49.88, 185.12)
        p = isel.calculate_exit_limit_price(CFG, b)
        self.assertLessEqual(p, isel.fair_value(b))

    def test_clamped_entry_is_never_below_fair_value(self):
        b = book(49.88, 185.12)
        p = isel.calculate_entry_limit_price(CFG, b)
        self.assertGreaterEqual(p, isel.fair_value(b))


class TestClampIsConfigurable(unittest.TestCase):

    def test_zero_disables_it(self):
        cfg = dict(CFG, max_limit_deviation_pct=0)
        b = book(49.88, 185.12)
        self.assertAlmostEqual(isel.calculate_exit_limit_price(cfg, b),
                               round(49.88 * 0.99, 2))

    def test_tighter_setting_binds_sooner(self):
        cfg = dict(CFG, max_limit_deviation_pct=2.0)
        b = book(96.0, 104.0)                       # mid 100, bid-1% = 95.04
        self.assertAlmostEqual(isel.calculate_exit_limit_price(cfg, b),
                               round(100.0 * 0.98, 2))

    def test_missing_key_still_guards(self):
        """A config predating the guard must not be the one left unprotected."""
        cfg = {k: v for k, v in CFG.items() if k != "max_limit_deviation_pct"}
        b = book(49.88, 185.12)
        p = isel.calculate_exit_limit_price(cfg, b)
        self.assertGreater(p, 100.0)


class TestDegenerateBooks(unittest.TestCase):

    def test_no_book_uses_ltp_untouched(self):
        cfg = dict(CFG, disable_slippage_when_no_orderbook=True)
        opt = {"ltpc": {"ltp": 50.0}, "best_bid": {"price": 0.0},
               "best_ask": {"price": 0.0}}
        self.assertAlmostEqual(isel.calculate_exit_limit_price(cfg, opt), 50.0)
        self.assertAlmostEqual(isel.calculate_entry_limit_price(cfg, opt), 50.0)

    def test_one_sided_book_clamps_against_ltp(self):
        opt = {"ltpc": {"ltp": 100.0}, "best_bid": {"price": 40.0},
               "best_ask": {"price": 0.0}}
        p = isel.calculate_exit_limit_price(CFG, opt)
        self.assertAlmostEqual(p, round(100.0 * 0.90, 2))

    def test_never_returns_a_negative_or_zero_price(self):
        for b in (book(0.05, 9.95), book(49.88, 185.12), book(99.0, 101.0)):
            self.assertGreater(isel.calculate_exit_limit_price(CFG, b), 0)
            self.assertGreater(isel.calculate_entry_limit_price(CFG, b), 0)


class TestPaperMarketability(unittest.TestCase):
    """A paper fill must respect the limit that was actually sent. With the
    clamp in place a junk book yields a limit the book cannot meet; in live
    that order rests unfilled, so paper must not book a fill live would never
    get - otherwise paper P&L stays pessimistic in exactly the conditions the
    clamp exists to handle."""

    def setUp(self):
        from strategy.order_management import _paper_fill_price
        self.f = _paper_fill_price
        self.cfg = dict(CFG, paper_slippage_pct=0.05)

    def test_healthy_book_fills_both_ways(self):
        bk = book(99.0, 101.0)
        e = isel.calculate_entry_limit_price(self.cfg, bk)
        x = isel.calculate_exit_limit_price(self.cfg, bk)
        self.assertIsNotNone(self.f(self.cfg, "BUY", 99.0, 101.0, 100.0, e))
        self.assertIsNotNone(self.f(self.cfg, "SELL", 99.0, 101.0, 100.0, x))

    def test_junk_book_sell_does_not_fill(self):
        bk = book(49.88, 185.12)
        lim = isel.calculate_exit_limit_price(self.cfg, bk)
        self.assertIsNone(
            self.f(self.cfg, "SELL", 49.88, 185.12, 117.5, lim),
            "a sell limit of %.2f cannot fill against a bid of 49.88" % lim)

    def test_junk_book_buy_does_not_fill(self):
        bk = book(49.88, 185.12)
        lim = isel.calculate_entry_limit_price(self.cfg, bk)
        self.assertIsNone(self.f(self.cfg, "BUY", 49.88, 185.12, 117.5, lim))

    def test_never_pays_through_our_own_limit(self):
        self.assertLessEqual(self.f(self.cfg, "BUY", 99.0, 101.0, 100.0, 101.0),
                             101.0)
        self.assertGreaterEqual(self.f(self.cfg, "SELL", 99.0, 101.0, 100.0, 99.0),
                                99.0)

    def test_one_sided_book_keeps_the_old_fallback(self):
        # Marketability is not assessable without two sides; the
        # closed-market/testing path must still behave as before.
        self.assertIsNotNone(self.f(self.cfg, "BUY", 0, 0, 49.5, 60.0))
        self.assertAlmostEqual(self.f(self.cfg, "BUY", 0, 0, 0, 12.34), 12.34)

    def test_eod_squareoff_can_always_get_flat(self):
        """Delivery-product options have no broker auto-square-off, so an
        unfilled EOD exit carries the position overnight. At square-off being
        flat outranks price, so the clamp is disabled for that trigger."""
        eod_cfg = dict(self.cfg, max_limit_deviation_pct=0)
        bk = book(49.88, 185.12)
        lim = isel.calculate_exit_limit_price(eod_cfg, bk)
        self.assertAlmostEqual(lim, round(49.88 * 0.99, 2))
        self.assertIsNotNone(self.f(eod_cfg, "SELL", 49.88, 185.12, 117.5, lim))


if __name__ == "__main__":
    unittest.main(verbosity=2)
