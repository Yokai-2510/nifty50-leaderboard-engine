"""The option leg shape the live feed actually produces.

Every other test in this suite builds its own flat leg dicts, which is exactly
how "delta": null went unnoticed until it was observed in a live screener four
minutes after the open. The feed nests greeks under "greeks" and keeps `iv`
top-level, so a flat fixture agrees with the code while disagreeing with
reality.

The shape below is copied from the template in
data_management/instruments_manager.py and the writes in
data_management/websocket_data.py. If the feed shape changes, this fails.
"""

import importlib.util
import os
import sys
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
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
    raise ImportError(name)


sc = _load("scoring")
tr = _load("triad_v6")
od = _load("odc_v4")

CFG = {}


def feed_leg(strike, ltp, delta=0.5, gamma=0.002, iv=0.26, greeks=True):
    """A leg exactly as data_management writes it into state["market_data"]."""
    leg = {
        "strike": strike, "expiry": "2026-08-25", "lot_size": 400,
        "instrument_key": "NSE_FO|52787", "trading_symbol": "TEST",
        "ltpc": {"ltp": ltp, "ltt": "1785383375000", "ltq": "1", "cp": ltp},
        "best_bid": {"price": round(ltp * 0.995, 2), "quantity": 400},
        "best_ask": {"price": round(ltp * 1.005, 2), "quantity": 800},
        "ohlc": {"daily": {}, "interval_1min": {}},
        # iv is TOP-LEVEL and is a FRACTION (0.26 = 26%), not a percent.
        "atp": ltp, "vtt": "", "oi": 197900, "iv": iv, "tbq": 0, "tsq": 0,
    }
    # greeks are NESTED. Absent optionGreeks in the feed leaves them at 0.0.
    leg["greeks"] = ({"delta": delta, "theta": -1.2, "gamma": gamma,
                      "vega": 3.4, "rho": 0.1} if greeks
                     else {"delta": 0.0, "theta": 0.0, "gamma": 0.0,
                           "vega": 0.0, "rho": 0.0})
    return leg


def sides(spot=1183.9, step=20.0, **kw):
    out = {"CE": {}, "PE": {}}
    atm = round(spot / step) * step
    for k in range(-2, 3):
        strike = atm + k * step
        for side in ("CE", "PE"):
            intrinsic = max(0.0, (spot - strike) if side == "CE" else (strike - spot))
            out[side][strike] = feed_leg(strike, round(intrinsic + 0.05 * spot, 2), **kw)
    return out


class TestGreeksAreReadFromTheFeedShape(unittest.TestCase):

    def test_triad_reads_nested_delta_and_gamma(self):
        legs = tr._nearest_strikes(sides(), 1183.9, 2)
        self.assertTrue(legs["CE"])
        for l in legs["CE"]:
            self.assertIsNotNone(l["delta"], "delta is None — the bug that "
                                             "halted all trading")
            self.assertIsNotNone(l["gamma"])
            self.assertEqual(l["delta"], 0.5)
            self.assertEqual(l["gamma"], 0.002)

    def test_odc_reads_nested_delta_and_gamma(self):
        legs = od.nearest_strikes(sides(), 1183.9, 2)
        self.assertTrue(legs["CE"])
        for l in legs["CE"]:
            self.assertIsNotNone(l["delta"])
            self.assertIsNotNone(l["gamma"])

    def test_iv_is_still_read_from_the_top_level(self):
        for legs in (tr._nearest_strikes(sides(), 1183.9, 1),
                     od.nearest_strikes(sides(), 1183.9, 1)):
            for l in legs["CE"]:
                self.assertEqual(l["iv"], 0.26)

    def test_a_flat_leg_still_works(self):
        """Older/other callers may pass a flat shape; both must resolve."""
        flat = {"strike": 1180.0, "ltpc": {"ltp": 60.0},
                "best_bid": {"price": 59.7}, "best_ask": {"price": 60.3},
                "delta": 0.42, "gamma": 0.004, "iv": 0.3, "oi": 100}
        legs = od.nearest_strikes({"CE": {1180.0: flat}, "PE": {}}, 1180.0, 0)
        self.assertEqual(legs["CE"][0]["delta"], 0.42)
        self.assertEqual(legs["CE"][0]["gamma"], 0.004)


class TestTheGateWorksOnRealFeedLegs(unittest.TestCase):
    """The end-to-end consequence: with the wrong path, cost_ok returned
    NO_LIQUID_STRIKE for every strike in the universe, every scan."""

    def _row(self, mod, **kw):
        spot = 1183.9
        legs = (mod._nearest_strikes if mod is tr else mod.nearest_strikes)(
            sides(spot, **kw), spot, 2)
        row = {"spot": spot, "dir": 1, "ce": legs["CE"], "pe": legs["PE"]}
        if mod is tr:
            row.update({"atr_leg": 0.6, "leg_origin": spot * 0.98,
                        "leg_extreme": spot})
        else:
            row.update({"or_width_pct": 0.8, "escape": 1.5})
        return row

    def test_triad_gate_passes_with_feed_greeks(self):
        ok, why, pick = tr.cost_ok(self._row(tr), CFG)
        self.assertTrue(ok, why)
        self.assertIsNotNone(pick)
        self.assertFalse(pick.get("delta_estimated"))

    def test_odc_gate_passes_with_feed_greeks(self):
        ok, why, pick = od.cost_ok(self._row(od), CFG)
        self.assertTrue(ok, why)
        self.assertFalse(pick.get("delta_estimated"))


class TestMissingGreeksDegradeRatherThanHalt(unittest.TestCase):
    """One absent field must not silently stop the strategy for a session."""

    def _row(self, mod):
        spot = 1183.9
        legs = (mod._nearest_strikes if mod is tr else mod.nearest_strikes)(
            sides(spot, greeks=False), spot, 2)
        row = {"spot": spot, "dir": 1, "ce": legs["CE"], "pe": legs["PE"]}
        if mod is tr:
            row.update({"atr_leg": 0.6, "leg_origin": spot * 0.98,
                        "leg_extreme": spot})
        else:
            row.update({"or_width_pct": 0.8, "escape": 1.5})
        return row

    def test_triad_still_selects_a_strike(self):
        ok, why, pick = tr.cost_ok(self._row(tr), CFG)
        self.assertTrue(ok, "a feed without greeks halted the strategy: %s" % why)
        self.assertTrue(pick["delta_estimated"])

    def test_odc_still_selects_a_strike(self):
        ok, why, pick = od.cost_ok(self._row(od), CFG)
        self.assertTrue(ok, "a feed without greeks halted the strategy: %s" % why)
        self.assertTrue(pick["delta_estimated"])

    def test_the_estimate_is_flagged_so_it_is_never_invisible(self):
        _, _, pick = tr.cost_ok(self._row(tr), CFG)
        self.assertIn("delta_estimated", pick)


class TestEstimateDelta(unittest.TestCase):

    def test_atm_is_a_half(self):
        self.assertAlmostEqual(sc.estimate_delta(1000.0, 1000.0, "CE"), 0.5)
        self.assertAlmostEqual(sc.estimate_delta(1000.0, 1000.0, "PE"), 0.5)

    def test_itm_call_is_above_a_half(self):
        self.assertGreater(sc.estimate_delta(1000.0, 960.0, "CE"), 0.5)

    def test_otm_call_is_below_a_half(self):
        self.assertLess(sc.estimate_delta(1000.0, 1040.0, "CE"), 0.5)

    def test_puts_mirror_calls(self):
        # a strike above spot is ITM for a put
        self.assertGreater(sc.estimate_delta(1000.0, 1040.0, "PE"), 0.5)
        self.assertLess(sc.estimate_delta(1000.0, 960.0, "PE"), 0.5)

    def test_bounded_away_from_zero_and_one(self):
        self.assertGreaterEqual(sc.estimate_delta(1000.0, 100.0, "CE"), 0.05)
        self.assertLessEqual(sc.estimate_delta(1000.0, 100.0, "CE"), 0.95)
        self.assertGreaterEqual(sc.estimate_delta(1000.0, 9000.0, "CE"), 0.05)

    def test_monotonic_in_strike(self):
        ds = [sc.estimate_delta(1000.0, k, "CE") for k in (940, 970, 1000, 1030, 1060)]
        self.assertEqual(ds, sorted(ds, reverse=True))

    def test_unusable_inputs_are_unknown(self):
        self.assertIsNone(sc.estimate_delta(0, 1000.0, "CE"))
        self.assertIsNone(sc.estimate_delta(1000.0, 0, "CE"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
