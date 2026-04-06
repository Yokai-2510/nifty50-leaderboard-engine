import getpass
import os
import time
from urllib.parse import parse_qs, urlparse, quote

import pyotp
from playwright.sync_api import sync_playwright


def _read_required(name: str, prompt_text: str, *, secret: bool = False, default: str = "") -> str:
    value = os.getenv(name, "").strip() or default
    if value:
        return value
    value = getpass.getpass(prompt_text).strip() if secret else input(prompt_text).strip()
    if not value:
        raise RuntimeError(f"{name} is required")
    return value


def _read_config() -> tuple[str, str, str, str, str]:
    return (
        _read_required("UPSTOX_API_KEY", "Enter UPSTOX_API_KEY: "),
        _read_required("UPSTOX_REDIRECT_URI", "Enter UPSTOX_REDIRECT_URI: ", default="https://www.yokai2510.com"),
        _read_required("UPSTOX_MOBILE_NO", "Enter UPSTOX_MOBILE_NO: "),
        _read_required("UPSTOX_TOTP_KEY", "Enter UPSTOX_TOTP_KEY: ", secret=True),
        _read_required("UPSTOX_PIN", "Enter UPSTOX_PIN: ", secret=True),
    )

def run_visible_auth():
    api_key, redirect_uri, mobile_no, totp_key, pin = _read_config()
    redirect_enc = quote(redirect_uri, safe="")
    login_url = "https://api.upstox.com/v2/login/authorization/dialog"
    auth_url = f"{login_url}?response_type=code&client_id={api_key}&redirect_uri={redirect_enc}"

    auth_code = None
    
    def handle_request(request):
        nonlocal auth_code
        if auth_code is None and redirect_uri in request.url and "code=" in request.url:
            parsed = parse_qs(urlparse(request.url).query)
            auth_code = parsed.get("code", [None])[0]

    with sync_playwright() as p:
        # headless=False so you can see what is going wrong
        browser = p.chromium.launch(
            headless=False,
            args=[
                "--disable-web-security",
                "--no-sandbox",
                "--disable-blink-features=AutomationControlled",
                "--start-maximized"
            ]
        )
        context = browser.new_context(ignore_https_errors=True, no_viewport=True)
        page = context.new_page()
        page.on("request", handle_request)

        try:
            print("[1] Navigating to auth URL...")
            page.goto(auth_url, wait_until="domcontentloaded", timeout=60000)
            
            print("[2] Waiting for Mobile Number input (#mobileNum)...")
            page.wait_for_selector("#mobileNum", state="visible", timeout=30000)
            page.locator("#mobileNum").fill(mobile_no)
            time.sleep(1) # Pause to observe
            
            print("[3] Clicking 'Get OTP' button...")
            page.get_by_role("button", name="Get OTP").click()
            
            print("[4] Waiting for OTP input (#otpNum)...")
            page.wait_for_selector("#otpNum", timeout=30000)
            
            otp = pyotp.TOTP(totp_key).now()
            print(f"[*] Entering OTP: {otp}")
            page.locator("#otpNum").fill(otp)
            time.sleep(1) # Pause to observe
            
            print("[5] Clicking 'Continue' button after OTP...")
            page.get_by_role("button", name="Continue").click()

            print("[6] Waiting for PIN input (type='password')...")
            # The wait_for_selector or fill here is likely what's failing if frontend changed
            page.wait_for_selector("input[type='password']", timeout=30000)
            page.get_by_label("Enter 6-digit PIN").fill(pin)
            time.sleep(1) # Pause to observe
            
            print("[7] Clicking 'Continue' button after PIN...")
            page.get_by_role("button", name="Continue").click()
            
            print("[8] Waiting for 10 seconds to allow redirect to capture auth token...")
            page.wait_for_timeout(10000) 
            
            if auth_code is None and redirect_uri in page.url and "code=" in page.url:
                parsed = parse_qs(urlparse(page.url).query)
                auth_code = parsed.get("code", [None])[0]

            if getattr(page, 'url', None):
                print(f"Final URL: {page.url}")

        except Exception as e:
            print("\n============== AUTOMATION FAILED ==============")
            print(f"Exception: {e}")
            print("===============================================")
            print("Leaving browser open for 60 seconds so you can inspect the DOM (F12) to see what changed.")
            time.sleep(60) 
            raise
        finally:
            context.close()
            browser.close()

    if auth_code:
        print(f"\nSUCCESS! Auth Code: {auth_code}")
    else:
        print("\nFAILED: Did not capture auth code in time.")

if __name__ == "__main__":
    run_visible_auth()
