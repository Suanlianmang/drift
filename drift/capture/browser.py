"""
capture/browser.py — every headless-browser job in drift, through Playwright.

screenshot() loads a page, applies --class / --js, and saves a PNG of the
viewport or of one element. Playwright's own Chromium is used; it is
downloaded once by `playwright install chromium` (install.sh does this).
"""

from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

# How long to wait for fetches / module scripts after the load event. The
# dashboard renders from API calls, so "load" alone is too early.
SETTLE_MS = 5000

_ADD_CLASS = "([sel, cls]) => { const el = document.querySelector(sel); if (el) el.classList.add(cls); }"


def screenshot(url: str, out: Path, width: int, height: int, *,
               selector: str | None = None, js: str | None = None,
               classes: list[str] | None = None, timeout_ms: int = 30000) -> str | None:
    """Capture `url` into `out`. Returns an error message, or None on success.

    classes: "SELECTOR:CLASS" strings, each adds CLASS to the first match.
    selector: capture only that element's box instead of the viewport.
    """
    try:
        with sync_playwright() as pw:
            browser = pw.chromium.launch()
            try:
                page = browser.new_page(viewport={"width": width, "height": height})
                page.goto(url, wait_until="load", timeout=timeout_ms)
                try:
                    page.wait_for_load_state("networkidle", timeout=SETTLE_MS)
                except PlaywrightTimeout:
                    pass  # a long-lived connection (SSE) never goes idle: capture anyway
                for spec in classes or []:
                    if ":" in spec:
                        page.evaluate(_ADD_CLASS, spec.split(":", 1))
                if js:
                    page.evaluate(js)
                if selector:
                    target = page.locator(selector).first
                    if target.count() == 0:
                        return f"Error: no element matches {selector!r}."
                    target.screenshot(path=str(out), timeout=timeout_ms)
                else:
                    page.screenshot(path=str(out))
            finally:
                browser.close()
    except PlaywrightError as exc:
        message = str(exc).strip().splitlines()[0] if str(exc).strip() else type(exc).__name__
        if "Executable doesn't exist" in str(exc):
            message = "Playwright's Chromium is not installed. Run: playwright install chromium"
        return f"Error: {message}"
    return None
