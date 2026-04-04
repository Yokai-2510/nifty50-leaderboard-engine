"""
overtake_tracker — detects rank-1 overtakes and queues them for the strategy pipeline.

This module is data-management only: it observes leaderboard ranking changes and
maintains a log of all overtake events. The strategy pipeline reads from the
evaluation_queue to decide whether to act on an overtake.

Flow:
  1. check_and_queue_overtakes: called by leaderboard.update_leaderboard each cycle.
  2. detect_overtakes: pure function comparing prev vs current rank-1 per category.
  3. queue_overtakes: writes detected overtakes to state["strategy"]["evaluation_queue"].

Functions:
  check_and_queue_overtakes — orchestrates detect + queue for GAINER and LOSER.
  detect_overtakes          — pure: returns overtake events from rank-1 change.
  queue_overtakes           — appends events to evaluation_queue under strategy lock.

Notes:
  - Overtake detection only fires when the new rank-1 was previously visible in the list.
  - This module has no strategy logic — it only tracks rank-1 changes as data events.
  - The evaluation_queue is consumed by strategy/signal_generator.py.
"""

import time
from loguru import logger

_log = logger.bind(module="LEADERBOARD")


def check_and_queue_overtakes(
    state:        dict,
    prev_gainers: list,
    gainers:      list,
    prev_losers:  list,
    losers:       list,
    timestamp_epoch: float,
    timestamp_ist:   str
) -> None:
    # Detects rank-1 changes for both categories and queues them for signal evaluation.
    overtakes = detect_overtakes(prev_gainers, gainers, "GAINER", timestamp_epoch, timestamp_ist)
    overtakes += detect_overtakes(prev_losers, losers,  "LOSER",  timestamp_epoch, timestamp_ist)

    if overtakes:
        queue_overtakes(state, overtakes)


def detect_overtakes(
    prev_ranking:    list,
    curr_ranking:    list,
    category:        str,
    timestamp_epoch: float,
    timestamp_ist:   str
) -> list:
    # Pure function. Detects when a new symbol takes the rank-1 position.
    # Only counts as an overtake if the new rank-1 was previously visible in the tracked list.
    if not prev_ranking or not curr_ranking:
        return []

    prev_rank1 = prev_ranking[0]["symbol"]
    curr_rank1 = curr_ranking[0]["symbol"]

    if prev_rank1 == curr_rank1:
        return []

    prev_rank_of_new = next(
        (item["rank"] for item in prev_ranking if item["symbol"] == curr_rank1),
        None
    )

    if prev_rank_of_new is None or prev_rank_of_new <= 1:
        return []

    overtake = {
        "timestamp":       timestamp_epoch,
        "timestamp_ist":   timestamp_ist,
        "category":        category,
        "symbol":          curr_rank1,
        "new_rank":        1,
        "old_rank":        prev_rank_of_new,
        "change_pct":      curr_ranking[0]["change_pct"],
        "ltp":             curr_ranking[0]["ltp"],
        "previous_rank_1": prev_rank1
    }

    _log.debug(f"OVERTAKE {curr_rank1} ({category}) "
               f"#{prev_rank_of_new}\u2192#1 | {curr_ranking[0]['change_pct']:+.2f}%")

    return [overtake]


def queue_overtakes(state: dict, overtakes: list) -> None:
    # Appends overtake events to the evaluation queue for signal_generator to process.
    # Also appends to persistent overtake_history (never cleaned up) for analytics.
    with state["locks"]["strategy"]:
        history = state["strategy"].setdefault("overtake_history", [])
        for overtake in overtakes:
            queue_item = {
                "queue_id":      f"QUEUE_{int(time.time() * 1000)}_{overtake['symbol']}",
                "timestamp":     overtake["timestamp"],
                "timestamp_ist": overtake["timestamp_ist"],
                "overtake":      overtake,
                "status":        "PENDING",
                "reject_reason": None
            }
            state["strategy"]["evaluation_queue"].append(queue_item)
            history.append(overtake)
