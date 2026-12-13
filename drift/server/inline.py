"""
server/inline.py — component include resolution + elements.css auto-injection.

Authors never link elements.css manually: every served design HTML gets it
injected at the same point drift-component includes are resolved.
"""

import re
from collections.abc import Mapping
from pathlib import Path

from selectolax.lexbor import LexborHTMLParser

# Each <link> tag is found by regex and its attributes read by the same parser
# analysis/scan.py uses, so the server inlines exactly the includes scan records
# (quoted or not, any attribute order).
_RE_LINK = re.compile(r"<link\b[^>]*>", re.IGNORECASE)
_RE_HEAD_OPEN = re.compile(r'<head[^>]*>', re.IGNORECASE)

_MAX_INCLUDE_DEPTH = 10
_ELEMENTS_CSS_TAG = '<link rel="stylesheet" href="/drift/elements.css">'


def resolve_within(base_dir: Path, raw: str) -> Path | None:
    """base_dir/raw resolved, or None if it escapes base_dir (raw is untrusted)."""
    base = base_dir.resolve()
    candidate = (base / raw).resolve()
    return candidate if candidate.is_relative_to(base) else None


def _include_href(tag: str) -> str | None:
    node = LexborHTMLParser(tag).css_first("link")
    if node is None:
        return None
    attrs = node.attributes
    if (attrs.get("rel") or "").strip().lower() != "drift-component":
        return None
    return attrs.get("href") or None


def resolve_components(html: str, design_dir: Path, swaps: Mapping[str, str]) -> str:
    """Recursively inline every <link rel="drift-component"> include.

    Depth-limited via an explicit counter argument rather than recursion
    depth alone, so a cyclic include chain terminates instead of blowing
    the Python call stack. An href outside design_dir is treated as missing.
    An href that is a key in swaps is read from swaps[href] instead, at every depth.
    """
    return _resolve_components_at_depth(html, design_dir, swaps, 0)


def _resolve_components_at_depth(html: str, design_dir: Path, swaps: Mapping[str, str], depth: int) -> str:
    if depth >= _MAX_INCLUDE_DEPTH:
        return html

    def _replace(match: re.Match) -> str:
        tag = match.group(0)
        filename = _include_href(tag)
        if filename is None:
            return tag
        # A swapped-in file may itself include the sibling it replaced; that inner include
        # must render the real sibling, so the swap is dropped below this level.
        inner_swaps = {key: value for key, value in swaps.items() if key != filename}
        component_path = resolve_within(design_dir, swaps.get(filename, filename))
        if component_path is None or not component_path.is_file():
            return f"<!-- drift-component not found: {filename.replace('--', '')} -->"
        content = component_path.read_text(encoding="utf-8")
        return _resolve_components_at_depth(content, design_dir, inner_swaps, depth + 1)

    return _RE_LINK.sub(_replace, html)


def included_files(html: str, design_dir: Path) -> set[str]:
    """Every include href reachable from html at any depth (missing files listed, not read)."""
    found: set[str] = set()
    _collect_includes(html, design_dir, found, 0)
    return found


def _collect_includes(html: str, design_dir: Path, found: set[str], depth: int) -> None:
    if depth >= _MAX_INCLUDE_DEPTH:
        return
    for tag in _RE_LINK.findall(html):
        filename = _include_href(tag)
        if filename is None:
            continue
        path = resolve_within(design_dir, filename)
        if path is None:
            continue
        found.add(filename)
        if path.is_file():
            _collect_includes(path.read_text(encoding="utf-8"), design_dir, found, depth + 1)


def inject_elements_css(html: str) -> str:
    """Insert the elements.css link right after <head>. Appends a <head> if none exists."""
    if _ELEMENTS_CSS_TAG in html:
        return html

    match = _RE_HEAD_OPEN.search(html)
    if match:
        insert_at = match.end()
        return html[:insert_at] + _ELEMENTS_CSS_TAG + html[insert_at:]

    return _ELEMENTS_CSS_TAG + html
