"""
analysis/screen_links.py — the screens a design page links to.

Pages link screens by id with `/screen/<id>` in an attribute (href, an
onclick, a form action...) or in a <script> (JS navigation). Each element
that names a screen counts as one link to it, however many of its attributes
do. HTML comments and <style> text are not links. A link in an <a href> also
gives the link's label: its text, else its aria-label.
Pure: screen_links(html) -> list[ScreenLink]. Callers own file I/O.
"""

import re
from dataclasses import dataclass

from selectolax.lexbor import LexborHTMLParser

_SCREEN_LINK = re.compile(r"/screen/(\d+)(?!\d)")
_TAGS_WITHOUT_LABEL_TEXT = ["script", "style"]


@dataclass(frozen=True)
class ScreenLink:
    """All of a page's links to one screen. count: how many elements link it; label: the first
    anchor's text (whitespace collapsed) or aria-label, None when no link is an anchor with either."""
    screen_id: int
    count: int
    label: str | None


def _screen_ids(text: str) -> set[int]:
    return {int(found) for found in _SCREEN_LINK.findall(text) if int(found) > 0}


def _element_screen_ids(node) -> set[int]:
    if node.tag == "style":
        return set()
    found: set[int] = set()
    for value in node.attributes.values():
        found |= _screen_ids(value or "")
    if node.tag == "script":
        found |= _screen_ids(node.text(deep=False))
    return found


def _anchor_labels(tree: LexborHTMLParser) -> dict[int, str]:
    """Per screen id, the label of the first <a href> to it that has one."""
    tree.strip_tags(_TAGS_WITHOUT_LABEL_TEXT)
    labels: dict[int, str] = {}
    for anchor in tree.css("a[href]"):
        text = " ".join(anchor.text().split()) or " ".join((anchor.attributes.get("aria-label") or "").split())
        if not text:
            continue
        for screen_id in sorted(_screen_ids(anchor.attributes.get("href") or "")):
            labels.setdefault(screen_id, text)
    return labels


def screen_links(html: str) -> list[ScreenLink]:
    """One entry per screen the page links to with /screen/<id>, in order of first appearance."""
    tree = LexborHTMLParser(html)
    counts: dict[int, int] = {}
    for node in tree.css("*"):
        for screen_id in sorted(_element_screen_ids(node)):
            counts[screen_id] = counts.get(screen_id, 0) + 1
    labels = _anchor_labels(tree) if counts else {}
    return [ScreenLink(screen_id, count, labels.get(screen_id)) for screen_id, count in counts.items()]
