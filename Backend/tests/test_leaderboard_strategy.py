"""Offline regression cases for the price leaderboard and gap entry pipeline."""

from threading import Lock

import pytest

from data_management.leaderboard import update_leaderboard
from strategy.entry_filters import evaluate_entry


@pytest.fixture
def state():
    profile = {
        "direction": {"mode": "gap_direction", "gap_direction": {"threshold_pct": 0}},
        "instrument_selection": {"strike_reference": "ITM", "strike_offset": 1},
        "exit_conditions": {"eod_exit": {"enabled": False}},  # independent of wall clock
    }
    strategy = {
        "leaderboard": {"min_stocks_for_ranking": 3},
        "strategies": {"leaderboard_overtake": profile},
        "entry_filters": {"discard_overtakes": {"enabled": True}},
    }
    chain = {
        side: {k: {"instrument_key": f"NSE_FO|{side}{k}", "ltpc": {"ltp": 12.5}}
               for k in (90, 95, 100, 105, 110)}
        for side in ("CE", "PE")
    }
    return {
        "locks": {"market_data": Lock(), "strategy": Lock()},
        "config": {"strategy": strategy},
        "market_data": {"stocks": {}, "leaderboard": {}, "options": {"B": chain}},
        "strategy": {"evaluation_queue": [], "state": {}},
    }


def stock(price, change, volume=5_000):
    return {"prev_close": 100, "ltp": price, "change_pct": change, "volume": volume}


def test_ranking_skips_untradeable_rows_and_preserves_last_valid_board(state):
    md = state["market_data"]
    md["stocks"] = {
        "A": stock(102, 2), "B": stock(102, 2), "C": stock(99, -1),
        "HALTED": stock(110, 10, volume=0), "LIMIT": stock(80, -20),
        "MISSING": stock(0, 0),
    }
    update_leaderboard(state)
    board = md["leaderboard"]
    assert [r["symbol"] for r in board["top_gainers"]] == ["A", "B", "C"]
    assert [r["symbol"] for r in board["top_losers"]] == ["C", "B", "A"]
    md["stocks"]["A"]["volume"] = 0
    update_leaderboard(state)
    assert board["top_gainers"][0]["symbol"] == "A"
    assert not state["strategy"]["evaluation_queue"]


def test_displacement_uses_previous_rank_and_rejects_immediate_reversal(state):
    stocks = state["market_data"]["stocks"]
    stocks.update(A=stock(102, 2), B=stock(100, 0), C=stock(101, 1), D=stock(99, -1))
    update_leaderboard(state)
    assert not state["strategy"]["evaluation_queue"]
    stocks["B"] = stock(103, 3)
    update_leaderboard(state)
    update_leaderboard(state)  # unchanged leaders
    queue = state["strategy"]["evaluation_queue"]
    assert len(queue) == 1
    event = queue[0]["overtake"]
    assert (event["previous_rank_1"], event["symbol"], event["old_rank"]) == ("A", "B", 3)
    decision = evaluate_entry(state, "B", "GAINER", event, "leaderboard_overtake")
    assert decision.passed, decision.reject_reason

    stocks["A"] = stock(104, 4)
    update_leaderboard(state)
    reversal = evaluate_entry(state, "A", "GAINER", queue[1]["overtake"], "leaderboard_overtake")
    assert not reversal.passed
    assert reversal.reject_reason.startswith("OVERTAKE_PAIR_FLIP")


def test_newly_visible_leader_is_not_an_overtake(state):
    stocks = state["market_data"]["stocks"]
    stocks.update(A=stock(102, 2), B=stock(100, 0), C=stock(101, 1))
    update_leaderboard(state)
    stocks["D"] = stock(98, -2)
    update_leaderboard(state)
    assert not state["strategy"]["evaluation_queue"]
    stocks["B"] = stock(97, -3)
    update_leaderboard(state)
    event = state["strategy"]["evaluation_queue"][0]["overtake"]
    assert (event["category"], event["symbol"], event["previous_rank_1"]) == ("LOSER", "B", "D")


@pytest.mark.parametrize("category, price, direction, side, strike", [
    ("GAINER", 99, "BEARISH", "PE", 110),  # highest rank, still down on the day
    ("LOSER", 101, "BULLISH", "CE", 90),
    ("GAINER", 100, "NEUTRAL", "CE", 90),
    ("LOSER", 100, "NEUTRAL", "PE", 110),
    ("GAINER", 109, "BULLISH", "CE", 100),  # nearest ATM moved to 110
])
def test_current_gap_selects_side_then_itm_offset_one_moves_two_steps(
        state, category, price, direction, side, strike):
    state["market_data"]["stocks"]["B"] = stock(price, price - 100)
    event = {"new_rank": 1, "symbol": "B", "category": category}
    result = evaluate_entry(state, "B", category, event, "leaderboard_overtake")
    assert result.passed, result.reject_reason
    assert (result.direction, result.option_type, result.strike) == (direction, side, strike)
