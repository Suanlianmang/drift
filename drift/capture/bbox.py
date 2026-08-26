"""
capture/bbox.py — pure bbox math for element-targeted capture (P4, D5).

Two-pass capture: pass 1 measures an element's bounding box in the browser
(JS posts it to /api/measure/<token>); pass 2 pins the layout width,
translates the page so the element sits at the origin, and sizes the
capture window to the crop. This module owns the arithmetic; capture of
the actual pixels happens via capture/chrome.py.
"""

from dataclasses import dataclass

# Layout-pinning prelude: forces a fixed viewport width via a meta tag +
# injected style before either the measure or the capture pass runs, so the
# page's layout (and therefore the bbox) doesn't shift between passes.
LAYOUT_PIN_SCRIPT_TEMPLATE = """
(function() {{
  var style = document.createElement('style');
  style.textContent = 'html,body{{width:{width}px !important;min-width:{width}px !important;}}';
  document.head.appendChild(style);
}})();
"""


@dataclass
class BBox:
    x: float
    y: float
    width: float
    height: float

    def __post_init__(self) -> None:
        assert self.width >= 0, f"width must be non-negative: {self.width}"
        assert self.height >= 0, f"height must be non-negative: {self.height}"


def layout_pin_script(width: int) -> str:
    """Return the JS snippet that pins the layout width identically in both passes."""
    assert width > 0, f"width must be positive: {width}"
    return LAYOUT_PIN_SCRIPT_TEMPLATE.format(width=width)


def crop_window_size(bbox: BBox, padding: int = 0) -> tuple[int, int]:
    """Return the (width, height) the capture window should be sized to for this bbox."""
    assert padding >= 0, f"padding must be non-negative: {padding}"
    width = max(1, round(bbox.width) + padding * 2)
    height = max(1, round(bbox.height) + padding * 2)
    return width, height


def translate_script(bbox: BBox, padding: int = 0) -> str:
    """Return the JS snippet that scrolls the page so bbox sits at the origin."""
    scroll_x = max(0, round(bbox.x) - padding)
    scroll_y = max(0, round(bbox.y) - padding)
    return f"window.scrollTo({scroll_x}, {scroll_y});"


def measure_script(selector: str, token: str, port: int) -> str:
    """Return the JS snippet the first pass injects to measure and POST a bbox."""
    assert selector, "selector must not be empty"
    assert token, "token must not be empty"
    escaped_selector = selector.replace("\\", "\\\\").replace('"', '\\"')
    return f"""
(function() {{
  var el = document.querySelector("{escaped_selector}");
  if (!el) return;
  var r = el.getBoundingClientRect();
  fetch('http://localhost:{port}/api/measure/{token}', {{
    method: 'POST',
    headers: {{'Content-Type': 'application/json'}},
    body: JSON.stringify({{x: r.x, y: r.y, width: r.width, height: r.height}})
  }});
}})();
"""
