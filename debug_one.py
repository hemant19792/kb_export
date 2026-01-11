from playwright.sync_api import sync_playwright

AUTH_STATE_FILE = "auth_state.json"
TEST_URL = "https://support.glassbox.com/s/article/AbouttheMobileSDK669911ed57e99"

with sync_playwright() as p:
    browser = p.chromium.launch(headless=False)  # visible browser for debugging
    context = browser.new_context(storage_state=AUTH_STATE_FILE)
    page = context.new_page()

    page.goto(TEST_URL, wait_until="domcontentloaded", timeout=120000)
    page.wait_for_timeout(5000)

    print("Final URL:", page.url)
    print("Title:", page.title())

    # Useful: see if you’re on a login page
    html_snip = page.content()
    print("Contains 'login'?", "login" in html_snip.lower())

    input("If the page looks correct, press Enter to close...")
    browser.close()
