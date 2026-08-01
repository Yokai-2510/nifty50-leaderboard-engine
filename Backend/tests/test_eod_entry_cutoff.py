"""_has_eod_runway — the entry-side EOD gate.

Pins the bug found from live 2026-07-31 trade data: 9 positions were entered
in the last ~150ms before 15:28:00 and force-closed 68-179ms later, every one
a loss, because nothing checked a strategy's own square-off time before
placing a new entry.
"""

import importlib.util
import os
import sys
import unittest
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

_HERE = os.path.dirname(os.path.abspath(__file__))
_CANDS = [os.path.normpath(os.path.join(_HERE, os.pardir, "modules", "strategy")),
          _HERE]
_IST = ZoneInfo("Asia/Kolkata")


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


ef = _load("entry_filters")


def state_with(strategies=None, global_ec=None):
    return {"config": {"strategy": {
        "strategies": strategies or {},
        "exit_conditions": global_ec or {},
    }}}


def ec_block(square_off="15:28:00", cutoff=120, enabled=True):
    return {"exit_conditions": {"eod_exit": {
        "enabled": enabled, "square_off_time": square_off,
        "entry_cutoff_seconds": cutoff,
    }}}


class TestHasEodRunway(unittest.TestCase):

    def _at(self, hhmmss):
        h, m, s = (int(x) for x in hhmmss.split(":"))
        real = ef.datetime

        class Frozen(datetime):
            @classmethod
            def now(cls, tz=None):
                base = real.now(_IST)
                return base.replace(hour=h, minute=m, second=s, microsecond=0)

        ef.datetime = Frozen
        self.addCleanup(lambda: setattr(ef, "datetime", real))

    def test_far_from_squareoff_passes(self):
        self._at("10:00:00")
        st = state_with({"triad": ec_block()})
        ok, why = ef._has_eod_runway(st, "triad")
        self.assertTrue(ok, why)

    def test_inside_the_buffer_is_blocked(self):
        self._at("15:26:30")             # 90s before 15:28:00, buffer is 120s
        st = state_with({"triad": ec_block(cutoff=120)})
        ok, why = ef._has_eod_runway(st, "triad")
        self.assertFalse(ok)
        self.assertIn("TOO_CLOSE_TO_EOD", why)

    def test_the_measured_failure_case_is_now_blocked(self):
        """The exact scenario from 2026-07-31: an entry attempted a fraction of
        a second before square-off."""
        self._at("15:27:59")
        st = state_with({"triad": ec_block()})
        ok, why = ef._has_eod_runway(st, "triad")
        self.assertFalse(ok, "an entry 1s before square-off must be blocked")

    def test_exactly_at_the_buffer_boundary_is_blocked(self):
        self._at("15:26:00")             # exactly 120s before 15:28:00
        st = state_with({"triad": ec_block(cutoff=120)})
        ok, _ = ef._has_eod_runway(st, "triad")
        self.assertFalse(ok)

    def test_just_outside_the_buffer_passes(self):
        self._at("15:25:59")             # 121s before
        st = state_with({"triad": ec_block(cutoff=120)})
        ok, why = ef._has_eod_runway(st, "triad")
        self.assertTrue(ok, why)

    def test_after_squareoff_is_blocked(self):
        self._at("15:29:00")
        st = state_with({"triad": ec_block()})
        ok, _ = ef._has_eod_runway(st, "triad")
        self.assertFalse(ok)

    def test_disabled_eod_exit_never_blocks(self):
        self._at("15:27:59")
        st = state_with({"triad": ec_block(enabled=False)})
        ok, why = ef._has_eod_runway(st, "triad")
        self.assertTrue(ok, why)

    def test_zero_cutoff_disables_the_gate(self):
        """0 must mean 'no cutoff', matching how every other seconds-based
        config key in this codebase treats 0 as off."""
        self._at("15:27:59")
        st = state_with({"triad": ec_block(cutoff=0)})
        ok, why = ef._has_eod_runway(st, "triad")
        self.assertTrue(ok, why)

    def test_no_strategy_id_falls_back_to_the_global_block(self):
        self._at("15:27:59")
        st = state_with(global_ec=ec_block()["exit_conditions"])
        ok, why = ef._has_eod_runway(st, None)
        self.assertFalse(ok, why)

    def test_missing_config_never_raises_and_never_blocks(self):
        """Unknown shape must fail open - a config-reading bug here must not
        itself become the reason no strategy can ever enter."""
        st = {"config": {"strategy": {"strategies": {}, "exit_conditions": {}}}}
        ok, why = ef._has_eod_runway(st, "triad")
        self.assertTrue(ok, why)

    def test_malformed_square_off_time_fails_open(self):
        self._at("15:27:59")
        st = state_with({"triad": ec_block(square_off="not-a-time")})
        ok, why = ef._has_eod_runway(st, "triad")
        self.assertTrue(ok, why)

    def test_each_strategy_uses_its_own_square_off_time(self):
        """Strategies are not forced to share one cutoff."""
        self._at("15:27:59")
        st = state_with({
            "triad": ec_block(square_off="15:28:00"),
            "odc":   ec_block(square_off="15:35:00"),
        })
        t_ok, _ = ef._has_eod_runway(st, "triad")
        o_ok, why = ef._has_eod_runway(st, "odc")
        self.assertFalse(t_ok)
        self.assertTrue(o_ok, why)


if __name__ == "__main__":
    unittest.main(verbosity=2)
