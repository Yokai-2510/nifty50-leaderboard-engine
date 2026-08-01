"""Integration tests: both processors driven through the REAL state stack.

The unit tests cover the scoring layer. These cover the WIRING — real
initialize_state, real config load, real locks, real registry, real
evaluate_bootstrap_entry with a forced strike, real signal emission. That is
where the expensive failures have actually lived:

  * an ODC processor that raised NameError 10,484 times and traded nothing for
    a whole session, while every strategy-module test still passed;
  * a breakout concession that armed after five seconds and pre-empted every
    pullback resumption, so the strategy's primary entry never fired;
  * an F1 leg-size term taken from the trailing window return, which collapsed
    the leader's rank during the pullback. Reverting just that term drops
    resumption entries from 3 to 1, and to 0 once the breakout path is on —
    invisible to every unit test, caught only here.

No broker contact: paper mode, and the order workers are not running, so
emitted signals sit on the queue. Nothing writes to the live config —
ensure_strategy_configs only fills an in-memory dict.
"""

import os
import queue
import sys
import time
import unittest

_HERE = os.path.dirname(os.path.abspath(__file__))
# tests/experimental/ -> Backend/ is two levels up, not one.
BACKEND = os.path.normpath(os.path.join(_HERE, os.pardir, os.pardir))
for p in (os.path.join(BACKEND, "modules"), BACKEND):
    if p not in sys.path:
        sys.path.insert(0, p)

from utils.initialize_state import initialize_state          # noqa: E402
from utils.config_loader import load_configs                 # noqa: E402
from strategy import signal_generator as sg                  # noqa: E402
from strategy import strategy_registry as registry           # noqa: E402
from strategy import triad as triad_mod                      # noqa: E402
from strategy import odc as odc_mod                          # noqa: E402

SYMS = ["ZZSYM%02d" % i for i in range(20)]
STEP = 20.0
SNAPS = os.path.join("/tmp", "v6_integration_snaps")

RESULT = {}


# --------------------------------------------------------------------- fixture

def _chain(spot, ltt):
    atm = round(spot / STEP) * STEP
    out = {"CE": {}, "PE": {}}
    for k in range(-3, 4):
        strike = atm + k * STEP
        for side in ("CE", "PE"):
            intrinsic = max(0.0, (spot - strike) if side == "CE" else (strike - spot))
            prem = round(intrinsic + 0.02 * spot, 2)
            out[side][strike] = {
                "instrument_key": "TEST|%d%s" % (int(strike), side),
                "ltpc": {"ltp": prem, "ltt": ltt},
                "best_bid": {"price": round(prem * 0.995, 2), "quantity": 500},
                "best_ask": {"price": round(prem * 1.005, 2), "quantity": 500},
                "delta": 0.5 if k == 0 else (0.35 if k > 0 else 0.65),
                "gamma": 0.002, "iv": 25.0, "oi": 5000, "volume": 1000,
            }
    return out


def _feed(state, prices, volumes, now):
    ltt = int(now * 1000)
    with state["locks"]["market_data"]:
        md = state["market_data"]
        md["_feed_ts"] = now
        for sym in SYMS:
            spot = prices[sym]
            md["stocks"][sym] = {"ltp": spot, "open": 1000.0, "prev_close": 1000.0,
                                 "volume": volumes[sym], "vwap": 1000.0, "ltt": ltt,
                                 "high": spot, "low": spot}
            md["options"][sym] = _chain(spot, ltt)
        md.setdefault("option_flow", {})["rows"] = {
            s: {"nd": 0.0, "dv": 0.0, "da": 0.0} for s in SYMS}


def _drain(state):
    out = []
    q = state["signals"]["signal_queue"]
    while True:
        try:
            out.append(q.get_nowait())
        except queue.Empty:
            return out


def _build_state():
    state = initialize_state()
    load_configs(state)
    registry.ensure_strategy_configs(state)      # in-memory only
    state["config"].setdefault("paths", {})["snapshots"] = SNAPS
    if not os.path.isdir(SNAPS):
        os.makedirs(SNAPS)
    # Isolate from any real positions/instruments left in the loaded state.
    state["positions"]["positions"] = []
    # These tests exercise scoring/wiring at whatever wall-clock time they
    # happen to run, including well past 15:28 IST - the EOD entry-cutoff gate
    # (entry_filters._has_eod_runway) is covered by its own dedicated tests in
    # test_eod_entry_cutoff.py and must not make this suite time-of-day
    # dependent. 0 disables it, matching how every other seconds-based cutoff
    # in this codebase treats 0 as off.
    for sid, blk in state["config"]["strategy"]["strategies"].items():
        blk.setdefault("exit_conditions", {}).setdefault("eod_exit", {})["entry_cutoff_seconds"] = 0
    return state


# ------------------------------------------------------------------ scenarios

def _run_triad(breakout):
    state = _build_state()
    scfg = state["config"]["strategy"]["strategies"]["triad"]
    scfg["enabled"] = True
    scfg["entry"]["breakout_enabled"] = breakout

    prices = {s: 1000.0 for s in SYMS}
    volumes = {s: 100000.0 for s in SYMS}
    t0 = time.time()
    collected = []
    for k in range(200):
        for i, s in enumerate(SYMS):
            lead = (i + 1) / 20.0
            if k < 120:                          # trending leg
                prices[s] = 1000.0 * (1.0 + 0.00025 * k * lead)
                volumes[s] += 800.0 * lead
            elif k < 150:                        # pullback, ~40% of the leg,
                top = 1000.0 * (1.0 + 0.00025 * 119 * lead)   # on LIGHT volume
                prices[s] = top * (1.0 - 0.0004 * (k - 119) * lead)
                volumes[s] += 150.0 * lead
            else:                                # resumption, volume returns
                prices[s] = prices[s] * (1.0 + 0.0002 * lead)
                volumes[s] += 1200.0 * lead
        _feed(state, prices, volumes, t0 + k)
        st = state["strategy"]["state"]
        if "triad_tracker" in st:
            st["triad_tracker"]["last_run"] = 0.0     # defeat the 1s throttle
        sg._process_triad(state)
        collected.extend(_drain(state))

    sigs = [x for x in collected if x.get("strategy_id") == "triad"]
    kinds = {}
    for x in sigs:
        kind = ((x.get("bias_data") or {}).get("bias_calculation") or {}).get("entry_kind")
        kinds[kind] = kinds.get(kind, 0) + 1
    return {"state": state, "signals": sigs, "kinds": kinds,
            "rows": state["strategy"].get("triad_snapshot", {}).get("rows", {})}


def _run_odc():
    state = _build_state()
    state["config"]["strategy"]["strategies"]["odc"]["enabled"] = True
    fake = {"ssos": 0.0}
    real = sg._seconds_since_open
    sg._seconds_since_open = lambda st, now: fake["ssos"]

    prices = {s: 1000.0 for s in SYMS}
    volumes = {s: 100000.0 for s in SYMS}
    t0 = time.time()
    collected, mid_forming = [], None
    try:
        for k in range(160):
            fake["ssos"] = float(k)
            for i, s in enumerate(SYMS):
                if k < 80 or i != 19:
                    prices[s] = 1000.0 + (k % 4) * 0.3      # quiet chop
                    volumes[s] += 300.0
                else:
                    prices[s] = 1000.0 + (k - 79) * 1.1     # break out hard
                    volumes[s] += 9000.0
            _feed(state, prices, volumes, t0 + k)
            state["strategy"]["state"].setdefault("odc_tracker", {})["last_run"] = 0.0
            sg._process_odc(state)
            collected.extend(_drain(state))
            if k == 40:
                rows = state["strategy"]["odc_snapshot"]["rows"]
                mid_forming = sum(1 for r in rows.values()
                                  if "RANGE_FORMING" in r["reject"])
    finally:
        sg._seconds_since_open = real

    return {"state": state, "mid_forming": mid_forming,
            "signals": [x for x in collected if x.get("strategy_id") == "odc"],
            "rows": state["strategy"].get("odc_snapshot", {}).get("rows", {})}


SKIP_REASON = (
    "TRIAD/ODC in signal_generator are the 2026-07-24 versions; the v6 "
    "processors this exercises are not wired in. The parked modules "
    "themselves are covered by test_triad_v6 / test_odc_v4 / "
    "test_feed_shape_v6. Re-enable if the rebuild is wired back in."
)


def setUpModule():
    raise unittest.SkipTest(SKIP_REASON)


def _setUpModule_disabled():
    RESULT["triad_pullback"] = _run_triad(breakout=False)
    RESULT["triad_both"] = _run_triad(breakout=True)
    RESULT["odc"] = _run_odc()


# ---------------------------------------------------------------------- TRIAD

class TestTriadWiring(unittest.TestCase):

    def setUp(self):
        self.r = RESULT["triad_pullback"]

    def test_snapshot_covers_the_universe(self):
        self.assertEqual(len(self.r["rows"]), 20)

    def test_snapshot_exposes_every_field_the_screener_reads(self):
        row = list(self.r["rows"].values())[0]
        for f in ("symbol", "spot", "dir", "state", "score", "score_pct", "rank",
                  "F1", "F2", "F3", "F4", "eff", "part", "impact", "reject",
                  "entry_ready", "breakout_ready", "veto", "leg_strength"):
            self.assertIn(f, row)

    def test_the_state_machine_advances(self):
        states = set(r["state"] for r in self.r["rows"].values())
        self.assertTrue(states - {"NEUTRAL"}, "nothing ever left NEUTRAL")

    def test_the_pullback_resumption_path_fires(self):
        self.assertGreater(self.r["kinds"].get("RESUME", 0), 0,
                           "no RESUME entries: %s" % self.r["kinds"])

    def test_only_the_resumption_path_fires_with_breakout_off(self):
        self.assertEqual(set(self.r["kinds"]), {"RESUME"})

    def test_signals_carry_a_strike_and_its_economics(self):
        for s in self.r["signals"]:
            bc = (s.get("bias_data") or {}).get("bias_calculation") or {}
            self.assertIsNotNone(s.get("strike"))
            self.assertIsNotNone(bc.get("expected_return_pct"))
            self.assertIsNotNone(bc.get("round_trip_cost_pct"))

    def test_the_traded_strike_is_the_one_the_gate_priced(self):
        """Otherwise the gate approves one contract and the platform buys
        another, and the expected return justifying the trade is not the
        trade's."""
        for s in self.r["signals"]:
            bc = (s.get("bias_data") or {}).get("bias_calculation") or {}
            self.assertAlmostEqual(float(s["strike"]),
                                   float(bc["chosen_strike"]), places=4)

    def test_the_cost_gate_held_on_every_entry(self):
        for s in self.r["signals"]:
            bc = (s.get("bias_data") or {}).get("bias_calculation") or {}
            er, rt = bc["expected_return_pct"], bc["round_trip_cost_pct"]
            self.assertGreaterEqual(er, 3.0 * rt,
                                    "%s: ER %.2f%% < 3x cost %.2f%%"
                                    % (s.get("symbol"), er, rt))

    def test_a_structural_stop_level_was_recorded(self):
        levels = self.r["state"]["strategy"]["state"]["triad_tracker"].get("levels", {})
        self.assertTrue(levels)
        for sym, d in levels.items():
            self.assertGreater(float(d["level"]), 0)

    def test_entries_respect_the_per_side_cap(self):
        cfg = self.r["state"]["config"]["strategy"]["strategies"]["triad"]["entry"]
        cap = int(cfg["max_bullish_stocks"]) + int(cfg["max_bearish_stocks"])
        self.assertLessEqual(len(self.r["signals"]), cap * 3)

    def test_no_symbol_is_entered_twice_in_one_episode(self):
        seen = [s.get("symbol") for s in self.r["signals"]]
        self.assertEqual(len(seen), len(set(seen)),
                         "duplicate entries: %s" % seen)


class TestTriadBreakoutDoesNotStarveTheThesis(unittest.TestCase):

    def test_resume_still_fires_with_breakout_enabled(self):
        """The regression: at breakout_scans=5 the concession armed after five
        seconds of trending, fired, marked the episode, and no resumption ever
        got a slot. Every entry in a 200-scan run was a BREAKOUT."""
        kinds = RESULT["triad_both"]["kinds"]
        self.assertGreater(kinds.get("RESUME", 0), 0,
                           "breakout starved the pullback path: %s" % kinds)


# ------------------------------------------------------------------------ ODC

class TestOdcWiring(unittest.TestCase):

    def setUp(self):
        self.r = RESULT["odc"]

    def test_snapshot_covers_the_universe(self):
        self.assertEqual(len(self.r["rows"]), 20)

    def test_no_entries_while_the_opening_range_forms(self):
        self.assertEqual(self.r["mid_forming"], 20)

    def test_the_range_freezes_and_the_block_clears(self):
        for r in self.r["rows"].values():
            self.assertTrue(r["or_frozen"])
            self.assertNotIn("RANGE_FORMING", r["reject"])

    def test_the_scan_keeps_running_after_the_window(self):
        """A done-latch that froze the scan made /screener/odc serve a
        days-old snapshot for two sessions."""
        self.assertTrue(self.r["rows"])

    def test_the_break_is_detected(self):
        self.assertEqual(self.r["rows"]["ZZSYM19"]["d_break"], 1)

    def test_only_the_breaking_symbol_is_traded(self):
        self.assertEqual([s.get("symbol") for s in self.r["signals"]], ["ZZSYM19"])

    def test_the_signal_records_its_opening_range(self):
        bc = (self.r["signals"][0].get("bias_data") or {}).get("bias_calculation") or {}
        self.assertIsNotNone(bc.get("or_high"))
        self.assertIsNotNone(bc.get("or_low"))
        self.assertIsNotNone(bc.get("escape"))

    def test_the_cost_gate_held(self):
        bc = (self.r["signals"][0].get("bias_data") or {}).get("bias_calculation") or {}
        self.assertGreaterEqual(bc["expected_return_pct"],
                                3.0 * bc["round_trip_cost_pct"])

    def test_a_structural_stop_at_the_far_range_edge(self):
        levels = self.r["state"]["strategy"]["state"]["odc_tracker"].get("levels", {})
        self.assertIn("ZZSYM19", levels)
        row = self.r["rows"]["ZZSYM19"]
        self.assertAlmostEqual(float(levels["ZZSYM19"]["level"]),
                               float(row["or_lo"]), places=4)

    def test_every_reject_reason_is_a_known_code(self):
        known = {"RANGE_FORMING", "WINDOW_CLOSED", "NO_BREAK", "PARTICIPATION",
                 "EFFICIENCY", "RANK", "SCORE", "ALREADY_ENTERED",
                 "BOOK_CONTRADICTS", "OPTIONS_CONTRADICT", "VOL_REPRICING",
                 "NO_TARGET_MOVE", "NO_DIRECTION", "NO_STRIKES",
                 "NO_LIQUID_STRIKE"}
        for r in self.r["rows"].values():
            for code in filter(None, r["reject"].split(",")):
                self.assertTrue(code in known or code.startswith("COST_GATE"),
                                "unknown reject code %r" % code)


# ----------------------------------------------------------------- paper fills

class TestPaperFillModel(unittest.TestCase):
    """NSE fills a marketable LIMIT at the RESTING order's price, not at the
    aggressive limit sent. Filling paper trades at the limit charges the
    fill-certainty cushion as though it were money."""

    CFG = {"paper_slippage_pct": 0.05}

    def setUp(self):
        from strategy.order_management import _paper_fill_price
        self.f = _paper_fill_price

    def test_buy_fills_at_the_ask_not_the_aggressive_limit(self):
        p = self.f(self.CFG, "BUY", 49.0, 50.0, 49.5, 60.0)
        self.assertAlmostEqual(p, 50.0 * 1.0005, delta=0.011)
        self.assertLess(p, 60.0)

    def test_sell_fills_at_the_bid_not_the_aggressive_limit(self):
        p = self.f(self.CFG, "SELL", 49.0, 50.0, 49.5, 40.0)
        self.assertAlmostEqual(p, 48.98, places=2)
        self.assertGreater(p, 40.0)

    def test_round_trip_cost_is_the_spread_not_the_cushion(self):
        buy = self.f(self.CFG, "BUY", 49.0, 50.0, 49.5, 60.0)
        sell = self.f(self.CFG, "SELL", 49.0, 50.0, 49.5, 40.0)
        cost_pct = (buy - sell) / buy * 100.0
        self.assertLess(cost_pct, 3.0, "round trip %.2f%% is not spread-sized"
                        % cost_pct)

    def test_falls_back_to_ltp_without_a_book(self):
        p = self.f(self.CFG, "BUY", 0, 0, 49.5, 99.0)
        self.assertAlmostEqual(p, 49.52, places=2)

    def test_falls_back_to_the_limit_with_nothing_at_all(self):
        self.assertAlmostEqual(self.f(self.CFG, "BUY", 0, 0, 0, 12.34), 12.34)


if __name__ == "__main__":
    unittest.main(verbosity=2)
