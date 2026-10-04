"""
analysis/dom.py — a light DOM built from HTML text (markup + <script>-built
markup strings), pure: parse_dom(text) -> Dom. No file or DB I/O.

Built for var_scope.py: it needs to know which element(s) a CSS rule's
selector matches, and what data-drift ancestry those elements sit under.
A real browser DOM isn't available here, so this is a purpose-built
approximation — good enough for the selector grammar selectors.py supports,
degrading to "unknown ancestry" (UNKNOWN_PARENT) rather than guessing when
markup is built dynamically in a <script> body.
"""

import re
from dataclasses import dataclass
from html.parser import HTMLParser

from drift.analysis import scan as scan_analysis
from drift.analysis.normalize import _RE_STYLE_ATTR_REGION

UNKNOWN_PARENT = -1  # script-fragment root: a real parent exists but is unknowable statically

_VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"})


def _pushes_onto_stack(tag: str, self_closing: bool) -> bool:
    """One open tag becomes a parent for following siblings only if it is
    neither a void element (<input>, <br>, ...) nor explicitly self-closed
    (<div />). Shared by the markup parser and the script-fragment tokenizer
    so both apply the same rule.
    """
    return tag not in _VOID_TAGS and not self_closing

_RE_SCRIPT_TAG_TOKEN = re.compile(
    r"""<(/?)([a-zA-Z][a-zA-Z0-9-]*)((?:\s+[^\s"'<>/=]+(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s"'<>=`]+))?)*)\s*(/?)>"""
)
_RE_SCRIPT_ATTR_TOKEN = re.compile(
    r"""([^\s"'<>/=]+)(?:\s*=\s*("[^"]*"|'[^']*'|[^\s"'<>=`]+))?"""
)


@dataclass(frozen=True)
class Node:
    tag: str                               # lowercased
    id: str | None
    classes: frozenset[str]
    attrs: dict[str, str]                  # lowercased names; valueless attr -> ""
    parent: int | None                     # index into Dom.nodes; None = document top (markup); UNKNOWN_PARENT = detached script root
    drift_key: str | None                  # data-drift value if "role/variant" with both halves non-empty and no "${"
    origin: str                            # "markup" | "script"
    style_span: tuple[int, int] | None     # markup only: (start, end) of the style attr VALUE in the original text


@dataclass(frozen=True)
class Dom:
    nodes: tuple[Node, ...]
    script_keys: tuple[str, ...]           # all keys from <script> bodies via scan.find_script_drift_keys, deduped, source order
    known_classes: frozenset[str]          # union of classes over all nodes (markup + script)

    def chain(self, i: int) -> tuple[tuple[str, ...], bool]:
        """Drift keys from node i up to the document root, nearest-first.

        complete=False iff the walk hit UNKNOWN_PARENT before reaching the
        real root (a script-built fragment whose outer ancestry is unknowable).
        """
        assert 0 <= i < len(self.nodes), f"node index out of range: {i!r}"
        keys: list[str] = []
        index: int | None = i
        steps = 0
        max_steps = len(self.nodes) + 1
        while index is not None and index != UNKNOWN_PARENT:
            steps += 1
            assert steps <= max_steps, "Dom.chain walk exceeded node count — parent cycle?"
            node = self.nodes[index]
            if node.drift_key is not None:
                keys.append(node.drift_key)
            index = node.parent
        complete = index is None
        assert complete or index == UNKNOWN_PARENT, "Dom.chain must stop only at document top or UNKNOWN_PARENT"
        return tuple(keys), complete

    def describe(self, i: int) -> str:
        """Short human label: tag, #id, first 2 classes (sorted — frozenset has no source order)."""
        assert 0 <= i < len(self.nodes), f"node index out of range: {i!r}"
        node = self.nodes[i]
        parts = [node.tag]
        if node.id:
            parts.append(f"#{node.id}")
        for class_name in sorted(node.classes)[:2]:
            parts.append(f".{class_name}")
        return "".join(parts)

    def node_for_style_offset(self, offset: int) -> int | None:
        """Index of the markup node whose style="" attribute VALUE span contains offset, or None."""
        assert offset >= 0, f"offset must not be negative: {offset!r}"
        for i, node in enumerate(self.nodes):
            if node.style_span is not None and node.style_span[0] <= offset < node.style_span[1]:
                return i
        return None


def _compute_drift_key(value: str | None) -> str | None:
    """"role/variant" -> "role/variant" if both halves are non-empty and the raw
    value carries no "${" (an unresolved template-literal interpolation)."""
    if not value or "/" not in value or "${" in value:
        return None
    role, _, variant = value.partition("/")
    role, variant = role.strip(), variant.strip()
    if not role or not variant:
        return None
    return f"{role}/{variant}"


def _attr_map(attrs: list[tuple[str, str | None]]) -> dict[str, str]:
    return {name.lower(): (value if value is not None else "") for name, value in attrs}


def _classes_of(attr_map: dict[str, str]) -> frozenset[str]:
    return frozenset(attr_map["class"].split()) if attr_map.get("class") else frozenset()


class _MarkupParser(HTMLParser):
    """Builds markup Nodes and buffers each <script> body's raw text for the
    separate script-tokenizer pass (parse_dom runs that pass afterward)."""

    def __init__(self, text: str) -> None:
        super().__init__(convert_charrefs=True)
        self.text = text
        self.line_starts = [0]
        for i, ch in enumerate(text):
            if ch == "\n":
                self.line_starts.append(i + 1)
        self.nodes: list[Node] = []
        self.script_bodies: list[str] = []
        self._stack: list[int] = []        # open element indices into self.nodes
        self._script_chunks: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._add_node(tag, attrs, self_closing=False)
        if tag.lower() == "script":
            self._script_chunks = []

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._add_node(tag, attrs, self_closing=True)

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag == "script":
            self._flush_script()
        for i in range(len(self._stack) - 1, -1, -1):
            if self.nodes[self._stack[i]].tag == tag:
                del self._stack[i:]
                return
        # stray end tag (no matching open ancestor) — ignored, per grammar note.

    def handle_data(self, data: str) -> None:
        if self._script_chunks is not None:
            self._script_chunks.append(data)

    def _flush_script(self) -> None:
        if self._script_chunks is None:
            return
        self.script_bodies.append("".join(self._script_chunks))
        self._script_chunks = None

    def _style_span_for(self, tag_offset: int) -> tuple[int, int] | None:
        starttag_text = self.get_starttag_text() or ""
        match = _RE_STYLE_ATTR_REGION.search(starttag_text)
        if match is None:
            return None
        region = match.span(1) if match.group(1) is not None else match.span(2)
        start, end = tag_offset + region[0], tag_offset + region[1]
        assert self.text[start:end] == starttag_text[region[0]:region[1]], "style_span offset math is wrong"
        return (start, end)

    def _add_node(self, tag: str, attrs: list[tuple[str, str | None]], self_closing: bool) -> None:
        tag = tag.lower()
        attr_map = _attr_map(attrs)
        parent = self._stack[-1] if self._stack else None

        style_span = None
        if "style" in attr_map:
            line, col = self.getpos()
            tag_offset = self.line_starts[line - 1] + col
            style_span = self._style_span_for(tag_offset)

        index = len(self.nodes)
        self.nodes.append(Node(
            tag=tag, id=attr_map.get("id") or None, classes=_classes_of(attr_map), attrs=attr_map,
            parent=parent, drift_key=_compute_drift_key(attr_map.get("data-drift")),
            origin="markup", style_span=style_span,
        ))
        if _pushes_onto_stack(tag, self_closing):
            self._stack.append(index)


def _parse_script_attrs(attrs_text: str) -> dict[str, str]:
    attr_map: dict[str, str] = {}
    for match in _RE_SCRIPT_ATTR_TOKEN.finditer(attrs_text):
        name = match.group(1).lower()
        raw_value = match.group(2)
        if raw_value is None:
            attr_map[name] = ""
        elif raw_value[0] in "\"'":
            attr_map[name] = raw_value[1:-1]
        else:
            attr_map[name] = raw_value
    return attr_map


def _parse_script_fragment(script_text: str, nodes: list[Node]) -> None:
    """Tag-tokenize one <script> body's (unescaped) text, appending script Nodes
    to `nodes` in place. One running stack for the whole body — see the module
    docstring's known limitation about unbalanced fragments mis-parenting a
    later one within the same <script>.
    """
    stack: list[int] = []
    for match in _RE_SCRIPT_TAG_TOKEN.finditer(script_text):
        is_end_tag, tag, attrs_text, self_closing = match.groups()
        tag = tag.lower()

        if is_end_tag:
            for i in range(len(stack) - 1, -1, -1):
                if nodes[stack[i]].tag == tag:
                    del stack[i:]
                    break
            continue

        attr_map = _parse_script_attrs(attrs_text)
        parent = stack[-1] if stack else UNKNOWN_PARENT
        index = len(nodes)
        nodes.append(Node(
            tag=tag, id=attr_map.get("id") or None, classes=_classes_of(attr_map), attrs=attr_map,
            parent=parent, drift_key=_compute_drift_key(attr_map.get("data-drift")),
            origin="script", style_span=None,
        ))
        if _pushes_onto_stack(tag, bool(self_closing)):
            stack.append(index)


def parse_dom(text: str) -> Dom:
    """Parse one HTML document's text into a light DOM: markup nodes plus one
    detached fragment per <script> body's JS-built markup strings.
    """
    assert isinstance(text, str), f"text must be str: {type(text)!r}"

    parser = _MarkupParser(text)
    parser.feed(text)
    parser.close()
    # Mirror scan.py's handling: an unterminated <script> never fires
    # handle_endtag, so its trailing body would otherwise be silently dropped.
    if parser._script_chunks is not None:
        parser._script_chunks.append(parser.rawdata)
        parser._flush_script()

    nodes = list(parser.nodes)
    for script_text in parser.script_bodies:
        unescaped = script_text.replace('\\"', '"').replace("\\'", "'")
        _parse_script_fragment(unescaped, nodes)

    script_keys: list[str] = []
    seen: set[str] = set()
    for script_text in parser.script_bodies:
        for key in scan_analysis.find_script_drift_keys(script_text):
            if key not in seen:
                seen.add(key)
                script_keys.append(key)

    known_classes: set[str] = set()
    for node in nodes:
        known_classes |= node.classes

    dom = Dom(nodes=tuple(nodes), script_keys=tuple(script_keys), known_classes=frozenset(known_classes))
    assert isinstance(dom.nodes, tuple), "Dom.nodes must be a tuple"
    return dom
