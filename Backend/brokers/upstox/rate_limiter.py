"""
brokers.upstox.rate_limiter — per-second API rate limit enforcement.

Upstox standard limits (as of 2024):
  Orders    : 20 requests/second
  Positions : 20 requests/second

Flow:
  1. call check_rate_limit before each API request.
  2. call increment_rate_counter after each successful request.
  3. Counters auto-reset each second (compared against int(time.time())).

Functions:
  check_rate_limit       — True if within the per-second limit for request_type.
  increment_rate_counter — bumps the counter for the given request_type.

Notes:
  - Operates on state["positions"]["api_state"] sub-dict; no full state required.
  - api_cfg keys used: order_rate_limit (default 20), position_rate_limit (default 20).
  - api_state keys: last_request_second, order_requests_this_second,
                    position_requests_this_second, last_order_place.
"""

import time


def check_rate_limit(api_state: dict, api_cfg: dict, request_type: str) -> bool:
    # Returns True if the request is within the per-second limit.
    current_second = int(time.time())

    if api_state["last_request_second"] != current_second:
        api_state["order_requests_this_second"]    = 0
        api_state["position_requests_this_second"] = 0
        api_state["last_request_second"]           = current_second

    if request_type == "order":
        limit = api_cfg.get("order_rate_limit", 20)
        return api_state["order_requests_this_second"] < limit

    if request_type == "position":
        limit = api_cfg.get("position_rate_limit", 20)
        return api_state["position_requests_this_second"] < limit

    return True


def increment_rate_counter(api_state: dict, request_type: str) -> None:
    # Bumps the counter for the given request_type after a successful request.
    if request_type == "order":
        api_state["order_requests_this_second"] += 1
        api_state["last_order_place"]            = time.time()
    elif request_type == "position":
        api_state["position_requests_this_second"] += 1


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------

def test() -> None:
    """
    Standalone test: simulate rate counter increments and limit checks.
    Run directly:  python -m brokers.upstox.rate_limiter
    """
    api_state = {
        "last_request_second":           0,
        "order_requests_this_second":    0,
        "position_requests_this_second": 0,
        "last_order_place":              0.0,
    }
    api_cfg = {"order_rate_limit": 3, "position_rate_limit": 3}

    print("[rate_limiter] Simulating 5 order requests with limit=3:")
    for i in range(5):
        ok = check_rate_limit(api_state, api_cfg, "order")
        if ok:
            increment_rate_counter(api_state, "order")
        print(f"  Request {i+1}: {'ALLOWED' if ok else 'BLOCKED'}"
              f"  (counter={api_state['order_requests_this_second']})")

    print("[rate_limiter] OK")


if __name__ == "__main__":
    test()
