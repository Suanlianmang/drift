"""
analysis/inspect.py — layout and legibility checks over facts measured from a rendered page.

Pure: PageFacts in, InspectIssue rows out. The browser module measures; this
module judges. No browser, DB, or file I/O.
"""

import re
from dataclasses import dataclass

STYLE_PROPS = ("display", "font-size", "font-weight", "line-height", "color",
               "background-color", "padding", "margin", "gap", "border-radius")
CHECKS = ("page-scroll", "overflow", "clipped", "overlap", "tap-target",
          "contrast", "console", "request")  # report order
MOBILE_WIDTH_MAX = 600  # capture width <= this -> tap-target check runs
TAP_MIN_PX = 44
ELEMENTS_MAX = 2000  # probe cap

_TOLERANCE_PX = 1
_CONTRAST_NORMAL = 4.5
_CONTRAST_LARGE = 3.0
_LARGE_TEXT_PX = 24.0
_LARGE_BOLD_TEXT_PX = 18.66
_BOLD_WEIGHT = 700
_IN_FLOW = ("static", "relative", "sticky")
_CLIPPING = ("hidden", "clip")
_RE_COLOR = re.compile(r"^\s*rgba?\(\s*([^)]*?)\s*\)\s*$")
_RE_SEPARATORS = re.compile(r"[\s,/]+")
_WHITE = (255.0, 255.0, 255.0, 1.0)


@dataclass(frozen=True)
class Box:
    x: float
    y: float
    w: float
    h: float


@dataclass(frozen=True)
class FailedRequest:
    url: str
    reason: str


@dataclass(frozen=True)
class ElementFacts:
    index: int
    parent: int | None
    path: str
    key: str | None
    text: str
    box: Box
    scroll_w: int
    client_w: int
    scroll_h: int
    client_h: int
    overflow_x: str
    overflow_y: str
    text_overflow: str
    position: str
    color: str
    background: str
    font_size_px: float
    font_weight: int
    tappable: bool
    row: bool
    styles: dict[str, str]


@dataclass(frozen=True)
class PageFacts:
    width: int
    height: int
    page_scroll_width: int
    elements: tuple[ElementFacts, ...]
    truncated: bool
    unmatched: tuple[str, ...]
    console: tuple[str, ...]
    failed: tuple[FailedRequest, ...]


@dataclass(frozen=True)
class InspectIssue:
    check: str
    path: str
    key: str | None
    message: str


@dataclass(frozen=True)
class ElementRow:
    path: str
    key: str | None
    box: Box
    styles: dict[str, str]


def find_issues(facts: PageFacts) -> list[InspectIssue]:
    """Every rule hit, ordered by CHECKS then element index."""
    _assert_facts(facts)
    found = {check: [] for check in CHECKS}
    found["page-scroll"] = _page_scroll(facts)
    found["overflow"] = _overflow(facts)
    for element in facts.elements:
        _clipped(element, found)
        _tap_target(facts, element, found)
        _contrast(element, found)
    found["overlap"] = _overlap(facts)
    found["console"] = [InspectIssue("console", "console", None, text) for text in facts.console]
    found["request"] = [InspectIssue("request", req.url, None, f"request failed: {req.reason}")
                        for req in facts.failed]
    issues = []
    for check in CHECKS:
        issues.extend(found[check])
    return issues


def rows(facts: PageFacts) -> list[ElementRow]:
    """Elements the caller asked about (data-drift or --selector), in document order."""
    _assert_facts(facts)
    return [ElementRow(e.path, e.key, e.box, e.styles) for e in facts.elements if e.row]


def _assert_facts(facts: PageFacts) -> None:
    assert isinstance(facts, PageFacts), "facts must be PageFacts"
    assert facts.width > 0, f"width must be positive: {facts.width}"
    assert len(facts.elements) <= ELEMENTS_MAX, "more elements than the probe cap"
    for position, element in enumerate(facts.elements):
        assert element.index == position, f"element index {element.index} out of order at {position}"
        assert element.parent is None or element.parent < position, "parent must precede its child"


def _page_scroll(facts: PageFacts) -> list[InspectIssue]:
    if facts.page_scroll_width > facts.width + _TOLERANCE_PX:
        message = f"page scrolls sideways: content {facts.page_scroll_width}px wide in a {facts.width}px viewport"
        return [InspectIssue("page-scroll", "document", None, message)]
    return []


def _spills(element: ElementFacts) -> tuple[bool, bool]:
    if element.client_w <= 0:
        return False, False
    return (element.scroll_w > element.client_w + _TOLERANCE_PX,
            element.scroll_h > element.client_h + _TOLERANCE_PX)


def _size_text(element: ElementFacts) -> str:
    return f"content {element.scroll_w}x{element.scroll_h}px in a {element.client_w}x{element.client_h}px box"


def _overflow(facts: PageFacts) -> list[InspectIssue]:
    """Only the deepest offender per axis: an ancestor that spills because a descendant spills is skipped."""
    elements = facts.elements
    raw = []
    for element in elements:
        spills_x, spills_y = _spills(element)
        raw.append((spills_x and element.overflow_x == "visible", spills_y and element.overflow_y == "visible"))
    has_flagged_descendant = [[False, False] for _ in elements]
    for i in range(len(elements) - 1, -1, -1):
        for axis in (0, 1):
            if raw[i][axis] or has_flagged_descendant[i][axis]:
                parent = elements[i].parent
                if parent is not None:
                    has_flagged_descendant[parent][axis] = True
    issues = []
    for i, element in enumerate(elements):
        axes = [axis for axis in (0, 1) if raw[i][axis] and not has_flagged_descendant[i][axis]]
        if axes:
            issues.append(InspectIssue("overflow", element.path, element.key,
                                       f"content spills out: {_size_text(element)}"))
    return issues


def _clipped(element: ElementFacts, found: dict) -> None:
    spills_x, spills_y = _spills(element)
    cut_x = spills_x and element.overflow_x in _CLIPPING
    cut_y = spills_y and element.overflow_y in _CLIPPING
    ellipsis = element.text_overflow == "ellipsis" and spills_x
    if cut_x or cut_y or ellipsis:
        found["clipped"].append(InspectIssue("clipped", element.path, element.key,
                                             f"content cut off: {_size_text(element)}"))


def _overlap(facts: PageFacts) -> list[InspectIssue]:
    issues = []
    elements = facts.elements
    for i, first in enumerate(elements):
        if first.position not in _IN_FLOW:
            continue
        for second in elements[i + 1:]:
            if second.parent != first.parent or second.position not in _IN_FLOW:
                continue
            if _intersection(first.box, second.box):
                message = f"overlaps {second.path} (#{second.index})"
                issues.append(InspectIssue("overlap", first.path, first.key, message))
    return issues


def _intersection(a: Box, b: Box) -> bool:
    across = min(a.x + a.w, b.x + b.w) - max(a.x, b.x)
    down = min(a.y + a.h, b.y + b.h) - max(a.y, b.y)
    return across > _TOLERANCE_PX and down > _TOLERANCE_PX


def _tap_target(facts: PageFacts, element: ElementFacts, found: dict) -> None:
    if facts.width > MOBILE_WIDTH_MAX or not element.tappable:
        return
    if element.box.w < TAP_MIN_PX or element.box.h < TAP_MIN_PX:
        message = f"tap target {element.box.w:g}x{element.box.h:g}px, under {TAP_MIN_PX}px"
        found["tap-target"].append(InspectIssue("tap-target", element.path, element.key, message))


def _contrast(element: ElementFacts, found: dict) -> None:
    if not element.text:
        return
    fg = _parse_color(element.color)
    bg = _parse_color(element.background)
    if fg is None or bg is None:
        return
    bg_opaque = _blend(bg, _WHITE)
    ratio = _contrast_ratio(_blend(fg, bg_opaque), bg_opaque)
    large = element.font_size_px >= _LARGE_TEXT_PX or (
        element.font_size_px >= _LARGE_BOLD_TEXT_PX and element.font_weight >= _BOLD_WEIGHT)
    needed = _CONTRAST_LARGE if large else _CONTRAST_NORMAL
    if ratio < needed:
        message = f"contrast {ratio:.2f}, needs {needed:g}"
        found["contrast"].append(InspectIssue("contrast", element.path, element.key, message))


def _blend(top: tuple, under: tuple) -> tuple:
    alpha = top[3]
    channels = tuple(top[i] * alpha + under[i] * (1 - alpha) for i in range(3))
    return (*channels, under[3] + alpha * (1 - under[3]))


def _parse_color(text: str) -> tuple[float, float, float, float] | None:
    match = _RE_COLOR.match(text or "")
    if match is None:
        return None
    parts = [p for p in _RE_SEPARATORS.split(match.group(1)) if p]
    if len(parts) not in (3, 4):
        return None
    try:
        values = [float(p) for p in parts]
    except ValueError:
        return None
    alpha = values[3] if len(values) == 4 else 1.0
    return (values[0], values[1], values[2], alpha)


def _luminance(color: tuple) -> float:
    linear = []
    for channel in color[:3]:
        c = channel / 255.0
        linear.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2]


def _contrast_ratio(fg_rgba: tuple, bg_rgba: tuple) -> float:
    """WCAG ratio; fg is blended over bg first when it is translucent."""
    fg = _blend(fg_rgba, bg_rgba) if fg_rgba[3] < 1 else fg_rgba
    lighter, darker = sorted((_luminance(fg), _luminance(bg_rgba)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)
