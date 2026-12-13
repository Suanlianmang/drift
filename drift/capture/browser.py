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
from pathlib import Path

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page
from playwright.sync_api import TimeoutError as PlaywrightTimeout
from playwright.sync_api import sync_playwright

from drift.analysis.inspect import (ELEMENTS_MAX, STYLE_PROPS, Box, ElementFacts, FailedRequest,
                                    PageFacts)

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


# Measures every visible element under <body>. Returns raw dicts that _facts()
# turns into PageFacts. `args` = {selectors, props, cap, styleProps}.
_PROBE = r"""
(args) => {
  const tappableSel = "a[href], button, select, textarea, input:not([type=hidden]), [role=button], [onclick]";
  const label = (el) => el.tagName.toLowerCase() + (el.id ? "#" + el.id : "")
    + [...el.classList].slice(0, 2).map((c) => "." + c).join("");
  const pathOf = (el) => {
    const parts = [];
    for (let n = el; n && n.nodeType === 1 && parts.length < 4; n = n.parentElement) parts.unshift(label(n));
    return parts.join(" > ");
  };
  const ownText = (el) => {
    let text = "";
    for (const n of el.childNodes) if (n.nodeType === 3) text += n.nodeValue;
    return text.replace(/\s+/g, " ").trim().slice(0, 60);
  };
  const background = (el) => {
    for (let n = el; n; n = n.parentElement) {
      const bg = getComputedStyle(n).backgroundColor;
      if (bg && bg !== "transparent" && !/,\s*0\)$/.test(bg)) return bg;
    }
    return "rgb(255, 255, 255)";
  };
  const selected = new Set();
  const unmatched = [];
  const invalid = [];
  for (const s of args.selectors) {
    let found;
    try { found = document.querySelectorAll(s); } catch { invalid.push(s); continue; }
    if (found.length === 0) unmatched.push(s);
    for (const el of found) selected.add(el);
  }
  if (invalid.length) return { invalid };
  const index = new Map();
  const elements = [];
  let truncated = false;
  const all = [document.body, ...document.body.querySelectorAll("*")];
  for (const el of all) {
    if (!el) continue;
    const cs = getComputedStyle(el);
    const rect = el.getBoundingClientRect();
    if (!(rect.width > 0 && rect.height > 0) || cs.visibility === "hidden") continue;
    if (elements.length >= args.cap) { truncated = true; break; }
    let parent = null;
    for (let n = el.parentElement; n; n = n.parentElement) if (index.has(n)) { parent = index.get(n); break; }
    const key = el.getAttribute("data-drift");
    const row = key !== null || selected.has(el);
    const styles = {};
    if (row) for (const prop of [...args.styleProps, ...args.props]) styles[prop] = cs.getPropertyValue(prop);
    index.set(el, elements.length);
    elements.push({
      index: elements.length, parent, path: pathOf(el), key, text: ownText(el),
      box: { x: rect.x + scrollX, y: rect.y + scrollY, w: rect.width, h: rect.height },
      scroll_w: el.scrollWidth, client_w: el.clientWidth, scroll_h: el.scrollHeight, client_h: el.clientHeight,
      overflow_x: cs.overflowX, overflow_y: cs.overflowY, text_overflow: cs.textOverflow, position: cs.position,
      color: cs.color, background: background(el),
      font_size_px: parseFloat(cs.fontSize), font_weight: parseInt(cs.fontWeight, 10) || 400,
      tappable: el.matches(tappableSel), row, styles,
    });
  }
  return { page_scroll_width: document.documentElement.scrollWidth, elements, truncated, unmatched };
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


def _open(url: str, width: int, height: int, timeout_ms: int, watch=None) -> Page:
    """A new page at `url`, settled. The caller closes it.

    watch: called with the new page before navigation, to attach listeners.
    """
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
            if watch is not None:
                watch(page)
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


_IGNORED_URL_PARTS = ("/sse/reload", "/favicon.ico")
_IGNORED_CONSOLE_PREFIX = "Failed to load resource"  # the same failure is already a `request` issue


def _open_page_watched(url: str, width: int, height: int, timeout_ms: int) -> tuple[Page, list, list]:
    """_open() with console errors and failed requests recorded from before navigation."""
    console: list[str] = []
    failed: list[FailedRequest] = []

    def on_console(msg) -> None:
        if msg.type == "error" and not msg.text.startswith(_IGNORED_CONSOLE_PREFIX):
            console.append(msg.text)

    def on_response(response) -> None:
        if response.status >= 400 and not any(part in response.url for part in _IGNORED_URL_PARTS):
            failed.append(FailedRequest(response.url, str(response.status)))

    def on_request_failed(request) -> None:
        reason = request.failure or "request failed"
        closed = "ERR_ABORTED" in reason or "closed" in reason.lower()
        if not closed and not any(part in request.url for part in _IGNORED_URL_PARTS):
            failed.append(FailedRequest(request.url, reason))

    def watch(page: Page) -> None:
        page.on("console", on_console)
        page.on("pageerror", lambda exc: console.append(str(exc)))
        page.on("response", on_response)
        page.on("requestfailed", on_request_failed)

    page = _open(url, width, height, timeout_ms, watch=watch)
    return page, console, failed


def _facts(raw: dict, width: int, height: int, console: list, failed: list) -> PageFacts:
    elements = tuple(
        ElementFacts(**{**e, "box": Box(**e["box"])}) for e in raw["elements"]
    )
    return PageFacts(
        width=width, height=height, page_scroll_width=int(raw["page_scroll_width"]),
        elements=elements, truncated=bool(raw["truncated"]), unmatched=tuple(raw["unmatched"]),
        console=tuple(console), failed=tuple(failed),
    )


def inspect_page(url: str, width: int, height: int, *, selectors: list[str], props: list[str],
                 js: str | None = None, classes: list[str] | None = None,
                 out: Path | None = None, crop: str | None = None, timeout_ms: int = 30000) -> PageFacts:
    """Measure the page at `url` for drift.analysis.inspect; optionally save a PNG to `out`.

    Raises BrowserError when the page can't load, a --class spec has no ":", a
    selector is invalid, `crop` matches nothing, or the PNG can't be written.
    """
    for spec in classes or []:
        if ":" not in spec:
            raise BrowserError(f"--class {spec!r} needs the form selector:class.")
    page, console, failed = _open_page_watched(url, width, height, timeout_ms)
    try:
        for spec in classes or []:
            page.evaluate(_ADD_CLASS, spec.rsplit(":", 1))
        if js:
            page.evaluate(js)
        raw = page.evaluate(_PROBE, {"selectors": selectors, "props": props, "cap": ELEMENTS_MAX,
                                     "styleProps": list(STYLE_PROPS)})
        if raw.get("invalid"):
            raise BrowserError(f"invalid selector {raw['invalid'][0]!r}.")
        if out is not None:
            _save_png(page, out, crop, timeout_ms)
        return _facts(raw, width, height, console, failed)
    except PlaywrightError as exc:
        raise BrowserError(_reason(exc)) from exc
    finally:
        page.close()


def _save_png(page: Page, out: Path, crop: str | None, timeout_ms: int) -> None:
    try:
        if crop:
            target = page.locator(crop).first
            if target.count() == 0:
                raise BrowserError(f"no element matches {crop!r}.")
            target.screenshot(path=str(out), timeout=timeout_ms)
        else:
            page.screenshot(path=str(out))
    except OSError as exc:
        raise BrowserError(f"can't write {out}: {exc}") from exc
