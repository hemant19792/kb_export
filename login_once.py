from playwright.sync_api import sync_playwright

START_URL = "https://support.glassbox.com/s/article/AbouttheMobileSDK669911ed57e99"
AUTH_STATE_FILE = "auth_state.json"

def main():
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        context = browser.new_context()
        page = context.new_page()

        print("Opening:", START_URL)
        page.goto(START_URL, wait_until="domcontentloaded")

        print("\n✅ Please complete SSO login in the opened browser.")
        print("✅ After you can see a normal page you have access to, come back here and press Enter.\n")
        input("Press Enter to save the session...")

        context.storage_state(path=AUTH_STATE_FILE)
        print(f"\n✅ Saved login session to {AUTH_STATE_FILE}")

        browser.close()

if __name__ == "__main__":
    main()
