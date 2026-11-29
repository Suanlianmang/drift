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

import bisect
import re
from dataclasses import dataclass
from html.parser import HTMLParser

from drift.analysis import scan as scan_analysis
from drift.analysis.normalize import _RE_STYLE_ATTR_REGION

UNKNOWN_PARENT = -1  # script-fragment root: a real parent exists but is unknowable statically

_VOID_TAGS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"})

_BLOCK_LEVEL_TAGS = frozenset({
    "address", "article", "aside", "blockquote", "details", "div", "dl", "fieldset",
    "figcaption", "figure", "footer", "form", "h1", "h2", "h3", "h4", "h5", "h6",
    "header", "hr", "main", "menu", "nav", "ol", "p", "pre", "section", "table", "ul",
})

# Implicit-end-tag rules (HTML5 "optional end tags"), keyed by the START tag
# being opened. Each value is (closable, boundaries): searching down the open
# stack from the top, the first element in `closable` is closed along with
# everything above it (inline elements left open above a <p> die with it, as
# in a browser); the search gives up on reaching an element in `boundaries`,
# so a <p> inside a <button> or an <li> inside a nested <ul> is never closed
# by an outer element's rule. Boundary sets follow the spec's scope
# definitions, simplified: no full tree builder.
_SCOPE_BOUNDARIES = frozenset({"html", "table", "td", "th", "caption", "marquee", "object", "applet", "template", "button"})
_TABLE_BOUNDARIES = frozenset({"table", "template"})
_SECTION_TAGS = frozenset({"thead", "tbody", "tfoot"})
# list-item / definition-item scope: stop at lists and at "special" block
# elements, except address/div/p which the spec explicitly looks through.
_ITEM_BOUNDARIES = _SCOPE_BOUNDARIES | (_BLOCK_LEVEL_TAGS - {"address", "div", "p"}) | {"ul", "ol", "dl"}
_CELL_BOUNDARIES = frozenset({"table", "template", "tr", "thead", "tbody", "tfoot"})
_ROW_BOUNDARIES = frozenset({"table", "template", "thead", "tbody", "tfoot"})

_AUTO_CLOSE: dict[str, tuple[frozenset[str], frozenset[str]]] = {
    **{block_tag: (frozenset({"p"}), _SCOPE_BOUNDARIES) for block_tag in _BLOCK_LEVEL_TAGS},
    "li": (frozenset({"li"}), _ITEM_BOUNDARIES),
    "dt": (frozenset({"dt", "dd"}), _ITEM_BOUNDARIES),
    "dd": (frozenset({"dt", "dd"}), _ITEM_BOUNDARIES),
    "tr": (frozenset({"tr"}), _ROW_BOUNDARIES),
    "td": (frozenset({"td", "th"}), _CELL_BOUNDARIES),
    "th": (frozenset({"td", "th"}), _CELL_BOUNDARIES),
    "option": (frozenset({"option"}), frozenset({"select", "datalist"})),
    "optgroup": (frozenset({"option", "optgroup"}), frozenset({"select"})),
    **{section_tag: (frozenset({"td", "th", "tr"}) | _SECTION_TAGS, _TABLE_BOUNDARIES) for section_tag in _SECTION_TAGS},
}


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
    style_spans: tuple[tuple[int, int, int], ...]  # (start, end, node_index), sorted by start — node_for_style_offset's index
    markup_keys_uncertain: bool             # True iff some script_key isn't any node's drift_key (see module note below)

    def chain(self, i: int) -> tuple[tuple[str, ...], bool]:
        """Drift keys from node i up to the document root, nearest-first.

        complete=False iff the walk hit UNKNOWN_PARENT before reaching the
        real root (a script-built fragment whose outer ancestry is unknowable)
        — OR markup_keys_uncertain is set: a script_key exists that no node
        (markup or script-fragment) carries as its drift_key, meaning some JS
        call (setAttribute/dataset, not an HTML-string literal we can parse
        into a node — e.g. `document.body.setAttribute('data-drift', ...)`)
        tags an EXISTING markup node we have no way to identify. Any markup
        chain that would otherwise look "complete" could silently be missing
        that key, so it can never be vouched for as complete either.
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
        reached_real_root = index is None
        assert reached_real_root or index == UNKNOWN_PARENT, "Dom.chain must stop only at document top or UNKNOWN_PARENT"
        complete = reached_real_root and not self.markup_keys_uncertain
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
        """Index of the markup node whose style="" attribute VALUE span contains
        offset, or None. style_spans is sorted by start and attribute value
        spans never overlap, so the only candidate worth checking is the one
        with the nearest start at or before offset."""
        assert offset >= 0, f"offset must not be negative: {offset!r}"
        index = bisect.bisect_right(self.style_spans, offset, key=lambda span: span[0]) - 1
        if index < 0:
            return None
        start, end, node_index = self.style_spans[index]
        return node_index if start <= offset < end else None


def _compute_drift_key(value: str | None) -> str | None:
    """"role/variant" -> "role/variant" if both halves are non-empty, the raw
    value carries no "${" (an unresolved template-literal interpolation), and
    the raw value has no surrounding/internal whitespace to trim at all.

    A selector like `[data-drift="role/variant"]` matches the RAW attribute
    text — so a key computed by trimming whitespace that's actually present
    in the markup (e.g. `data-drift=" c / d "`) would claim a key the
    selector engine could never match against this element. Reject rather
    than silently diverge. (scan.py's _occurrence() still strips whitespace
    for its role/variant halves — those feed get_or_create_element, not a
    literal attribute-selector match, so that's a different, intentional
    rule; it's a documented divergence, not a bug shared with this function.)
    """
    if not value or "/" not in value or "${" in value:
        return None
    role, _, variant = value.partition("/")
    role_stripped, variant_stripped = role.strip(), variant.strip()
    if not role_stripped or not variant_stripped:
        return None
    if role != role_stripped or variant != variant_stripped:
        return None
    return f"{role_stripped}/{variant_stripped}"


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

    def _auto_close_open_elements(self, tag: str) -> None:
        """Pop the elements `tag`'s start implicitly closes: search down the
        stack for a closable element, stop at a scope boundary, and cut the
        stack at the match (closing everything above it too). Repeats so a
        <tbody> start can cascade through an open <td>, <tr>, and <tbody>.
        Bounded by the stack's own depth: each pass shrinks the stack."""
        rule = _AUTO_CLOSE.get(tag)
        if rule is None:
            return
        closable, boundaries = rule
        for _ in range(len(self._stack) + 1):
            match_index = self._find_closable_index(closable, boundaries)
            if match_index is None:
                return
            del self._stack[match_index:]
        assert False, "auto-close loop exceeded stack depth — bug in _AUTO_CLOSE?"

    def _find_closable_index(self, closable: frozenset[str], boundaries: frozenset[str]) -> int | None:
        for i in range(len(self._stack) - 1, -1, -1):
            open_tag = self.nodes[self._stack[i]].tag
            if open_tag in closable:
                return i
            if open_tag in boundaries:
                return None
        return None

    def _add_node(self, tag: str, attrs: list[tuple[str, str | None]], self_closing: bool) -> None:
        tag = tag.lower()
        self._auto_close_open_elements(tag)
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
    to `nodes` in place. One running stack for the whole body: a known
    limitation is that a prior fragment's unbalanced end tag can leave stale
    entries on the stack, mis-parenting a LATER fragment built within the
    SAME <script> body as a child of whatever got left open — accepted
    rather than resetting the stack per fragment, since there's no reliable
    boundary between fragments to reset on.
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

    style_spans = tuple(sorted(
        (node.style_span[0], node.style_span[1], i) for i, node in enumerate(nodes) if node.style_span is not None
    ))

    # A script_key with no matching node.drift_key anywhere came from a JS
    # call we can't tie to a node (setAttribute/dataset on an element we
    # didn't build from an HTML-string literal — e.g. an EXISTING markup
    # node like document.body, or a createElement'd one tagged after the
    # fact). See Dom.chain's docstring for why this makes every markup
    # chain's completeness unprovable.
    node_drift_keys = {node.drift_key for node in nodes if node.drift_key is not None}
    markup_keys_uncertain = any(key not in node_drift_keys for key in script_keys)

    dom = Dom(
        nodes=tuple(nodes), script_keys=tuple(script_keys), known_classes=frozenset(known_classes),
        style_spans=style_spans, markup_keys_uncertain=markup_keys_uncertain,
    )
    assert isinstance(dom.nodes, tuple), "Dom.nodes must be a tuple"
    return dom
