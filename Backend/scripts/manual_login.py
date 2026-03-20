"""
manual_login — open Upstox login in a visible browser, let the user do everything manually.

Records every page state, navigation, element, and button encountered.
Captures the auth code from the redirect and exchanges it for an access token.

Usage:
    python scripts/manual_login.py                  # uses credentials.json for api_key/redirect_uri
    python scripts/manual_login.py --record-log     # also saves a detailed DOM/event log to file

What it does:
    1. Opens a VISIBLE Chromium browser to the Upstox OAuth login page
    2. YOU log in manually (type mobile, OTP, PIN — no automation)
    3. Script records every navigation, request, console msg, DOM state
    4. When Upstox redirects after login, script captures the auth code
    5. Exchanges code for access token via REST API
    6. Saves token to data/cache/access_token.json (same cache the service uses)

Run from Backend/ directory:
    cd Backend && python scripts/manual_login.py
"""

import json
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import parse_qs, urlparse, quote
from zoneinfo import ZoneInfo

_IST = ZoneInfo("Asia/Kolkata")
_ROOT = Path(__file__).resolve().parent.parent  # Backend/

# Add paths so we can import project modules
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "modules"))


def _load_creds() -> dict:
    creds_path = _ROOT / "source" / "credentials.json"
    if not creds_path.exists():
        print(f"[ERROR] credentials.json not found at {creds_path}")
        sys.exit(1)
    with open(creds_path, "r") as f:
        data = json.load(f)
    upstox = data.get("upstox", {})
    required = ["api_key", "api_secret", "redirect_uri"]
    for key in required:
        if not upstox.get(key):
            print(f"[ERROR] Missing required credential: upstox.{key}")
            sys.exit(1)
    return upstox


def _build_auth_url(creds: dict) -> str:
    api_key = creds["api_key"]
    redirect_uri = quote(creds["redirect_uri"], safe="")
    return (
        f"https://api.upstox.com/v2/login/authorization/dialog"
        f"?response_type=code&client_id={api_key}&redirect_uri={redirect_uri}"
    )


def _exchange_token(creds: dict, auth_code: str) -> str:
    import requests
    resp = requests.post(
        "https://api-v2.upstox.com/login/authorization/token",
        headers={
            "accept": "application/json",
            "Api-Version": "2.0",
            "Content-Type": "application/x-www-form-urlencoded",
        },
        data={
            "code": auth_code,
            "client_id": creds["api_key"],
            "client_secret": creds["api_secret"],
            "redirect_uri": creds["redirect_uri"],
            "grant_type": "authorization_code",
        },
        timeout=30,
    )
    resp.raise_for_status()
    data = resp.json()
    token = data.get("access_token") or data.get("data", {}).get("access_token")
    if not token:
        print(f"[ERROR] No access_token in response: {json.dumps(data, indent=2)}")
        sys.exit(1)
    return token


def _save_token(token: str) -> None:
    from brokers.upstox.auth import save_token_cache
    cache_path = _ROOT / "data" / "cache" / "access_token.json"
    save_token_cache(cache_path, token, reset_time="03:30")
    print(f"[OK] Token saved to {cache_path}")


def main():
    record_log = "--record-log" in sys.argv

    print("=" * 60)
    print("  UPSTOX MANUAL LOGIN — Browser Recorder")
    print("=" * 60)

    creds = _load_creds()
    auth_url = _build_auth_url(creds)
    redirect_uri = creds["redirect_uri"]

    print(f"\n[INFO] API Key: {creds['api_key'][:10]}...")
    print(f"[INFO] Redirect URI: {redirect_uri}")
    print(f"[INFO] Auth URL: {auth_url[:80]}...")

    log_entries = []

    def log(category: str, msg: str):
        ts = datetime.now(_IST).strftime("%H:%M:%S.%f")[:-3]
        entry = f"[{ts}] [{category}] {msg}"
        log_entries.append(entry)
        print(entry)

    auth_code = None

    def on_request(request):
        nonlocal auth_code
        url = request.url
        # Log significant requests (skip static assets)
        if not any(ext in url for ext in [".png", ".jpg", ".css", ".woff", ".svg", ".ico"]):
            log("REQUEST", f"{request.method} {url[:120]}")
        # Capture auth code from redirect
        if auth_code is None and redirect_uri in url and "code=" in url:
            parsed = parse_qs(urlparse(url).query)
            auth_code = parsed.get("code", [None])[0]
            if auth_code:
                log("CAPTURE", f"Auth code captured from redirect: {auth_code[:20]}...")

    def on_response(response):
        status = response.status
        url = response.url
        if status >= 400 and not any(ext in url for ext in [".png", ".jpg", ".css", ".woff"]):
            log("RESPONSE", f"HTTP {status} — {url[:120]}")

    def on_console(msg):
        if msg.type in ("error", "warning"):
            log("CONSOLE", f"[{msg.type}] {msg.text[:200]}")

    def on_page_error(error):
        log("PAGE_ERR", str(error)[:200])

    def on_navigation(frame):
        if frame == page.main_frame:
            log("NAVIGATE", f"→ {frame.url[:150]}")

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("[ERROR] playwright not installed. Run: pip install playwright && playwright install chromium")
        sys.exit(1)

    print("\n[INFO] Launching browser (visible mode)...")
    print("[INFO] Log in manually. The script will capture the auth code.\n")

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=["--start-maximized"],
        )
        context = browser.new_context(
            ignore_https_errors=True,
            no_viewport=True,
        )
        page = context.new_page()

        # Wire up event listeners
        page.on("request", on_request)
        page.on("response", on_response)
        page.on("console", on_console)
        page.on("pageerror", on_page_error)
        page.on("framenavigated", on_navigation)

        log("START", "Navigating to Upstox login page...")
        page.goto(auth_url, wait_until="domcontentloaded", timeout=60000)
        log("LOADED", f"Page loaded: {page.url[:120]}")

        # Snapshot visible elements
        try:
            inputs = page.query_selector_all("input")
            buttons = page.query_selector_all("button")
            log("DOM", f"Found {len(inputs)} input(s), {len(buttons)} button(s)")
            for inp in inputs:
                attrs = {
                    "id": inp.get_attribute("id"),
                    "name": inp.get_attribute("name"),
                    "type": inp.get_attribute("type"),
                    "placeholder": inp.get_attribute("placeholder"),
                }
                log("INPUT", f"  {attrs}")
            for btn in buttons:
                log("BUTTON", f"  text='{btn.inner_text().strip()[:50]}' type={btn.get_attribute('type')}")
        except Exception as e:
            log("DOM_ERR", f"Could not inspect DOM: {e}")

        # Wait for user to complete login
        print("\n" + "=" * 60)
        print("  LOGIN MANUALLY in the browser window.")
        print("  The script will detect the redirect automatically.")
        print("  Or press Ctrl+C to abort.")
        print("=" * 60 + "\n")

        poll_interval = 0.5
        timeout_secs = 300  # 5 minutes max
        start = time.time()

        while auth_code is None and (time.time() - start) < timeout_secs:
            try:
                # Also check current URL in case request interception missed it
                current_url = page.url
                if redirect_uri in current_url and "code=" in current_url:
                    parsed = parse_qs(urlparse(current_url).query)
                    auth_code = parsed.get("code", [None])[0]
                    if auth_code:
                        log("CAPTURE", f"Auth code from URL: {auth_code[:20]}...")
                        break

                # Periodically snapshot DOM state
                elapsed = time.time() - start
                if int(elapsed) % 10 == 0 and int(elapsed) > 0:
                    try:
                        title = page.title()
                        log("STATE", f"Page title: '{title}' | URL: {current_url[:100]}")
                    except Exception:
                        pass

                page.wait_for_timeout(int(poll_interval * 1000))
            except KeyboardInterrupt:
                log("ABORT", "User cancelled")
                break
            except Exception as e:
                log("POLL_ERR", str(e)[:100])
                time.sleep(1)

        # Clean up browser
        try:
            context.close()
            browser.close()
        except Exception:
            pass

    # Save log if requested
    if record_log:
        log_path = _ROOT / "data" / "cache" / f"login_recording_{datetime.now(_IST).strftime('%Y%m%d_%H%M%S')}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with open(log_path, "w", encoding="utf-8") as f:
            f.write("\n".join(log_entries))
        print(f"\n[LOG] Recording saved to {log_path}")

    if not auth_code:
        print("\n[FAIL] Could not capture auth code. Login timed out or was cancelled.")
        sys.exit(1)

    # Exchange for token
    print(f"\n[INFO] Auth code captured. Exchanging for access token...")
    try:
        token = _exchange_token(creds, auth_code)
        print(f"[OK] Access token obtained: {token[:30]}...")
        _save_token(token)
        print(f"\n[DONE] Token is valid. The trading service can now use it.")
    except Exception as e:
        print(f"[ERROR] Token exchange failed: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
