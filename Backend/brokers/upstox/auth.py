"""
brokers.upstox.auth — pure Upstox OAuth2 API functions.

No state dict is accepted or mutated here.
All functions take explicit literal arguments and return data directly.
State-aware orchestration lives in utils/upstox_auth.py.

URL constants:
  _LOGIN_URL — Upstox OAuth authorization dialog.
  _TOKEN_URL — Upstox token exchange endpoint.

API: Token exchange — POST /login/authorization/token
  Request (form-encoded):
    code          : str  — authorization code from redirect
    client_id     : str  — API key
    client_secret : str  — API secret
    redirect_uri  : str  — registered redirect URI
    grant_type    : "authorization_code"

  Response (200 OK):
    {
      "status": "success",
      "data": {
        "access_token": "<JWT>",
        "token_type":   "Bearer",
        "expires_in":   86400,
        "scope":        "orders holdings ...",
        "user_id":      "USER123"
      }
    }

Cache file format (data/cache/access_token.json):
  {
    "access_token":    "<JWT>",
    "created_at_ist":  "2025-01-01 09:00:00",
    "valid_until_ist": "2025-01-02 03:30:00"
  }

Functions:
  load_token_cache          — read and parse access_token.json; returns dict or None.
  is_token_valid            — check valid_until_ist vs now; returns bool.
  fetch_auth_code           — Playwright browser automation → returns auth_code str.
  exchange_code_for_token   — POST token exchange → returns access_token str.
  save_token_cache          — write token + expiry to cache file.
  test                      — standalone: validates cached token, prints status.
"""

import json
from pathlib import Path
from datetime import datetime, timedelta, time as dt_time
from zoneinfo import ZoneInfo
from urllib.parse import parse_qs, urlparse, quote
from typing import Dict, Any, Optional

import pyotp
import requests
from playwright.sync_api import sync_playwright
from loguru import logger


# ---------------------------------------------------------------------------
# URL constants
# ---------------------------------------------------------------------------

_LOGIN_URL = "https://api.upstox.com/v2/login/authorization/dialog"
_TOKEN_URL = "https://api-v2.upstox.com/login/authorization/token"


# ---------------------------------------------------------------------------
# Token cache helpers
# ---------------------------------------------------------------------------

def load_token_cache(cache_path: Path) -> Optional[Dict[str, Any]]:
    """Read and parse access_token.json. Returns dict or None on failure."""
    try:
        with open(cache_path, "r") as f:
            return json.load(f)
    except Exception:
        return None


def is_token_valid(cache: Dict[str, Any]) -> bool:
    """Return True if the cached token has a valid valid_until_ist in the future."""
    if not cache or "access_token" not in cache:
        return False
    valid_until_str = cache.get("valid_until_ist")
    if not valid_until_str:
        return False
    try:
        ist = ZoneInfo("Asia/Kolkata")
        valid_until = datetime.strptime(valid_until_str, "%Y-%m-%d %H:%M:%S").replace(tzinfo=ist)
        now_ist = datetime.now(ist)
        return now_ist < valid_until
    except Exception:
        return False


def save_token_cache(cache_path: Path, token: str, reset_time: str = "03:30") -> None:
    """
    Write token + computed expiry to cache_path.

    Args:
        cache_path : path to access_token.json.
        token      : access token string.
        reset_time : next-day reset time in "HH:MM" format (default "03:30").
    """
    ist = ZoneInfo("Asia/Kolkata")
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    valid_until = _compute_valid_until_ist(reset_time)
    now_ist = datetime.now(ist)
    with open(cache_path, "w") as f:
        json.dump({
            "access_token":    token,
            "created_at_ist":  now_ist.strftime("%Y-%m-%d %H:%M:%S"),
            "valid_until_ist": valid_until.strftime("%Y-%m-%d %H:%M:%S"),
        }, f, indent=2)


def _compute_valid_until_ist(reset_time_str: str) -> datetime:
    ist         = ZoneInfo("Asia/Kolkata")
    hh, mm      = reset_time_str.split(":")
    reset_t     = dt_time(int(hh), int(mm), 0)
    now_ist     = datetime.now(ist)
    today_reset = datetime.combine(now_ist.date(), reset_t, tzinfo=ist)
    return today_reset if now_ist < today_reset else today_reset + timedelta(days=1)


# ---------------------------------------------------------------------------
# Playwright-based authorization code fetch
# ---------------------------------------------------------------------------

def fetch_auth_code(creds: Dict[str, Any], auth_cfg: Dict[str, Any]) -> str:
    """
    Open a Playwright browser, perform Upstox login, and capture the auth code.

    Retries up to 3 times with backoff on failure. Saves a debug screenshot
    on each failed attempt so the failure reason can be diagnosed.

    Args:
        creds    : dict with keys api_key, redirect_uri, mobile_no, totp_key, pin.
        auth_cfg : dict with optional keys headless (bool), playwright_args (list),
                   login_url (str override).

    Returns:
        Authorization code string.

    Raises:
        RuntimeError if the code cannot be captured after all retries.
    """
    log = logger.bind(module="AUTH")
    max_retries = auth_cfg.get("max_retries", 3)
    last_error  = None

    for attempt in range(1, max_retries + 1):
        try:
            code = _do_fetch_auth_code(creds, auth_cfg, attempt, log)
            return code
        except Exception as e:
            last_error = e
            log.warning(f"Auth attempt {attempt}/{max_retries} failed: {e}")
            if attempt < max_retries:
                import time
                wait = 5 * attempt
                log.info(f"Retrying in {wait}s...")
                time.sleep(wait)

    raise RuntimeError(f"Failed after {max_retries} attempts: {last_error}")


def _do_fetch_auth_code(
    creds:    Dict[str, Any],
    auth_cfg: Dict[str, Any],
    attempt:  int,
    log,
) -> str:
    """Single auth attempt. Raises on failure."""
    api_key         = creds["api_key"]
    redirect_uri    = creds["redirect_uri"]
    redirect_enc    = quote(redirect_uri, safe="")
    login_url       = auth_cfg.get("login_url", _LOGIN_URL)
    headless        = auth_cfg.get("headless", True)
    playwright_args = auth_cfg.get("playwright_args", [])
    auth_url        = (
        f"{login_url}?response_type=code"
        f"&client_id={api_key}&redirect_uri={redirect_enc}"
    )
    auth_code = None

    def handle_request(request):
        nonlocal auth_code
        if auth_code is None and redirect_uri in request.url and "code=" in request.url:
            parsed    = parse_qs(urlparse(request.url).query)
            auth_code = parsed.get("code", [None])[0]

    with sync_playwright() as p:
        browser = p.chromium.launch(headless=headless, args=playwright_args)
        context = browser.new_context(ignore_https_errors=True)
        page    = context.new_page()
        page.on("request", handle_request)

        try:
            page.goto(auth_url, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_selector("#mobileNum", state="visible", timeout=30000)
            page.locator("#mobileNum").fill(creds["mobile_no"])
            page.get_by_role("button", name="Get OTP").click()
            page.wait_for_selector("#otpNum", timeout=30000)

            otp = pyotp.TOTP(creds["totp_key"]).now()
            page.locator("#otpNum").fill(otp)
            page.get_by_role("button", name="Continue").click()

            page.wait_for_selector("input[type='password']", timeout=30000)
            page.get_by_label("Enter 6-digit PIN").fill(creds["pin"])
            page.get_by_role("button", name="Continue").click()
            page.wait_for_timeout(5000)

            if auth_code is None and redirect_uri in page.url and "code=" in page.url:
                parsed    = parse_qs(urlparse(page.url).query)
                auth_code = parsed.get("code", [None])[0]
        except Exception as e:
            # Save debug screenshot so we can see what the page showed
            try:
                ss_dir = Path(__file__).parent.parent.parent / "data" / "cache"
                ss_dir.mkdir(parents=True, exist_ok=True)
                ss_path = ss_dir / f"auth_fail_attempt{attempt}.png"
                page.screenshot(path=str(ss_path), full_page=True)
                log.info(f"Debug screenshot saved: {ss_path}")
            except Exception:
                pass
            raise
        finally:
            context.close()
            browser.close()

    if not auth_code:
        raise RuntimeError("Failed to capture authorization code")

    log.debug(f"Authorization code obtained (attempt {attempt})")
    return auth_code


# ---------------------------------------------------------------------------
# Token exchange — pure REST call
# ---------------------------------------------------------------------------

def exchange_code_for_token(
    creds:     Dict[str, Any],
    auth_code: str,
    token_url: str = _TOKEN_URL,
) -> str:
    """
    Exchange an authorization code for an access token.

    Args:
        creds      : dict with api_key, api_secret, redirect_uri.
        auth_code  : authorization code string from fetch_auth_code().
        token_url  : token endpoint URL (default _TOKEN_URL).

    Returns:
        Access token string.

    Raises:
        RuntimeError if no token is returned.
    """
    log = logger.bind(module="AUTH")

    headers = {
        "accept":       "application/json",
        "Api-Version":  "2.0",
        "Content-Type": "application/x-www-form-urlencoded",
    }
    payload = {
        "code":          auth_code,
        "client_id":     creds["api_key"],
        "client_secret": creds["api_secret"],
        "redirect_uri":  creds["redirect_uri"],
        "grant_type":    "authorization_code",
    }

    response = requests.post(token_url, headers=headers, data=payload, timeout=30)
    response.raise_for_status()

    data  = response.json()
    token = data.get("access_token") or data.get("data", {}).get("access_token")
    if not token:
        raise RuntimeError("No access_token in response")

    log.debug("Access token obtained")
    return token


# ---------------------------------------------------------------------------
# Standalone test
# ---------------------------------------------------------------------------

def test() -> None:
    """
    Standalone test: reads cached token and validates it.
    Run directly:  python -m brokers.upstox.auth
    """
    import sys

    cache_path = Path("data/cache/access_token.json")
    if not cache_path.exists():
        print("[auth] No cached token found at data/cache/access_token.json")
        sys.exit(1)

    cache = load_token_cache(cache_path)
    if not cache:
        print("[auth] Failed to parse cache file")
        sys.exit(1)

    valid = is_token_valid(cache)
    print(f"[auth] Token present  : {'access_token' in cache}")
    print(f"[auth] Created at IST : {cache.get('created_at_ist', 'N/A')}")
    print(f"[auth] Valid until IST: {cache.get('valid_until_ist', 'N/A')}")
    print(f"[auth] Is valid now   : {valid}")

    if valid:
        token = cache["access_token"]
        print(f"[auth] Token prefix   : {token[:30]}...")
    else:
        print("[auth] Token has expired — fresh auth required")


if __name__ == "__main__":
    test()
