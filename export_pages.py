# export_pages.py
# Export secure/internal webpages to BOTH PDF and TXT using Playwright + Python.
# Includes robust handling for SPAs + SSO redirects and fixes the common
# "PDF shows only visible/half screen" issue by expanding scroll containers.
#
# Typical flow:
#   1) Run login_once.py to create auth_state.json (manual SSO in a real browser)
#   2) Put URLs (one per line) into urls.txt
#   3) Run: python export_pages.py
#
# Output:
#   exports/pdf/*.pdf
#   exports/txt/*.txt
#   exports/debug/*.png and *.html for troubleshooting

from pathlib import Path
import re
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeoutError

AUTH_STATE_FILE = "auth_state.json"
URLS_FILE = "urls.txt"

OUT_DIR = Path("exports")
PDF_DIR = OUT_DIR / "pdf"
TXT_DIR = OUT_DIR / "txt"
DBG_DIR = OUT_DIR / "debug"

for d in (PDF_DIR, TXT_DIR, DBG_DIR):
    d.mkdir(parents=True, exist_ok=True)


# Likely "real content" selectors (includes Salesforce Experience/Knowledge patterns)
CONTENT_SELECTORS = [
    "article",
    ".slds-rich-text-editor__output",
    ".forceCommunityRichText",
    ".forceKnowledgeArticle",
    "main",
    "[role='main']",
    "#content",
    ".content",
]

# Likely "real login form" indicators
LOGIN_FORM_SELECTORS = [
    "input[type='password']",
    "form input[type='password']",
    "input[name='username']",
    "input[type='email']",
    "button[type='submit']",
]


def safe_filename(url: str) -> str:
    name = re.sub(r"^https?://", "", url.strip())
    name = re.sub(r"[^\w.-]+", "_", name)
    return name[:180]


def clean_text(text: str) -> str:
    text = text.replace("\r\n", "\n")
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def read_urls() -> list[str]:
    if not Path(URLS_FILE).exists():
        raise SystemExit(f"Missing {URLS_FILE}. Create it with one URL per line.")
    urls = []
    for line in Path(URLS_FILE).read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        urls.append(line)
    if not urls:
        raise SystemExit("No URLs found in urls.txt")
    return urls


def auto_scroll(page, step: int = 900, delay_ms: int = 200):
    page.evaluate(
        """({ step, delay }) => new Promise(resolve => {
            let total = 0;
            const timer = setInterval(() => {
                const height = document.body.scrollHeight;
                window.scrollBy(0, step);
                total += step;
                if (total >= height - window.innerHeight) {
                    clearInterval(timer);
                    resolve();
                }
            }, delay);
        })""",
        {"step": step, "delay": delay_ms},
    )


def any_content_visible(page) -> bool:
    """Return True if any known content selector is visible."""
    for sel in CONTENT_SELECTORS:
        try:
            if page.locator(sel).first.is_visible(timeout=1500):
                return True
        except Exception:
            continue
    return False


def is_really_logged_out(page) -> bool:
    """
    Strong login detection:
    - If content selectors are visible => assume authenticated.
    - Otherwise, treat as logged out only if we also detect a login form
      plus typical login wording in the body.
    """
    if any_content_visible(page):
        return False

    # If no content appears, check for login form/password field
    has_password = False
    try:
        has_password = page.locator("input[type='password']").count() > 0
    except Exception:
        pass

    try:
        body_text = (page.locator("body").inner_text(timeout=2000) or "").lower()
    except Exception:
        body_text = ""

    likely_login_words = any(k in body_text for k in ["sign in", "log in", "single sign-on", "sso"])
    return has_password and likely_login_words


def extract_best_text(page) -> str:
    """
    Extract text from the best-known content container.
    For Salesforce Experience/Knowledge pages, rich-text containers are common.
    Falls back to document.body.innerText.
    """
    return page.evaluate(
        """(selectors) => {
            for (const sel of selectors) {
              const el = document.querySelector(sel);
              if (el && el.innerText && el.innerText.trim().length > 200) {
                return el.innerText;
              }
            }
            return document.body?.innerText || '';
        }""",
        CONTENT_SELECTORS,
    )


def prepare_page_for_print(page):
    """
    Fix 'PDF only shows visible/half screen' by expanding scroll containers and
    ensuring print media uses full content.
    """
    page.emulate_media(media="print")

    page.add_style_tag(
        content="""
        @media print {
          html, body { height: auto !important; overflow: visible !important; }
          * { -webkit-print-color-adjust: exact; print-color-adjust: exact; }
        }
        html, body { height: auto !important; overflow: visible !important; }
        """
    )

    # Expand scrollable containers so print includes full content
    page.evaluate(
        """() => {
          const elems = Array.from(document.querySelectorAll('*'));
          for (const el of elems) {
            const s = getComputedStyle(el);
            const scrollY = (s.overflowY === 'auto' || s.overflowY === 'scroll');
            const scrollX = (s.overflowX === 'auto' || s.overflowX === 'scroll');
            if (scrollY || scrollX) {
              el.style.overflow = 'visible';
              el.style.overflowY = 'visible';
              el.style.overflowX = 'visible';
              el.style.maxHeight = 'none';
              el.style.height = 'auto';
              el.style.maxWidth = 'none';
              el.style.width = 'auto';
            }
          }
        }"""
    )


def wait_for_content_soft(page):
    """
    Soft wait for content containers. Won't raise if selector doesn't appear
    (helps for SPAs and various page types).
    """
    try:
        page.wait_for_selector(
            "article, .slds-rich-text-editor__output, .forceCommunityRichText, .forceKnowledgeArticle, main, [role='main'], #content, .content",
            timeout=20000,
        )
    except PlaywrightTimeoutError:
        pass


def main():
    if not Path(AUTH_STATE_FILE).exists():
        raise SystemExit(f"Missing {AUTH_STATE_FILE}. Run login_once.py first to generate it.")

    urls = read_urls()

    with sync_playwright() as p:
        # Start with headless=False until everything is stable.
        # When you confirm output is good, you can switch to headless=True.
        browser = p.chromium.launch(headless=False)

        context = browser.new_context(
            storage_state=AUTH_STATE_FILE,
            viewport={"width": 1600, "height": 900},
            # If your security setup is picky about UA, uncomment:
            # user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120 Safari/537.36",
        )

        page = context.new_page()

        for url in urls:
            base = safe_filename(url)
            pdf_path = PDF_DIR / f"{base}.pdf"
            txt_path = TXT_DIR / f"{base}.txt"
            dbg_png = DBG_DIR / f"{base}.png"
            dbg_html = DBG_DIR / f"{base}.html"

            print(f"\n➡️  Exporting: {url}")

            try:
                # Avoid networkidle for SPAs; it may never happen.
                page.goto(url, wait_until="domcontentloaded", timeout=120000)

                # Let client-side rendering settle
                page.wait_for_timeout(3000)

                # Soft wait for content containers
                wait_for_content_soft(page)

                # Optional: scroll to trigger lazy loading (safe-try)
                try:
                    auto_scroll(page)
                except Exception:
                    pass

                page.wait_for_timeout(800)

                # Debug artifacts (helps validate what Playwright sees)
                page.screenshot(path=str(dbg_png), full_page=True)
                html = page.content()
                dbg_html.write_text(html, encoding="utf-8")

                # Only stop if we detect a REAL login form + no visible content
                if is_really_logged_out(page):
                    print("❌ Detected real login form (not authenticated).")
                    print(f"   Debug saved: {dbg_png} and {dbg_html}")
                    print("   Fix: re-run login_once.py starting from the SAME exact host as these URLs.")
                    continue

                # --- TXT export ---
                text = clean_text(extract_best_text(page))
                txt_path.write_text(text, encoding="utf-8")
                print(f"✅ TXT saved: {txt_path}")

                # --- PDF export (with scroll-container fix) ---
                prepare_page_for_print(page)
                page.wait_for_timeout(500)

                page.pdf(
                    path=str(pdf_path),
                    format="A4",
                    print_background=True,
                    prefer_css_page_size=True,
                    margin={"top": "12mm", "right": "12mm", "bottom": "12mm", "left": "12mm"},
                )
                print(f"✅ PDF saved: {pdf_path}")

                # polite throttle
                page.wait_for_timeout(400)

            except PlaywrightTimeoutError as e:
                print(f"❌ Timeout: {e}")
                try:
                    page.screenshot(path=str(DBG_DIR / f"{base}_timeout.png"), full_page=True)
                except Exception:
                    pass
            except Exception as e:
                print(f"❌ Error: {e}")
                try:
                    page.screenshot(path=str(DBG_DIR / f"{base}_error.png"), full_page=True)
                except Exception:
                    pass

        browser.close()
        print("\nDone. Output in exports/pdf and exports/txt (debug in exports/debug).")


if __name__ == "__main__":
    main()