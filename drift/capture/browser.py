"""
capture/browser.py — every headless-browser job in drift, through Playwright.

screenshot() saves a PNG of a page or one element; var_targets() reports
which elements a page's CSS selectors and inline styles land on. One
Chromium is started on first use and shared for the rest of the process
(`drift lint` over many files pays the launch once). Playwright's own
Chromium is used; `playwright install chromium` downloads it (install.sh
does this).
"""

import atexit

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

# How long to wait for fetches / module scripts after the load event. The
# dashboard renders from API calls, so "load" alone is too early.
SETTLE_MS = 5000

_session = None  # (Playwright, Browser) once started

_ADD_CLASS = "([sel, cls]) => { const el = document.querySelector(sel); if (el) el.classList.add(cls); }"

# For each selector: the elements it matches (null if the browser rejects the
# selector). For each element with a style attribute: its raw style text.
# Each element comes with a short label and its data-drift chain, nearest first.
_VAR_TARGETS = r"""
(selectors) => {
  const label = (el) => el.tagName.toLowerCase() + (el.id ? "#" + el.id : "")
    + [...el.classList].sort().slice(0, 2).map((c) => "." + c).join("");
  const chain = (el) => {
    const keys = [];
    for (let n = el.closest("[data-drift]"); n; n = n.parentElement && n.parentElement.closest("[data-drift]"))
      keys.push(n.getAttribute("data-drift"));
    return keys;
  };
  const info = (el) => ({ element: label(el), chain: chain(el) });
  const matches = {};
  for (const s of selectors) {
    try { matches[s] = [...document.querySelectorAll(s)].map(info); } catch { matches[s] = null; }
  }
  const inline = [...document.querySelectorAll("[style]")].map((el) => ({ style: el.getAttribute("style"), ...info(el) }));
  const keys = [...document.querySelectorAll("[data-drift]")].map((el) => el.getAttribute("data-drift"));
  return { matches, inline, keys };
}
"""


class BrowserError(Exception):
    """The browser could not do the job; str() is a one-line reason."""


def _close() -> None:
    global _session
    if _session is not None:
        playwright, browser = _session
        _session = None
        browser.close()
        playwright.stop()


def _reason(exc: PlaywrightError) -> str:
    text = str(exc).strip()
    if "Executable doesn't exist" in text:
        return "Playwright's Chromium is not installed. Run: playwright install chromium"
    return text.splitlines()[0] if text else type(exc).__name__


def _open(url: str, width: int, height: int, timeout_ms: int) -> Page:
    """A new page at `url`, settled. The caller closes it."""
    global _session
    try:
        if _session is None:
            playwright = sync_playwright().start()
            try:
                _session = (playwright, playwright.chromium.launch())
            except Exception:
                playwright.stop()
                raise
            atexit.register(_close)
        page = _session[1].new_page(viewport={"width": width, "height": height})
        try:
            page.goto(url, wait_until="load", timeout=timeout_ms)
            try:
                page.wait_for_load_state("networkidle", timeout=SETTLE_MS)
            except PlaywrightTimeout:
                pass  # a long-lived connection (SSE) never goes idle: carry on
        except Exception:
            page.close()
            raise
        return page
    except PlaywrightError as exc:
        raise BrowserError(_reason(exc)) from exc


def screenshot(url: str, out, width: int, height: int, *,
               selector: str | None = None, js: str | None = None,
               classes: list[str] | None = None, timeout_ms: int = 30000) -> str | None:
    """Capture `url` into `out`. Returns an error message, or None on success.

    classes: "SELECTOR:CLASS" strings, each adds CLASS to the first match.
    selector: capture only that element's box instead of the viewport.
    """
    try:
        page = _open(url, width, height, timeout_ms)
    except BrowserError as exc:
        return f"Error: {exc}"
    try:
        for spec in classes or []:
            if ":" not in spec:
                return f"Error: --class {spec!r} needs the form selector:class."
            page.evaluate(_ADD_CLASS, spec.rsplit(":", 1))
        if js:
            page.evaluate(js)
        if selector:
            target = page.locator(selector).first
            if target.count() == 0:
                return f"Error: no element matches {selector!r}."
            target.screenshot(path=str(out), timeout=timeout_ms)
        else:
            page.screenshot(path=str(out))
    except PlaywrightError as exc:
        return f"Error: {_reason(exc)}"
    finally:
        page.close()
    return None


def var_targets(url: str, selectors: list[str], timeout_ms: int = 30000) -> dict:
    """{"matches": {selector: [{element, chain}] | None}, "inline": [{style, element, chain}],
    "keys": [data-drift values in document order]}, read from the live page at `url`.

    Raises BrowserError if the page can't be loaded.
    """
    page = _open(url, 1280, 800, timeout_ms)
    try:
        return page.evaluate(_VAR_TARGETS, selectors)
    except PlaywrightError as exc:
        raise BrowserError(_reason(exc)) from exc
    finally:
        page.close()
