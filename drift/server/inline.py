"""
server/inline.py — component include resolution + elements.css auto-injection.

Authors never link elements.css manually: every served design HTML gets it
injected at the same point drift-component includes are resolved.
"""

import re
from pathlib import Path

_RE_DRIFT_COMPONENT = re.compile(
    r'<link\s[^>]*rel=["\']drift-component["\'][^>]*>', re.IGNORECASE,
)
_RE_HREF = re.compile(r'href=["\']([^"\']+)["\']', re.IGNORECASE)
_RE_HEAD_OPEN = re.compile(r'<head[^>]*>', re.IGNORECASE)

_MAX_INCLUDE_DEPTH = 10
_ELEMENTS_CSS_TAG = '<link rel="stylesheet" href="/drift/elements.css">'


def resolve_components(html: str, design_dir: Path) -> str:
    """Recursively inline every <link rel="drift-component"> include.

    Depth-limited via an explicit counter argument rather than recursion
    depth alone, so a cyclic include chain terminates instead of blowing
    the Python call stack.
    """
    return _resolve_components_at_depth(html, design_dir, 0)


def _resolve_components_at_depth(html: str, design_dir: Path, depth: int) -> str:
    if depth >= _MAX_INCLUDE_DEPTH:
        return html

    def _replace(match: re.Match) -> str:
        tag = match.group(0)
        href_match = _RE_HREF.search(tag)
        if not href_match:
            return tag
        filename = href_match.group(1)
        component_path = design_dir / filename
        if not component_path.exists():
            return f"<!-- drift-component not found: {filename} -->"
        content = component_path.read_text(encoding="utf-8")
        return _resolve_components_at_depth(content, design_dir, depth + 1)

    return _RE_DRIFT_COMPONENT.sub(_replace, html)


def inject_elements_css(html: str) -> str:
    """Insert the elements.css link right after <head>. Appends a <head> if none exists."""
    if _ELEMENTS_CSS_TAG in html:
        return html

    match = _RE_HEAD_OPEN.search(html)
    if match:
        insert_at = match.end()
        return html[:insert_at] + _ELEMENTS_CSS_TAG + html[insert_at:]

    return _ELEMENTS_CSS_TAG + html
