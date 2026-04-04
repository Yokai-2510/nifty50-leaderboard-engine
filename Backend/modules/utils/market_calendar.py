"""
market_calendar — checks if today is a valid NSE/NFO trading day and fetches live timings.

Uses two Upstox REST endpoints (no WebSocket needed — pure HTTP):
  GET /v2/market/holidays/{date}   — list of holidays for the given date
  GET /v2/market/timings/{date}    — market open/close epoch-ms per exchange

Logic:
  1. Weekend guard   — Saturday / Sunday → WEEKEND (no API call needed).
  2. Holiday check   — calls /market/holidays/{date}; if NFO is in closed_exchanges → HOLIDAY.
  3. Timings fetch   — calls /market/timings/{date}; converts NFO epoch-ms → IST time strings.
                       If NFO is absent from the timings response → HOLIDAY.
  4. Fallback        — if either API call fails and fallback_to_config_on_error=true,
                       uses market.timing values from system_configs.json.

Result is stored in state["system"]["market_day"] and never re-fetched during a session
(it is stable for the calendar day).  Call once after authentication.

Public functions:
  fetch_market_day_info(state)  — main entry point; populates state["system"]["market_day"].
  is_trading_day(state)         — returns bool; respects ignore_market_day bypass.
  get_market_timings(state)     — returns (open_str, close_str) for today's session.
"""

import requests
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Optional, Tuple

IST = ZoneInfo("Asia/Kolkata")

_HOLIDAYS_URL = "https://api.upstox.com/v2/market/holidays/{date}"
_TIMINGS_URL  = "https://api.upstox.com/v2/market/timings/{date}"

_FALLBACK_OPEN  = "09:15:00"
_FALLBACK_CLOSE = "15:30:00"


# ---------------------------------------------------------------------------
# Public entry — call once after authenticate_upstox()
# ---------------------------------------------------------------------------

def fetch_market_day_info(state: dict) -> None:
    """
    Populate state["system"]["market_day"] with today's trading-day status and timings.
    Safe to call unconditionally — errors are caught and logged; fallback values are used.
    """
    from loguru import logger
    log = logger.bind(module="CAL")

    cal_cfg  = state.get("config", {}).get("market_calendar", {})
    enabled  = cal_cfg.get("enabled", True)
    exchange = cal_cfg.get("exchange", "NFO")
    timeout  = cal_cfg.get("api_timeout_seconds", 10)
    fallback = cal_cfg.get("fallback_to_config_on_error", True)

    today_ist = datetime.now(IST)
    today_str = today_ist.strftime("%Y-%m-%d")

    # Default: fill with config fallback values before any API call
    cfg_open  = state.get("config", {}).get("timing", {}).get("market_open",  _FALLBACK_OPEN)
    cfg_close = state.get("config", {}).get("timing", {}).get("market_close", _FALLBACK_CLOSE)

    result = {
        "is_trading_day":  True,
        "reason":          "TRADING_DAY",
        "open_time":       cfg_open,
        "close_time":      cfg_close,
        "holiday_name":    None,
        "api_used":        False,
        "fetched_at":      today_ist.timestamp(),
    }

    # ── Step 1: weekend guard (no API needed) ─────────────────────────────────
    if today_ist.weekday() >= 5:  # 5 = Saturday, 6 = Sunday
        result.update(is_trading_day=False, reason="WEEKEND")
        _store(state, result)
        log.warning(f"Market Calendar: TODAY IS A {['SATURDAY','SUNDAY'][today_ist.weekday()-5]} — no trading session")
        return

    if not enabled:
        _store(state, result)
        log.info("Market Calendar: API check disabled — assuming TRADING_DAY with config timings")
        return

    headers = state.get("config", {}).get("headers", {})
    if not headers.get("Authorization"):
        log.warning("Market Calendar: no auth token available — using config timings")
        _store(state, result)
        return

    # ── Step 2: holiday check ─────────────────────────────────────────────────
    holiday_name = _check_holiday(today_str, exchange, headers, timeout, log)
    if holiday_name is not None:
        result.update(is_trading_day=False, reason="HOLIDAY",
                      holiday_name=holiday_name, api_used=True)
        _store(state, result)
        log.warning(f"Market Calendar: TODAY IS A HOLIDAY ({holiday_name}) — no trading session")
        return

    # ── Step 3: timings fetch ─────────────────────────────────────────────────
    timings = _fetch_timings(today_str, exchange, headers, timeout, log)
    if timings is None:
        # Timings API returned nothing for NFO → treat as holiday / no session
        if fallback:
            result.update(api_used=True)   # API was called; use config times
            log.warning(f"Market Calendar: {exchange} not found in timings response — using config times; assuming TRADING_DAY")
        else:
            result.update(is_trading_day=False, reason="HOLIDAY", api_used=True)
            log.warning(f"Market Calendar: {exchange} absent from timings response — marking as NO SESSION")
    else:
        open_str, close_str = timings
        result.update(
            open_time=open_str,
            close_time=close_str,
            api_used=True,
        )
        log.success(
            f"Market Calendar: TRADING_DAY  |  {exchange} session "
            f"{open_str} – {close_str}  (from Upstox API)"
        )

    _store(state, result)


# ---------------------------------------------------------------------------
# Convenience accessors used by utilities.is_market_active()
# ---------------------------------------------------------------------------

def is_trading_day(state: dict) -> bool:
    """
    Returns True if today is a valid trading day.
    If ignore_market_day=True in config, always returns True.
    """
    cal_cfg = state.get("config", {}).get("market_calendar", {})
    if cal_cfg.get("ignore_market_day", False):
        return True
    return state.get("system", {}).get("market_day", {}).get("is_trading_day", True)


def get_market_timings(state: dict) -> Tuple[str, str]:
    """
    Returns (open_time, close_time) as 'HH:MM:SS' strings.
    If use_api_timings=False, returns the configured values directly.
    """
    cal_cfg = state.get("config", {}).get("market_calendar", {})
    mkt     = state.get("system", {}).get("market_day", {})

    cfg_open  = state.get("config", {}).get("timing", {}).get("market_open",  _FALLBACK_OPEN)
    cfg_close = state.get("config", {}).get("timing", {}).get("market_close", _FALLBACK_CLOSE)

    if not cal_cfg.get("use_api_timings", True) or not mkt.get("api_used", False):
        return cfg_open, cfg_close

    return mkt.get("open_time", cfg_open), mkt.get("close_time", cfg_close)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _check_holiday(
    date_str: str,
    exchange: str,
    headers: dict,
    timeout: int,
    log,
) -> Optional[str]:
    """
    Returns holiday description string if exchange is closed today, else None.
    Returns None on any API error (safe fallback = assume trading day).
    """
    try:
        resp = requests.get(
            _HOLIDAYS_URL.format(date=date_str),
            headers=headers,
            timeout=timeout,
        )
        if resp.status_code != 200:
            log.debug(f"Market Calendar holidays API: HTTP {resp.status_code} — skipping holiday check")
            return None
        data = resp.json().get("data", [])
        for entry in data:
            if entry.get("date") == date_str:
                if exchange in entry.get("closed_exchanges", []):
                    return entry.get("description", "Market Holiday")
        return None
    except Exception as exc:
        log.debug(f"Market Calendar holidays API error: {exc}")
        return None


def _fetch_timings(
    date_str: str,
    exchange: str,
    headers: dict,
    timeout: int,
    log,
) -> Optional[Tuple[str, str]]:
    """
    Returns (open_str, close_str) in 'HH:MM:SS' format for the given exchange,
    or None if the exchange is not present in the response.
    """
    try:
        resp = requests.get(
            _TIMINGS_URL.format(date=date_str),
            headers=headers,
            timeout=timeout,
        )
        if resp.status_code != 200:
            log.debug(f"Market Calendar timings API: HTTP {resp.status_code}")
            return None
        entries = resp.json().get("data", [])
        for entry in entries:
            if entry.get("exchange") == exchange:
                start_ms = entry.get("start_time")
                end_ms   = entry.get("end_time")
                if start_ms and end_ms:
                    open_str  = _epoch_ms_to_ist_time(start_ms)
                    close_str = _epoch_ms_to_ist_time(end_ms)
                    return open_str, close_str
        return None
    except Exception as exc:
        log.debug(f"Market Calendar timings API error: {exc}")
        return None


def _epoch_ms_to_ist_time(epoch_ms: int) -> str:
    """Convert epoch milliseconds to IST time string 'HH:MM:SS'."""
    dt = datetime.fromtimestamp(epoch_ms / 1000, tz=IST)
    return dt.strftime("%H:%M:%S")


def _store(state: dict, result: dict) -> None:
    with state["locks"]["system"]:
        state["system"]["market_day"] = result
