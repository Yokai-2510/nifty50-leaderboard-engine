"""ODC v5 uses each symbol's own drive, participation and spread.

The earlier cross-sectional ranks, flow votes and gap_fade fields were
retired. Feed successive observations so a real lock has to pass warm-up.
"""
import unittest

import pytest

from strategy import odc


def field(leader_ltp=102.0):
    return ({"LEAD": {"ltp": leader_ltp, "open": 100.0}},
            {"LEAD": {"ce_spread": 0.5, "pe_spread": 0.5}},
            {"LEAD": (1.0, -1.0)})


def scan(stocks, flow, prem, tracker=None):
    tracker = {} if tracker is None else tracker
    return odc.compute_scan(stocks, flow, prem, tracker, 1), tracker


class TestEfficiency(unittest.TestCase):

    def test_efficiency_is_bounded_zero_to_one(self):
        """Regression: path seeded from the OPEN, not the first observed tick.

        Seeding from the first tick left the open->first-tick leg out of the
        denominator while it stayed in the numerator, so efficiency could
        exceed 1.0.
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

        If the path were empty on the first scan, eff would be 0.0 even though the
        spot has already moved from its open.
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


def observe(tracker, i, *, sign=1, volume=0, premium=(1, -1), confirm=1,
            dv=100, prev_close=99, spread=0.5, cfg=None):
    stock = {"ltp": 100 + sign * i / 10, "open": 100, "prev_close": prev_close,
             "volume": volume}
    flow = {"dv": dv, "ce_spread": spread, "pe_spread": spread}
    return odc.compute_scan({"A": stock}, {"A": flow}, {"A": premium},
                            tracker, confirm, cfg)["A"]


def drive(**kwargs):
    tracker = {}
    return [observe(tracker, i, **kwargs) for i in range(1, 13)]


def test_no_lock_before_ten_nonzero_steps():
    rows = drive()
    assert all("warming_up" in r["reasons"] and not r["locked"] for r in rows[:9])
    assert rows[9]["locked"] and rows[9]["eff"] == 1


@pytest.mark.parametrize("sign", [-1, 1])
@pytest.mark.parametrize("dv", [-5000, 5000])
def test_drive_sets_direction_independently_of_flow(sign, dv):
    r = drive(sign=sign, dv=dv)[-1]
    assert r["direction"] == sign and r["locked"]


@pytest.mark.parametrize("prev_close", [None, 0, 99, 103])
def test_gap_does_not_override_drive(prev_close):
    assert drive(prev_close=prev_close)[-1]["direction"] == 1


def test_uncertainty_veto_overrides_an_otherwise_valid_drive():
    r = drive(premium=(10, 5))[-1]
    assert r["uncertainty"] and r["reasons"] == ["vol_repricing"]
    assert r["direction"] == 0 and not r["locked"]


def test_flat_spot_never_warms_up():
    r = drive(sign=0)[-1]
    assert "no_path" in r["reasons"] and "warming_up" in r["reasons"]
    assert not r["locked"] and r["direction"] == 0


def test_lock_requires_consecutive_confirming_scans():
    rows = drive(confirm=3)[-3:]
    assert [r["streak"] for r in rows] == [1, 2, 3]
    assert [r["locked"] for r in rows] == [False, False, True]


def test_bad_spread_resets_the_streak():
    tracker = {}
    for i in range(1, 11):
        row = observe(tracker, i, confirm=3)
    assert row["streak"] == 1
    assert observe(tracker, 11, spread=2.01, confirm=3)["streak"] == 0
    retry = observe(tracker, 12, spread=2, confirm=3)
    assert retry["streak"] == 1 and not retry["locked"]


@pytest.mark.parametrize("ltp", [-1, 0])
def test_non_positive_ltp_is_skipped(ltp):
    assert scan(*field(ltp))[0] == {}


def test_missing_open_falls_back_to_spot():
    stocks, flow, prem = field()
    stocks["LEAD"]["open"] = 0
    row = scan(stocks, flow, prem)[0]["LEAD"]
    assert row["open"] == 102 and row["direction"] == 0 and not row["locked"]


def test_missing_flow_and_premiums_do_not_supply_a_quote():
    row = scan(field()[0], {}, {})[0]["LEAD"]
    assert "no_quote" in row["reasons"] and not row["locked"]


@pytest.mark.parametrize("recent, locked", [(100, False), (150, True), (200, True)])
def test_volume_gate_compares_two_windows_of_the_same_symbol(recent, locked):
    tracker = {}
    for i in range(1, 22):
        volume = min(i, 11) * 100 + max(0, i - 11) * recent
        row = observe(tracker, i, volume=volume)
    assert row["surge"] == recent / 100
    assert row["locked"] is locked
    assert ("volume_not_surging" in row["reasons"]) is (not locked)


def test_unavailable_volume_does_not_block_a_clean_drive():
    row = drive(volume=0)[-1]
    assert row["surge"] is None and row["locked"]


def test_quiet_and_trending_names_are_evaluated_independently():
    tracker = {}
    for i in range(1, 13):
        stocks = {name: {"ltp": price, "open": 100}
                  for name, price in [("FAST", 100 + i), ("SLOW", 100 + i / 10),
                                      ("QUIET", 100.0)]}
        flow = {name: {"ce_spread": 1} for name in stocks}
        rows = odc.compute_scan(stocks, flow, {}, tracker, 1)
    assert rows["FAST"]["locked"] and rows["SLOW"]["locked"]
    assert not rows["QUIET"]["locked"]
