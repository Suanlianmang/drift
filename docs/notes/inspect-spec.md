LOCKED INTERFACE SPEC — drift inspect
=====================================

Module: drift/analysis/inspect.py   (new; pure, no browser / DB / file I/O)

Constants:
  STYLE_PROPS = ("display", "font-size", "font-weight", "line-height", "color",
                 "background-color", "padding", "margin", "gap", "border-radius")
  CHECKS = ("page-scroll", "overflow", "clipped", "overlap", "tap-target",
            "contrast", "console", "request")          # report order
  MOBILE_WIDTH_MAX = 600     # capture width <= this -> tap-target check runs
  TAP_MIN_PX = 44
  ELEMENTS_MAX = 2000        # probe cap

Data shapes (all @dataclass(frozen=True)):
  Box:            x: float, y: float, w: float, h: float          [all required; CSS px, page coords]
  ElementFacts:
    index: int               [required] 0-based, document order among collected elements
    parent: int | None       [required] index of nearest collected ancestor; None at top
    path: str                [required] up to 4 levels, "main > div.card > h2" (tag#id.class1.class2)
    key: str | None          [required] own data-drift value, else None
    text: str                [required] own direct text nodes, whitespace-collapsed, <= 60 chars ("" if none)
    box: Box                 [required]
    scroll_w: int, client_w: int, scroll_h: int, client_h: int   [required]
    overflow_x: str, overflow_y: str, text_overflow: str, position: str   [required; computed values]
    color: str               [required] computed "rgb(...)"/"rgba(...)"
    background: str          [required] effective bg: first self-or-ancestor background-color with alpha > 0,
                                        else "rgb(255, 255, 255)"
    font_size_px: float, font_weight: int   [required]
    tappable: bool           [required] a[href], button, select, textarea, input:not([type=hidden]),
                                        [role=button], [onclick]
    row: bool                [required] has data-drift, or matches a --selector
    styles: dict[str, str]   [required] STYLE_PROPS + requested props when row; {} otherwise
  PageFacts:
    width: int, height: int, page_scroll_width: int     [required]
    elements: tuple[ElementFacts, ...]                  [required] visible elements only (w > 0 and h > 0,
                                                                   not visibility:hidden), <= ELEMENTS_MAX
    truncated: bool                                     [required] the cap was hit
    unmatched: tuple[str, ...]                          [required] --selectors that matched nothing
    console: tuple[str, ...]                            [required] console error texts (level "error" + pageerror)
    failed: tuple[FailedRequest, ...]                   [required]
  FailedRequest:  url: str, reason: str                 [required] reason = "404" style status, or failure text
  InspectIssue:   check: str (one of CHECKS), path: str, key: str | None, message: str   [all required]
  ElementRow:     path: str, key: str | None, box: Box, styles: dict[str, str]           [all required]

Public:
  find_issues(facts: PageFacts) -> list[InspectIssue]
    Sorted by CHECKS order, then element index. Rules (1 px tolerance on every comparison):
      page-scroll  page_scroll_width > width + 1 -> one issue, path "document"
      overflow     scroll_w > client_w + 1 or scroll_h > client_h + 1, and that axis' overflow is "visible",
                   and client_w > 0 -> content spills out of the box
                   Only the deepest offender per axis: skipped when a descendant (parent chain) already
                   overflows on that same axis. page-scroll still reports the document; clipped unaffected.
      clipped      same size test, that axis' overflow in {hidden, clip}; or text_overflow == "ellipsis"
                   and scroll_w > client_w + 1 -> content cut off
      overlap      two elements, same parent, both position in {static, relative, sticky}, boxes intersect
                   by > 1 px on both axes -> one issue per pair, on the earlier element, message names the other
      tap-target   facts.width <= MOBILE_WIDTH_MAX, tappable, box.w < TAP_MIN_PX or box.h < TAP_MIN_PX
      contrast     text != "", WCAG ratio of color (alpha-blended over background) vs background
                   < 4.5, or < 3.0 for large text (font_size_px >= 24, or >= 18.66 with weight >= 700);
                   message carries the ratio to 2 decimals. Unparsable color -> no issue for that element.
      console      one issue per console text, path "console"
      request      one issue per failed request, path = its url
    raises: AssertionError on malformed facts (programmer error), never on page content.
  rows(facts: PageFacts) -> list[ElementRow]       elements with row=True, document order

Module: drift/capture/browser.py   (existing; add one public fn)
  inspect_page(url: str, width: int, height: int, *, selectors: list[str], props: list[str],
               js: str | None = None, classes: list[str] | None = None,
               out: Path | None = None, crop: str | None = None, timeout_ms: int = 30000) -> PageFacts
    Order: open page (console + request listeners attached before navigation) -> settle ->
           classes -> js -> probe -> screenshot to `out` when given (`crop`: that element's box only).
    Ignores: /sse/reload, /favicon.ico, requests aborted by page close.
    raises: BrowserError when the page can't load, a --class spec has no ":", a selector is invalid
            (message names it), `crop` matches nothing, or the PNG can't be written.
  The existing screenshot() stays for `screenshot --route`.

Module: drift/cli/cmd_top.py   (existing)
  Command `drift inspect`:
    --type screen|component --id N | --variant-id N     (same rules/errors as screenshot)
    --width W --height H                                  (same defaults: screen type size, else 1280x800)
    --selector SEL (repeatable)  --prop NAME (repeatable)  --js CODE  --class SELECTOR:CLASS (repeatable)
    Result: {"kind": "inspect", "lines": [...], "data": {
              "file": str, "variant_id": int | None, "width": int, "height": int, "elements_css": bool,
              "rows": [ElementRow as dict], "issues": [InspectIssue as dict],
              "unmatched": [str], "truncated": bool}}
    Exit 0 with or without issues; 1 on error (common.error), as lint.
    Server not running -> file:// URL + the same warning line screenshot prints.
  `drift screenshot` (non-route): captures via inspect_page(out=..., crop=--element, selectors=[], props=[]);
    adds after the lint line:  "inspect: clean (f)"  or
    "inspect: N issue(s) in f — overflow ×2, contrast ×1 → run `drift inspect --variant-id V`"
    (no variant -> `--type T --id N`); data gains "inspect": {"total": int, "by_check": {check: count}}.
    If find_issues raises -> "inspect: skipped (analysis failed: ...)"; screenshot still succeeds.

Module: drift/cli/render.py  — renderer for kind "inspect": rows table (key or path, box, styles),
  then issues grouped by check, then unmatched selectors / truncated note, then the summary line.

Dependencies (injected): none beyond today's — URL is passed in, browser is the module's shared session;
  analysis takes PageFacts so every rule is tested without Chromium.

Side effects:
  1. Launch / reuse headless Chromium — per call — idempotent: yes
  2. Write PNG at `out` (overwrite) — screenshot only — idempotent: yes
  No DB writes, no deltas.

Boundary:
  - Does: measure the served page at one size, report facts and rule hits.
  - Does NOT: click through pages, several widths per run, edit files, write the DB, judge design taste.

Private helpers (guaranteed):
  browser._open_page_watched(url, width, height, timeout_ms) -> (Page, console list, failed list)
  browser._PROBE (JS string)  and  browser._facts(raw: dict, width, height, console, failed) -> PageFacts
  inspect._parse_color(text: str) -> tuple[float, float, float, float] | None
  inspect._contrast_ratio(fg_rgba, bg_rgba) -> float
  cmd_top._resolve_target(type, id, variant_id) -> (target | error dict)   (shared by screenshot + inspect)
  cmd_top._safe_inspect_line(facts, file, variant) -> (summary | None, line)

Testability:
  - Direct (no browser): every find_issues rule, both sides of each threshold, rows(), color parsing
    via find_issues, ordering, empty page.
  - Real Chromium (end-to-end, tests/test_end_to_end.py style): drift inspect on a design file with a
    known overflow, a 30 px button at mobile size, low-contrast text, a console error, a missing image;
    --json shape; --selector / --prop / unmatched; screenshot's inspect line; error paths
    (unknown id, invalid selector, bad --class).

Docs: drift.md CLI reference + post-flight rule ("read the inspect: line; fix or justify each issue
  before reporting done"); README one line.
Callers to update: cmd_top.screenshot. Shared state changes: none (no schema change).
