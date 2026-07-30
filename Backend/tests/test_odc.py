"""Unit tests for ODC — Opening Drive Capture.

ODC gets one window per day. A fault at the open costs the whole session with
no opportunity to recover it, and the failure is silent: no trades looks
identical to no opportunities. These tests pin the range mechanics, the
participation baseline, and every reason an entry can be withheld.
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
    raise ImportError("cannot locate %s.py in %s" % (name, _CANDS))


sc = _load("scoring")
od = _load("odc")

CFG = {}
OR_S = od.DEFAULTS["or_seconds"]


def fresh_or():
    return {"hi": None, "lo": None, "frozen": False, "vol_open": None,
            "vol_last": None, "vol_secs": 0.0, "base_rate": None}


class TestOpeningRange(unittest.TestCase):

    def test_tracks_high_and_low_while_forming(self):
        o = fresh_or()
        for s, t in ((100.0, 1), (103.0, 2), (99.0, 3), (101.0, 4)):
            od.update_or(o, s, 1000.0 * t, t, OR_S)
        self.assertEqual(o["hi"], 103.0)
        self.assertEqual(o["lo"], 99.0)
        self.assertFalse(o["frozen"])

    def test_freezes_at_the_boundary(self):
        o = fresh_or()
        od.update_or(o, 100.0, 1000.0, OR_S - 1, OR_S)
        self.assertFalse(o["frozen"])
        od.update_or(o, 105.0, 2000.0, OR_S, OR_S)
        self.assertTrue(o["frozen"])

    def test_frozen_range_stops_expanding(self):
        """Once frozen the range is a fixed reference. If it kept expanding,
        every new high would redefine the level being broken and a breakout
        could never be detected."""
        o = fresh_or()
        od.update_or(o, 100.0, 1000.0, 1, OR_S)
        od.update_or(o, 102.0, 2000.0, OR_S, OR_S)
        hi = o["hi"]
        od.update_or(o, 120.0, 9000.0, OR_S + 30, OR_S)
        self.assertEqual(o["hi"], hi)

    def test_volume_baseline_is_a_rate_over_the_range(self):
        o = fresh_or()
        for t in range(1, 11):
            od.update_or(o, 100.0, 1000.0 + t * 500.0, t, 10.0)
        # 10 samples x 1s, volume grew 500/s from the first sample
        self.assertIsNotNone(o["base_rate"])
        self.assertAlmostEqual(o["base_rate"], 450.0, places=0)

    def test_counter_reset_rebases_instead_of_going_negative(self):
        o = fresh_or()
        od.update_or(o, 100.0, 9000.0, 1, 5.0)
        od.update_or(o, 100.0, 100.0, 2, 5.0)       # feed reset
        od.update_or(o, 100.0, 600.0, 5.0, 5.0)
        self.assertTrue(o["base_rate"] is None or o["base_rate"] > 0)

    def test_zero_price_ignored(self):
        o = fresh_or()
        od.update_or(o, 0.0, 1000.0, 1, OR_S)
        self.assertIsNone(o["hi"])


class TestOrMetrics(unittest.TestCase):

    def test_escape_is_zero_at_the_midpoint(self):
        m = od.or_metrics({"hi": 102.0, "lo": 98.0}, 100.0)
        self.assertAlmostEqual(m["escape"], 0.0)
        self.assertAlmostEqual(m["mid"], 100.0)
        self.assertAlmostEqual(m["width"], 4.0)

    def test_escape_is_one_half_at_the_edge(self):
        m = od.or_metrics({"hi": 102.0, "lo": 98.0}, 102.0)
        self.assertAlmostEqual(m["escape"], 0.5)

    def test_escape_scales_beyond_the_range(self):
        m = od.or_metrics({"hi": 102.0, "lo": 98.0}, 106.0)
        self.assertAlmostEqual(m["escape"], 1.5)

    def test_negative_escape_below_the_range(self):
        m = od.or_metrics({"hi": 102.0, "lo": 98.0}, 94.0)
        self.assertAlmostEqual(m["escape"], -1.5)

    def test_width_pct_is_relative_to_spot(self):
        m = od.or_metrics({"hi": 101.0, "lo": 99.0}, 100.0)
        self.assertAlmostEqual(m["width_pct"], 2.0)

    def test_unformed_range_is_unknown(self):
        m = od.or_metrics({"hi": None, "lo": None}, 100.0)
        self.assertIsNone(m["escape"])

    def test_zero_width_range_does_not_divide_by_zero(self):
        m = od.or_metrics({"hi": 100.0, "lo": 100.0}, 100.0)
        self.assertIsNone(m["escape"])


class TestBreakDirection(unittest.TestCase):

    def _o(self, frozen=True):
        return {"hi": 102.0, "lo": 98.0, "frozen": frozen}

    def test_no_break_inside_the_range(self):
        self.assertEqual(od.break_direction(self._o(), 100.0, 0.05), 0)

    def test_upward_break(self):
        self.assertEqual(od.break_direction(self._o(), 103.0, 0.05), 1)

    def test_downward_break(self):
        self.assertEqual(od.break_direction(self._o(), 97.0, 0.05), -1)

    def test_buffer_rejects_a_touch(self):
        self.assertEqual(od.break_direction(self._o(), 102.01, 0.05), 0)

    def test_unfrozen_range_never_breaks(self):
        """While the range is still forming, every new extreme IS the range, so
        a breakout is not yet a defined event."""
        self.assertEqual(od.break_direction(self._o(frozen=False), 110.0, 0.05), 0)


class TestVeto(unittest.TestCase):

    def test_absent_option_data_does_not_veto(self):
        """Opening books are frequently unquoted for the first seconds.
        Vetoing on absence would reject exactly the fastest movers."""
        self.assertEqual(od.direction_veto(None, None, CFG), "")

    def test_neutral_does_not_veto(self):
        self.assertEqual(od.direction_veto(0.5, 0.5, CFG), "")

    def test_contradicting_book_vetoes(self):
        self.assertEqual(od.direction_veto(0.02, 0.9, CFG), "BOOK_CONTRADICTS")

    def test_contradicting_options_veto(self):
        self.assertEqual(od.direction_veto(0.9, 0.02, CFG), "OPTIONS_CONTRADICT")


class TestVolRepricing(unittest.TestCase):

    def test_both_sides_up_is_repricing(self):
        self.assertTrue(od.vol_repricing(12.0, 9.0))

    def test_one_side_up_is_direction(self):
        self.assertFalse(od.vol_repricing(12.0, -4.0))

    def test_small_moves_on_both_sides_are_not_repricing(self):
        self.assertFalse(od.vol_repricing(1.0, 1.0))

    def test_unknown_is_not_repricing(self):
        self.assertFalse(od.vol_repricing(None, 9.0))


class TestEntryReasons(unittest.TestCase):
    """Each gate tested in isolation. Through the full scan several gates fire
    at once, so a fixture cannot prove that any single one is load-bearing."""

    def _ok_row(self):
        """A row that passes everything, so exactly one thing can be broken."""
        return {"d_break": 1, "part": 2.0, "eff_pct": 0.95, "rank": 1,
                "score_pct": 0.99, "veto": ""}

    def _ssos(self):
        return (od.DEFAULTS["or_seconds"] + od.DEFAULTS["entry_window_seconds"]) / 2

    def test_the_control_row_passes(self):
        self.assertEqual(od.entry_reasons(self._ok_row(), CFG, self._ssos()), [])

    def test_range_still_forming(self):
        self.assertIn("RANGE_FORMING",
                      od.entry_reasons(self._ok_row(), CFG, 1.0))

    def test_window_closed(self):
        s = od.DEFAULTS["entry_window_seconds"] + 1
        self.assertIn("WINDOW_CLOSED",
                      od.entry_reasons(self._ok_row(), CFG, s))

    def test_no_break(self):
        r = self._ok_row(); r["d_break"] = 0
        self.assertEqual(od.entry_reasons(r, CFG, self._ssos()), ["NO_BREAK"])

    def test_participation_below_threshold(self):
        r = self._ok_row(); r["part"] = 1.0
        self.assertEqual(od.entry_reasons(r, CFG, self._ssos()), ["PARTICIPATION"])

    def test_participation_unknown_does_not_qualify(self):
        """No baseline yet means the break is unproven, not proven."""
        r = self._ok_row(); r["part"] = None
        self.assertEqual(od.entry_reasons(r, CFG, self._ssos()), ["PARTICIPATION"])

    def test_efficiency_below_field_threshold(self):
        r = self._ok_row(); r["eff_pct"] = 0.4
        self.assertEqual(od.entry_reasons(r, CFG, self._ssos()), ["EFFICIENCY"])

    def test_efficiency_unknown_does_not_qualify(self):
        r = self._ok_row(); r["eff_pct"] = None
        self.assertEqual(od.entry_reasons(r, CFG, self._ssos()), ["EFFICIENCY"])

    def test_rank_outside_top_k(self):
        r = self._ok_row(); r["rank"] = od.DEFAULTS["top_k"] + 1
        self.assertEqual(od.entry_reasons(r, CFG, self._ssos()), ["RANK"])

    def test_rank_at_the_cap_is_allowed(self):
        r = self._ok_row(); r["rank"] = od.DEFAULTS["top_k"]
        self.assertEqual(od.entry_reasons(r, CFG, self._ssos()), [])

    def test_score_below_floor(self):
        r = self._ok_row(); r["score_pct"] = 0.80
        self.assertEqual(od.entry_reasons(r, CFG, self._ssos()), ["SCORE"])

    def test_veto_is_propagated(self):
        r = self._ok_row(); r["veto"] = "BOOK_CONTRADICTS"
        self.assertEqual(od.entry_reasons(r, CFG, self._ssos()),
                         ["BOOK_CONTRADICTS"])

    def test_already_entered(self):
        self.assertEqual(od.entry_reasons(self._ok_row(), CFG, self._ssos(), True),
                         ["ALREADY_ENTERED"])

    def test_all_failures_are_reported_not_just_the_first(self):
        r = {"d_break": 0, "part": None, "eff_pct": None, "rank": 9,
             "score_pct": 0.1, "veto": "OPTIONS_CONTRADICT"}
        got = od.entry_reasons(r, CFG, 1.0, True)
        for expect in ("RANGE_FORMING", "NO_BREAK", "PARTICIPATION",
                       "EFFICIENCY", "RANK", "SCORE", "OPTIONS_CONTRADICT",
                       "ALREADY_ENTERED"):
            self.assertIn(expect, got)

    def test_thresholds_are_configurable(self):
        r = self._ok_row(); r["part"] = 1.0
        self.assertEqual(od.entry_reasons(r, {"min_participation": 0.5},
                                          self._ssos()), [])


class TestCostGate(unittest.TestCase):

    def _row(self, prem=50.0, bid=49.5, ask=50.5, width_pct=1.0, esc=1.0):
        leg = {"strike": 1000.0, "ltp": prem, "bid_price": bid,
               "ask_price": ask, "bid_qty": 500, "ask_qty": 500,
               "delta": 0.5, "gamma": 0.002, "iv": 25.0}
        return {"spot": 1000.0, "dir": 1, "or_width_pct": width_pct,
                "escape": esc, "ce": [leg], "pe": [dict(leg)]}

    def test_target_move_uses_the_range_width(self):
        # max(1.5 x 1.0, 0.5 x (1.0 x 1.0), 0.5) = 1.5% of 1000
        self.assertAlmostEqual(od.target_move(self._row(), CFG), 15.0, places=6)

    def test_target_move_uses_the_escape_when_it_is_larger(self):
        # escape 6.0 x width 1.0% = 6.0% travelled; 0.5 x 6.0 = 3.0%
        m = od.target_move(self._row(esc=6.0), CFG)
        self.assertAlmostEqual(m, 30.0, places=6)

    def test_target_move_has_a_floor(self):
        m = od.target_move(self._row(width_pct=0.05, esc=0.05), CFG)
        self.assertAlmostEqual(m, 5.0, places=6)     # 0.5% of 1000

    def test_a_tight_liquid_atm_passes(self):
        ok, why, best = od.cost_ok(self._row(), CFG)
        self.assertTrue(ok, why)
        self.assertIsNotNone(best)

    def test_a_brutal_spread_is_rejected(self):
        """Opening books can quote 80% wide. A round trip pays the spread
        twice, so such a strike loses most of the premium at entry regardless
        of how good the signal is."""
        ok, why, best = od.cost_ok(self._row(bid=12.0, ask=90.0), CFG)
        self.assertFalse(ok)
        self.assertIn("NO_LIQUID_STRIKE", why)

    def test_a_tiny_range_cannot_pay_for_a_wide_book(self):
        row = self._row(prem=50.0, bid=48.0, ask=52.0, width_pct=0.05, esc=0.1)
        ok, why, _ = od.cost_ok(row, CFG)
        self.assertFalse(ok)
        self.assertIn("COST_GATE", why)

    def test_no_strikes_is_reported_not_raised(self):
        row = self._row()
        row["ce"] = []
        ok, why, _ = od.cost_ok(row, CFG)
        self.assertFalse(ok)
        self.assertEqual(why, "NO_STRIKES")

    def test_reads_the_side_matching_direction(self):
        row = self._row()
        row["dir"] = -1
        row["pe"] = []
        ok, why, _ = od.cost_ok(row, CFG)
        self.assertEqual(why, "NO_STRIKES")


# --------------------------------------------------------------- integration

def universe(n=20, base_vol=1000.0):
    st, ch, fl = {}, {}, {}
    for i in range(n):
        s = "S%d" % i
        st[s] = {"ltp": 1000.0, "open": 1000.0, "volume": base_vol}
        leg = {"strike": 1000.0, "ltp": 50.0, "bid_price": 49.5,
               "ask_price": 50.5, "bid_qty": 500, "ask_qty": 500,
               "delta": 0.5, "gamma": 0.002, "iv": 25.0, "oi": 1000}
        ch[s] = {"CE": [dict(leg)], "PE": [dict(leg)]}
        fl[s] = {"nd": 0.0}
    return st, ch, fl


def run(st, ch, fl, tracker, t0, t1, price, vol, cfg=None):
    """Drive scans over [t0, t1) with price(sym_index, t) and vol(sym_index, t)."""
    rows = {}
    for t in range(t0, t1):
        for i, s in enumerate(st):
            st[s]["ltp"] = price(i, t)
            st[s]["volume"] = vol(i, t)
        rows = od.score_universe(st, ch, fl, tracker, cfg or CFG, float(t),
                                 now=1000.0 + t)
    return rows


class TestScanIntegration(unittest.TestCase):

    def test_no_entry_while_the_range_is_forming(self):
        st, ch, fl = universe()
        tk = {}
        rows = run(st, ch, fl, tk, 1, int(OR_S),
                   lambda i, t: 1000.0 * (1 + 0.001 * t * (i + 1)),
                   lambda i, t: 1000.0 + t * 100.0 * (i + 1))
        self.assertTrue(rows)
        for r in rows.values():
            self.assertFalse(r["entry_ready"])
            self.assertIn("RANGE_FORMING", r["reject"])

    def test_a_participated_clean_break_fires(self):
        """The whole point of the strategy: a stock that leaves its opening
        range cleanly, on accelerating volume, must produce an entry."""
        st, ch, fl = universe()
        tk = {}
        # phase 1: quiet range, modest volume
        run(st, ch, fl, tk, 1, int(OR_S) + 1,
            lambda i, t: 1000.0 + (t % 4) * 0.2,
            lambda i, t: 1000.0 + t * 50.0)
        # phase 2: S19 breaks out hard on heavy volume; the field drifts
        rows = run(st, ch, fl, tk, int(OR_S) + 1, int(OR_S) + 25,
                   lambda i, t: (1000.0 + (t - OR_S) * 1.2 if i == 19
                                 else 1000.0 + (t % 4) * 0.2),
                   lambda i, t: (1000.0 + OR_S * 50.0 + (t - OR_S) * 900.0
                                 if i == 19
                                 else 1000.0 + t * 50.0))
        s19 = rows["S19"]
        self.assertEqual(s19["d_break"], 1, s19["reject"])
        self.assertTrue(s19["or_frozen"])
        self.assertGreater(s19["part"], od.DEFAULTS["min_participation"])
        self.assertTrue(s19["entry_ready"], "blocked by: " + s19["reject"])

    def test_the_field_does_not_fire_with_it(self):
        st, ch, fl = universe()
        tk = {}
        run(st, ch, fl, tk, 1, int(OR_S) + 1,
            lambda i, t: 1000.0 + (t % 4) * 0.2,
            lambda i, t: 1000.0 + t * 50.0)
        rows = run(st, ch, fl, tk, int(OR_S) + 1, int(OR_S) + 25,
                   lambda i, t: (1000.0 + (t - OR_S) * 1.2 if i == 19
                                 else 1000.0 + (t % 4) * 0.2),
                   lambda i, t: (1000.0 + OR_S * 50.0 + (t - OR_S) * 900.0
                                 if i == 19
                                 else 1000.0 + t * 50.0))
        fired = [r["symbol"] for r in rows.values() if r["entry_ready"]]
        self.assertEqual(fired, ["S19"])

    def test_a_break_without_volume_does_not_fire(self):
        """A break on no participation is a drift through a thin level, not
        residual demand transacting."""
        st, ch, fl = universe()
        tk = {}
        run(st, ch, fl, tk, 1, int(OR_S) + 1,
            lambda i, t: 1000.0 + (t % 4) * 0.2,
            lambda i, t: 1000.0 + t * 500.0)          # busy range
        rows = run(st, ch, fl, tk, int(OR_S) + 1, int(OR_S) + 25,
                   lambda i, t: (1000.0 + (t - OR_S) * 1.2 if i == 19
                                 else 1000.0 + (t % 4) * 0.2),
                   lambda i, t: 1000.0 + t * 20.0)     # volume DIED
        self.assertEqual(rows["S19"]["d_break"], 1)
        self.assertIn("PARTICIPATION", rows["S19"]["reject"])
        self.assertFalse(rows["S19"]["entry_ready"])

    def test_window_close_stops_entries_but_not_the_scan(self):
        """The scan must keep running all session or the screener silently
        serves a stale snapshot - observed for two sessions previously."""
        st, ch, fl = universe()
        tk = {}
        run(st, ch, fl, tk, 1, int(OR_S) + 1,
            lambda i, t: 1000.0 + (t % 4) * 0.2,
            lambda i, t: 1000.0 + t * 50.0)
        w = int(od.DEFAULTS["entry_window_seconds"])
        rows = run(st, ch, fl, tk, w + 1, w + 20,
                   lambda i, t: (1000.0 + (t - OR_S) * 1.2 if i == 19
                                 else 1000.0 + (t % 4) * 0.2),
                   lambda i, t: (1000.0 + t * 900.0 if i == 19
                                 else 1000.0 + t * 50.0))
        self.assertTrue(rows, "scan must still produce rows after the window")
        self.assertIn("WINDOW_CLOSED", rows["S19"]["reject"])
        self.assertFalse(any(r["entry_ready"] for r in rows.values()))

    def test_dip_then_rip_is_not_excluded(self):
        """A stock that opens against its eventual direction, reverses, then
        runs is among the strongest opening patterns. Every window here is
        rolling, so it must score the moment the reversal establishes - a
        gap-alignment or session-extreme rule would exclude it by
        construction."""
        st, ch, fl = universe()
        tk = {}
        run(st, ch, fl, tk, 1, int(OR_S) + 1,
            lambda i, t: 1000.0 + (t % 4) * 0.2,
            lambda i, t: 1000.0 + t * 50.0)
        # S19 first dips below the range, then rips through the top
        def px(i, t):
            if i != 19:
                return 1000.0 + (t % 4) * 0.2
            k = t - OR_S
            return 1000.0 - k * 1.5 if k <= 10 else 1000.0 - 15.0 + (k - 10) * 3.0
        rows = run(st, ch, fl, tk, int(OR_S) + 1, int(OR_S) + 45, px,
                   lambda i, t: (1000.0 + OR_S * 50.0 + (t - OR_S) * 900.0
                                 if i == 19 else 1000.0 + t * 50.0))
        self.assertEqual(rows["S19"]["d_break"], 1)
        self.assertTrue(rows["S19"]["entry_ready"], rows["S19"]["reject"])

    def test_already_entered_cannot_re_enter(self):
        st, ch, fl = universe()
        tk = {}
        run(st, ch, fl, tk, 1, int(OR_S) + 1,
            lambda i, t: 1000.0 + (t % 4) * 0.2,
            lambda i, t: 1000.0 + t * 50.0)
        od.mark_entry(tk, "S19")
        rows = run(st, ch, fl, tk, int(OR_S) + 1, int(OR_S) + 25,
                   lambda i, t: (1000.0 + (t - OR_S) * 1.2 if i == 19
                                 else 1000.0 + (t % 4) * 0.2),
                   lambda i, t: (1000.0 + OR_S * 50.0 + (t - OR_S) * 900.0
                                 if i == 19 else 1000.0 + t * 50.0))
        self.assertIn("ALREADY_ENTERED", rows["S19"]["reject"])
        self.assertFalse(rows["S19"]["entry_ready"])

    def _breakout_run(self, ch_mut=None):
        """Quiet range, then S19 breaks out hard on heavy volume."""
        st, ch, fl = universe()
        if ch_mut:
            ch_mut(ch)
        tk = {}
        run(st, ch, fl, tk, 1, int(OR_S) + 1,
            lambda i, t: 1000.0 + (t % 4) * 0.2,
            lambda i, t: 1000.0 + t * 50.0)
        return run(st, ch, fl, tk, int(OR_S) + 1, int(OR_S) + 25,
                   lambda i, t: (1000.0 + (t - OR_S) * 1.2 if i == 19
                                 else 1000.0 + (t % 4) * 0.2),
                   lambda i, t: (1000.0 + OR_S * 50.0 + (t - OR_S) * 900.0
                                 if i == 19 else 1000.0 + t * 50.0))

    def test_cost_gate_blocks_a_wide_opening_book(self):
        """Opening books are at their widest in the first minutes. A round trip
        pays the spread twice, so a genuinely strong mover can still be
        untradeable - and must be reported as such, not entered."""
        def widen(ch):
            for s in ch:
                for side in ("CE", "PE"):
                    for leg in ch[s][side]:
                        leg["bid_price"], leg["ask_price"] = 30.0, 70.0
        rows = self._breakout_run(widen)
        self.assertEqual(rows["S19"]["d_break"], 1)
        self.assertFalse(rows["S19"]["entry_ready"])
        self.assertTrue("NO_LIQUID_STRIKE" in rows["S19"]["reject"]
                        or "COST_GATE" in rows["S19"]["reject"],
                        rows["S19"]["reject"])

    def test_a_firing_entry_carries_its_chosen_strike(self):
        rows = self._breakout_run()
        fired = [r for r in rows.values() if r["entry_ready"]]
        self.assertEqual([r["symbol"] for r in fired], ["S19"])
        self.assertIsNotNone(fired[0]["strike_pick"])
        self.assertIn("expected_return_pct", fired[0]["strike_pick"])
        self.assertEqual(fired[0]["reject"], "")

    def _drive(self, tk, st, ch, fl, t0, t1, opt_mut=None):
        """S19 breaks out on heavy volume; opt_mut may reprice its chain."""
        rows = {}
        for t in range(t0, t1):
            k = t - OR_S
            for i, s in enumerate(st):
                st[s]["ltp"] = (1000.0 + k * 1.2 if i == 19
                                else 1000.0 + (t % 4) * 0.2)
                st[s]["volume"] = (1000.0 + OR_S * 50.0 + k * 900.0 if i == 19
                                   else 1000.0 + t * 50.0)
            if opt_mut:
                opt_mut(ch, k)
            rows = od.score_universe(st, ch, fl, tk, CFG, float(t), now=1000.0 + t)
        return rows

    def test_both_sides_repricing_vetoes_the_break(self):
        """CE and PE premiums both climbing means the chain is repricing
        VOLATILITY, not direction: an event is expected but its sign is not
        being expressed. Buying a direction into that pays for vol with no edge
        on which way it resolves."""
        st, ch, fl = universe()
        tk = {}
        run(st, ch, fl, tk, 1, int(OR_S) + 1,
            lambda i, t: 1000.0 + (t % 4) * 0.2,
            lambda i, t: 1000.0 + t * 50.0)

        def both_up(ch, k):
            for side in ("CE", "PE"):
                ch["S19"][side][0]["ltp"] = 50.0 * (1.0 + 0.01 * k)

        rows = self._drive(tk, st, ch, fl, int(OR_S) + 1, int(OR_S) + 45, both_up)
        self.assertEqual(rows["S19"]["d_break"], 1)
        self.assertGreaterEqual(rows["S19"]["ce_chg"], 5.0)
        self.assertGreaterEqual(rows["S19"]["pe_chg"], 5.0)
        self.assertEqual(rows["S19"]["veto"], "VOL_REPRICING")
        self.assertFalse(rows["S19"]["entry_ready"])

    def test_one_sided_repricing_does_not_veto(self):
        st, ch, fl = universe()
        tk = {}
        run(st, ch, fl, tk, 1, int(OR_S) + 1,
            lambda i, t: 1000.0 + (t % 4) * 0.2,
            lambda i, t: 1000.0 + t * 50.0)

        def ce_only(ch, k):
            ch["S19"]["CE"][0]["ltp"] = 50.0 * (1.0 + 0.01 * k)
            ch["S19"]["PE"][0]["ltp"] = 50.0 * (1.0 - 0.005 * k)

        rows = self._drive(tk, st, ch, fl, int(OR_S) + 1, int(OR_S) + 45, ce_only)
        self.assertNotEqual(rows["S19"]["veto"], "VOL_REPRICING")

    def test_premium_change_is_measured_over_the_window_not_since_start(self):
        """The reference must sit exactly W scans back. Anchored at the first
        sample ever seen it would drift further away all session, so a flat
        chain would eventually read as a huge premium change and trip the
        repricing veto on every symbol."""
        st, ch, fl = universe()
        tk = {}
        W = int(od.DEFAULTS["window_scans"])
        rows = {}
        for t in range(1, 200):
            for i, s in enumerate(st):
                st[s]["ltp"] = 1000.0 + (t % 4) * 0.2
                st[s]["volume"] = 1000.0 + t * 50.0
            # premium ramps early, then holds perfectly flat
            for side in ("CE", "PE"):
                ch["S0"][side][0]["ltp"] = 50.0 if t <= 30 else 80.0
            rows = od.score_universe(st, ch, fl, tk, CFG, float(t), now=1000.0 + t)
        # far more than W scans after the step, the window sees no change at all
        self.assertAlmostEqual(rows["S0"]["ce_chg"], 0.0, places=6)
        self.assertAlmostEqual(rows["S0"]["pe_chg"], 0.0, places=6)
        self.assertNotEqual(rows["S0"]["veto"], "VOL_REPRICING")
        self.assertEqual(len(tk["prem_ref"]["S0"]), 199)   # history still kept

    def test_missing_option_chain_does_not_exclude_a_symbol(self):
        st, ch, fl = universe()
        ch["S3"] = {"CE": [], "PE": []}
        tk = {}
        rows = run(st, ch, fl, tk, 1, 30,
                   lambda i, t: 1000.0 * (1 + 0.001 * t * (i + 1)),
                   lambda i, t: 1000.0 + t * 100.0 * (i + 1))
        self.assertIn("S3", rows)
        self.assertIsNone(rows["S3"]["F3"])
        self.assertIsNotNone(rows["S3"]["score"])

    def test_zero_price_symbol_is_skipped_not_fatal(self):
        st, ch, fl = universe()
        st["S4"]["ltp"] = 0.0
        rows = od.score_universe(st, ch, fl, {}, CFG, 10.0, now=1000.0)
        self.assertNotIn("S4", rows)
        self.assertEqual(len(rows), 19)

    def test_ranks_are_unique(self):
        st, ch, fl = universe()
        rows = run(st, ch, fl, {}, 1, 20,
                   lambda i, t: 1000.0 * (1 + 0.001 * t * (i + 1)),
                   lambda i, t: 1000.0 + t * 100.0 * (i + 1))
        self.assertEqual(sorted(r["rank"] for r in rows.values()),
                         list(range(1, 21)))

    def test_long_run_is_stable_and_bounded(self):
        st, ch, fl = universe()
        tk = {}
        run(st, ch, fl, tk, 1, 400,
            lambda i, t: 1000.0 * (1 + 0.0005 * t * (i + 1)),
            lambda i, t: 1000.0 + t * 100.0 * (i + 1))
        for h in tk["hist"].values():
            self.assertLessEqual(len(h["spots"]), 1200)


class TestNearestStrikes(unittest.TestCase):
    """The chain-flattening step. It sits between the feed and every metric, so
    a mistake here is invisible in every other test."""

    def _sides(self, keys):
        mk = lambda: {"ltpc": {"ltp": 50.0}, "best_bid": {"price": 49.5, "quantity": 100},
                      "best_ask": {"price": 50.5, "quantity": 120},
                      "delta": 0.5, "gamma": 0.002, "iv": 20.0, "oi": 900}
        return {"CE": {k: mk() for k in keys}, "PE": {k: mk() for k in keys}}

    def test_picks_the_strikes_closest_to_spot(self):
        out = od.nearest_strikes(self._sides([900, 950, 1000, 1050, 1100, 1200]),
                                 1000.0, 2)
        got = sorted(l["strike"] for l in out["CE"])
        self.assertEqual(got, [900.0, 950.0, 1000.0, 1050.0, 1100.0])

    def test_preserves_the_original_chain_key_type(self):
        """The processor forces this exact strike downstream and the chain is
        keyed by whatever the feed produced. A float rebuilt from a string key
        silently fails to match."""
        out = od.nearest_strikes(self._sides(["950", "1000", "1050"]), 1000.0, 1)
        keys = sorted(l["strike_key"] for l in out["CE"])
        self.assertEqual(keys, ["1000", "1050", "950"])
        for l in out["CE"]:
            self.assertIsInstance(l["strike_key"], str)
            self.assertIsInstance(l["strike"], float)

    def test_flattens_quote_and_greek_fields(self):
        out = od.nearest_strikes(self._sides([1000]), 1000.0, 0)
        leg = out["CE"][0]
        self.assertEqual(leg["ltp"], 50.0)
        self.assertEqual(leg["bid_price"], 49.5)
        self.assertEqual(leg["ask_qty"], 120)
        self.assertEqual(leg["delta"], 0.5)

    def test_unusable_spot_returns_empty(self):
        self.assertEqual(od.nearest_strikes(self._sides([1000]), 0, 2),
                         {"CE": [], "PE": []})
        self.assertEqual(od.nearest_strikes(self._sides([1000]), None, 2),
                         {"CE": [], "PE": []})

    def test_non_numeric_strike_keys_are_skipped(self):
        out = od.nearest_strikes(self._sides([1000, "BAD"]), 1000.0, 2)
        self.assertEqual([l["strike"] for l in out["CE"]], [1000.0])

    def test_empty_chain_is_not_fatal(self):
        self.assertEqual(od.nearest_strikes({}, 1000.0, 2), {"CE": [], "PE": []})
        self.assertEqual(od.nearest_strikes(None, 1000.0, 2), {"CE": [], "PE": []})


class TestStrikePickCarriesTheKey(unittest.TestCase):

    def test_cost_gate_pick_keeps_the_chain_key(self):
        sides = {"CE": {"1000": {"ltpc": {"ltp": 50.0},
                                 "best_bid": {"price": 49.5, "quantity": 100},
                                 "best_ask": {"price": 50.5, "quantity": 100},
                                 "delta": 0.5, "gamma": 0.002, "iv": 20.0}},
                 "PE": {}}
        legs = od.nearest_strikes(sides, 1000.0, 0)
        row = {"spot": 1000.0, "dir": 1, "or_width_pct": 1.0, "escape": 1.0,
               "ce": legs["CE"], "pe": []}
        ok, why, pick = od.cost_ok(row, CFG)
        self.assertTrue(ok, why)
        self.assertEqual(pick["strike_key"], "1000")


if __name__ == "__main__":
    unittest.main(verbosity=2)
