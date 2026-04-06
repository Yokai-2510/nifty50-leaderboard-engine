import os
import time
from datetime import datetime
from urllib.parse import parse_qs, urlparse, quote

from playwright.sync_api import sync_playwright


def _read_config() -> tuple[str, str]:
    api_key = os.getenv("UPSTOX_API_KEY", "").strip()
    redirect_uri = os.getenv("UPSTOX_REDIRECT_URI", "https://www.yokai2510.com").strip()

    if not api_key:
        api_key = input("Enter UPSTOX_API_KEY: ").strip()
    if not redirect_uri:
        raise RuntimeError("UPSTOX_REDIRECT_URI is required")

    return api_key, redirect_uri

def run_manual_record():
    api_key, redirect_uri = _read_config()
    redirect_enc = quote(redirect_uri, safe="")
    login_url = "https://api.upstox.com/v2/login/authorization/dialog"
    auth_url = f"{login_url}?response_type=code&client_id={api_key}&redirect_uri={redirect_enc}"

    log_entries = []

    def log(category, msg):
        ts = datetime.now().strftime("%H:%M:%S")
        entry = f"[{ts}] [{category}] {msg}"
        log_entries.append(entry)
        print(entry)

    auth_code = None
    
    def on_request(request):
        nonlocal auth_code
        url = request.url
        if not any(ext in url for ext in [".png", ".jpg", ".css", ".woff", ".js", ".svg"]):
            log("REQUEST", f"{request.method} {url[:100]}...")
            if auth_code is None and redirect_uri in url and "code=" in url:
                parsed = parse_qs(urlparse(url).query)
                auth_code = parsed.get("code", [None])[0]

    with sync_playwright() as p:
        browser = p.chromium.launch(
            headless=False,
            args=["--start-maximized", "--disable-web-security", "--disable-blink-features=AutomationControlled"]
        )
        context = browser.new_context(ignore_https_errors=True, no_viewport=True)
        page = context.new_page()
        page.on("request", on_request)

        log("START", "Navigating to Upstox login page...")
        page.goto(auth_url, wait_until="domcontentloaded", timeout=60000)
        
        print("\n" + "=" * 60)
        print("  LOGIN MANUALLY IN THE BROWSER.")
        print("  I will scan the page every 3 seconds to record all inputs and buttons.")
        print("  Complete your login, and I will capture the auth token if successful.")
        print("=" * 60 + "\n")

        start = time.time()
        timeout_secs = 300 # Wait up to 5 minutes for user
        last_dom_hash = ""

        while auth_code is None and (time.time() - start) < timeout_secs:
            try:
                # Check current URL explicitly just in case network tracking failed
                current_url = page.url
                if redirect_uri in current_url and "code=" in current_url:
                    parsed = parse_qs(urlparse(current_url).query)
                    auth_code = parsed.get("code", [None])[0]
                    if auth_code:
                        log("CAPTURE", f"Auth code from URL: {auth_code}")
                        break

                # Inspect DOM structure
                inputs = page.query_selector_all("input")
                buttons = page.query_selector_all("button")
                
                dom_elements = []
                for inp in inputs:
                    attrs = {"id": inp.get_attribute("id"), "type": inp.get_attribute("type"), "name": inp.get_attribute("name"), "placeholder": inp.get_attribute("placeholder")}
                    dom_elements.append(f"INPUT {attrs}")
                for btn in buttons:
                    dom_elements.append(f"BUTTON text='{btn.inner_text().strip()[:20]}' type='{btn.get_attribute('type')}' id='{btn.get_attribute('id')}'")
                
                # Only log if the structure of inputs/buttons changed
                current_dom_hash = str(dom_elements)
                if current_dom_hash != last_dom_hash:
                    log("DOM_UPDATE", f"Found {len(inputs)} inputs and {len(buttons)} buttons:")
                    for el in dom_elements:
                        log("DOM_ELEMENT", el)
                    last_dom_hash = current_dom_hash

                page.wait_for_timeout(3000)
            except Exception as e:
                log("POLL_ERR", f"Error querying DOM (maybe page navigating): {e}")
                time.sleep(1)

        try:
            context.close()
            browser.close()
        except:
            pass

    log_path = f"upstox_manual_login_record_{datetime.now().strftime('%Y%m%d_%H%M%S')}.txt"
    with open(log_path, "w", encoding="utf-8") as f:
        f.write("\n".join(log_entries))
    print(f"\n[OK] Recording saved to {log_path}. Please share this file if you need help analyzing why auth broke!")
    
    if auth_code:
        print(f"\nSUCCESS! Auth Code: {auth_code}")

if __name__ == "__main__":
    run_manual_record()
