"""
analysis/selectors.py — a small CSS selector engine over analysis/dom.py's
light DOM. Pure: parse_selector_list(text) / match(selectors, dom). No file
or DB I/O.

Supports enough of the CSS grammar to answer "which markup element(s) does
this design file's own rule target": type, `*`, `.class`, `#id`, `[attr]` /
`[attr=v]`, compounds of those, descendant/`>` combinators, and `:root`.
Everything else is either stripped (harmless pseudo-classes/elements like
`:hover`, `::before`) or causes parse_selector_list to bail with None so a
caller can fall back to "unsupported" rather than silently mismatching.
"""

import re
from typing import NamedTuple

from drift.analysis.dom import UNKNOWN_PARENT, Dom

_RE_IDENT = re.compile(r"[a-zA-Z_-][\w-]*")
_RE_ATTR_NAME = re.compile(r"^[a-zA-Z_-][\w-]*")
_RE_COMPOUND_START = re.compile(r"[a-zA-Z*]")

_BANNED_PSEUDOS = (":not(", ":has(", ":is(", ":where(", ":host", ":slotted(", ":global(")
_COMBINATOR_STOP_CHARS = " \t\n\r>"

# Elements a real browser never renders as a styleable box — `*` / `body *`
# matching one of these is noise, not a real governing target, regardless of
# what compound (even an explicit tag name) the selector asked for.
_NON_RENDERED_TAGS = frozenset({"head", "meta", "style", "script", "title", "link", "base", "noscript", "template"})


class Compound(NamedTuple):
    tag: str | None                                # None = any (also "*")
    ids: tuple[str, ...]
    classes: tuple[str, ...]
    attrs: tuple[tuple[str, str | None], ...]      # (name, value); value None = presence
    root: bool                                     # :root -> matches markup node tag "html"


class Complex(NamedTuple):
    compounds: tuple[Compound, ...]                # left -> right
    combinators: tuple[str, ...]                    # " " | ">" ; len = len(compounds)-1


class MatchResult(NamedTuple):
    nodes: tuple[int, ...]                         # every matched node, definite AND maybe, sorted
    maybe: frozenset[int]                          # subset of `nodes` whose match is unverified —
                                                    # ancestry crossed UNKNOWN_PARENT, or the selector was
                                                    # loosened to drop a JS-only class. A node found as a
                                                    # definite match via ANY branch is never in this set,
                                                    # even if some other branch only reached it as maybe.

    @property
    def approximate(self) -> bool:
        """True iff at least one matched node is unverified (see `maybe`)."""
        return bool(self.maybe)


def _find_paren_close(text: str, open_index: int) -> int | None:
    assert text[open_index] == "(", f"_find_paren_close must start at '(': {text[open_index]!r}"
    depth = 0
    for i in range(open_index, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    return None


def _parse_attr_selector(inner: str) -> tuple[str, str | None] | None:
    """Parse the content between `[` and `]`. None = unsupported (bail)."""
    inner = inner.strip()
    name_match = _RE_ATTR_NAME.match(inner)
    if not name_match:
        return None
    name = name_match.group(0).lower()
    rest = inner[name_match.end():].strip()
    if not rest:
        return (name, None)
    if not rest.startswith("="):
        return None  # ^=, ~=, |=, *=, $= — unsupported operator
    value_text = rest[1:].strip()
    if len(value_text) >= 2 and value_text[0] in "\"'" and value_text[-1] == value_text[0]:
        value_text = value_text[1:-1]
    if not value_text:
        return None
    return (name, value_text)


def _parse_compound(text: str, pos: int) -> tuple[Compound | None, int]:
    """Parse one compound selector starting at `pos`. None = unsupported (bail)."""
    length = len(text)
    tag: str | None = None
    root = False
    ids: list[str] = []
    classes: list[str] = []
    attrs: list[tuple[str, str | None]] = []
    matched_anything = False

    if pos < length and _RE_COMPOUND_START.match(text, pos):
        if text[pos] == "*":
            pos += 1
        else:
            ident_match = _RE_IDENT.match(text, pos)
            assert ident_match, f"compound-start char must begin an identifier: {text[pos:pos + 10]!r}"
            tag = ident_match.group(0).lower()
            pos = ident_match.end()
        matched_anything = True

    while pos < length and text[pos] not in _COMBINATOR_STOP_CHARS:
        ch = text[pos]
        if ch == ".":
            ident_match = _RE_IDENT.match(text, pos + 1)
            if not ident_match:
                return None, pos
            classes.append(ident_match.group(0))
            pos = ident_match.end()
        elif ch == "#":
            ident_match = _RE_IDENT.match(text, pos + 1)
            if not ident_match:
                return None, pos
            ids.append(ident_match.group(0))
            pos = ident_match.end()
        elif ch == "[":
            close = text.find("]", pos)
            if close == -1:
                return None, pos
            attr = _parse_attr_selector(text[pos + 1:close])
            if attr is None:
                return None, pos
            attrs.append(attr)
            pos = close + 1
        elif ch == ":":
            colon_width = 2 if text[pos:pos + 2] == "::" else 1
            ident_match = _RE_IDENT.match(text, pos + colon_width)
            if not ident_match:
                return None, pos
            name = ident_match.group(0).lower()
            end = ident_match.end()
            if end < length and text[end] == "(":
                close = _find_paren_close(text, end)
                if close is None:
                    return None, pos
                end = close + 1
            if colon_width == 1 and name == "root":
                root = True
            pos = end
        else:
            return None, pos
        matched_anything = True

    if not matched_anything:
        return None, pos
    return Compound(tag=tag, ids=tuple(ids), classes=tuple(classes), attrs=tuple(attrs), root=root), pos


def _parse_complex(selector_text: str) -> Complex | None:
    text = selector_text.strip()
    if not text or "\\" in text or "&" in text or "+" in text or "~" in text:
        return None
    lowered = text.lower()
    if any(banned in lowered for banned in _BANNED_PSEUDOS):
        return None

    compounds: list[Compound] = []
    combinators: list[str] = []
    pos = 0
    length = len(text)
    expect_compound = True
    max_iterations = length + 1
    iterations = 0

    while pos < length:
        iterations += 1
        assert iterations <= max_iterations, "selector parse loop exceeded text length — malformed input?"

        if expect_compound:
            compound, pos = _parse_compound(text, pos)
            if compound is None:
                return None
            compounds.append(compound)
            expect_compound = False
            continue

        whitespace_start = pos
        while pos < length and text[pos].isspace():
            pos += 1
        if pos < length and text[pos] == ">":
            combinators.append(">")
            pos += 1
            while pos < length and text[pos].isspace():
                pos += 1
        elif pos > whitespace_start:
            combinators.append(" ")
        else:
            return None  # two compounds with no separating combinator
        expect_compound = True

    if expect_compound:
        return None  # trailing combinator with nothing after it
    assert len(combinators) == len(compounds) - 1, "one combinator between each pair of compounds"
    return Complex(compounds=tuple(compounds), combinators=tuple(combinators))


def _split_top_level_commas(text: str) -> list[str]:
    parts = []
    depth = 0
    quote: str | None = None
    start = 0
    for i, ch in enumerate(text):
        if quote:
            if ch == quote:
                quote = None
            continue
        if ch in "\"'":
            quote = ch
        elif ch == "[":
            depth += 1
        elif ch == "]":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            parts.append(text[start:i])
            start = i + 1
    parts.append(text[start:])
    return parts


def parse_selector_list(prelude: str) -> tuple[Complex, ...] | None:
    """Parse a top-level comma-separated selector list. None = unsupported (bail)."""
    assert isinstance(prelude, str), f"prelude must be str: {type(prelude)!r}"
    complexes = []
    for part in _split_top_level_commas(prelude):
        complex_selector = _parse_complex(part)
        if complex_selector is None:
            return None
        complexes.append(complex_selector)
    if not complexes:
        return None
    return tuple(complexes)


def _strip_dynamic_classes(compound: Compound, known_classes: frozenset[str]) -> Compound | None:
    """Drop selector classes JS toggles at runtime (not present anywhere in the
    static/script-built markup). None = the compound had ONLY such classes and
    nothing else, so it no longer identifies anything ("became empty")."""
    kept_classes = tuple(c for c in compound.classes if c in known_classes)
    had_only_classes = compound.tag is None and not compound.ids and not compound.attrs and not compound.root
    if compound.classes and had_only_classes and not kept_classes:
        return None
    return compound if kept_classes == compound.classes else compound._replace(classes=kept_classes)


def _loosen_for_dynamic_classes(complex_selector: Complex, known_classes: frozenset[str]) -> tuple[Complex | None, bool]:
    """Apply _strip_dynamic_classes across a whole selector. The subject
    (rightmost compound) becoming empty means the whole selector matches
    nothing (None, False). An ancestor compound becoming empty is dropped
    along with its combinator — collapsing that link to whichever neighbors
    survive, connected by the loosest (descendant) combinator. Superset
    matching (finding more than the "real" browser would) is acceptable;
    under-matching (missing a real target) is not.

    Returns (loosened_complex_or_None, was_loosened) — was_loosened is True
    iff ANY compound actually lost a class (dropped entirely, or narrowed).
    A match found through a loosened selector is a SUPERSET guess, not a
    verified one — callers must treat it the same as crossing UNKNOWN_PARENT
    ancestry (maybe, never a definite match).
    """
    subject = _strip_dynamic_classes(complex_selector.compounds[-1], known_classes)
    if subject is None:
        return None, False

    kept: list[Compound | None] = [
        _strip_dynamic_classes(c, known_classes) for c in complex_selector.compounds[:-1]
    ] + [subject]
    was_loosened = any(
        stripped is None or stripped.classes != original.classes
        for original, stripped in zip(complex_selector.compounds, kept)
    )

    compounds: list[Compound] = []
    combinators: list[str] = []
    loosen_next_link = False
    for i, compound in enumerate(kept):
        if compound is None:
            loosen_next_link = True
            continue
        if compounds:
            combinators.append(" " if loosen_next_link else complex_selector.combinators[i - 1])
        compounds.append(compound)
        loosen_next_link = False

    assert compounds, "subject compound must always survive _loosen_for_dynamic_classes"
    return Complex(compounds=tuple(compounds), combinators=tuple(combinators)), was_loosened


Indexes = tuple[dict[str, list[int]], dict[str, list[int]], dict[str, list[int]]]


def build_indexes(dom: Dom) -> Indexes:
    """(by_tag, by_class, by_id) node-index lookups for `dom`. Building this
    is O(N) — callers matching several selectors against the SAME Dom (e.g.
    var_scope.analyze, one call per distinct rule prelude in a file) should
    build it once and pass it to every match() call rather than letting each
    call rebuild it from scratch."""
    by_tag: dict[str, list[int]] = {}
    by_class: dict[str, list[int]] = {}
    by_id: dict[str, list[int]] = {}
    for i, node in enumerate(dom.nodes):
        by_tag.setdefault(node.tag, []).append(i)
        for class_name in node.classes:
            by_class.setdefault(class_name, []).append(i)
        if node.id:
            by_id.setdefault(node.id, []).append(i)
    return by_tag, by_class, by_id


def _subject_candidates(
    subject: Compound, by_tag: dict[str, list[int]], by_class: dict[str, list[int]],
    by_id: dict[str, list[int]], all_nodes: tuple[int, ...],
) -> tuple[int, ...]:
    if subject.ids:
        return tuple(by_id.get(subject.ids[0], ()))
    if subject.classes:
        return tuple(by_class.get(subject.classes[0], ()))
    if subject.tag is not None:
        return tuple(by_tag.get(subject.tag, ()))
    return all_nodes


def _compound_matches(node_index: int, compound: Compound, dom: Dom) -> bool:
    node = dom.nodes[node_index]
    if node.tag in _NON_RENDERED_TAGS:
        return False
    if compound.root and not (node.tag == "html" and node.origin == "markup"):
        return False
    if compound.tag is not None and node.tag != compound.tag:
        return False
    if compound.ids and any(node.id != wanted for wanted in compound.ids):
        return False
    if compound.classes and not all(c in node.classes for c in compound.classes):
        return False
    for name, value in compound.attrs:
        if name not in node.attrs:
            return False
        if value is not None and node.attrs[name] != value:
            return False
    return True


def _ancestor_candidates(
    anchor_node: int, position: int, compounds: tuple[Compound, ...], combinators: tuple[str, ...], dom: Dom,
) -> tuple[tuple[int, ...], bool]:
    """Candidates for compounds[position], searched from anchor_node's parent
    upward, following combinators[position]'s rule. Returns (candidates, is_maybe)
    — is_maybe means the walk crossed UNKNOWN_PARENT (script-built ancestry)."""
    combinator = combinators[position]
    parent = dom.nodes[anchor_node].parent

    if combinator == ">":
        if parent == UNKNOWN_PARENT:
            return (), True
        if parent is None:
            return (), False
        if _compound_matches(parent, compounds[position], dom):
            return (parent,), False
        return (), False

    candidates: list[int] = []
    current = parent
    steps = 0
    max_steps = len(dom.nodes) + 1
    while current is not None and current != UNKNOWN_PARENT:
        steps += 1
        assert steps <= max_steps, "ancestor walk exceeded node count — parent cycle?"
        if _compound_matches(current, compounds[position], dom):
            candidates.append(current)
        current = dom.nodes[current].parent
    return tuple(candidates), current == UNKNOWN_PARENT


def _new_search_frame(
    anchor: int, position: int, compounds: tuple[Compound, ...], combinators: tuple[str, ...], dom: Dom,
) -> list:
    """One memoized-search stack frame for `search(anchor, position)`: can an
    ancestor of `anchor` satisfy compounds[position], compounds[position-1],
    ..., compounds[0]? candidates/is_maybe are fixed at creation time (they
    depend only on anchor+position); next_index and saw_maybe advance as the
    frame's candidates are tried."""
    candidates, is_maybe = _ancestor_candidates(anchor, position, compounds, combinators, dom)
    return [anchor, position, candidates, 0, is_maybe]  # [anchor, position, candidates, next_index, saw_maybe]


def _match_from_subject(node_index: int, compounds: tuple[Compound, ...], combinators: tuple[str, ...], dom: Dom):
    """True / False / "maybe" for whether node_index (already known to match
    the subject compound) satisfies the rest of the ancestry chain.

    Iterative, memoized backtracking (no recursion): search(anchor, position)
    — "does some ancestor of `anchor` satisfy compounds[position..0]" — is a
    pure function of (anchor, position), so each pair is ever computed once.
    Without this, a selector like "nav div div div div span" over deeply
    nested markup revisits the same (anchor, position) pair exponentially
    many times (one path per combination of ancestor choices at each level);
    with it, work is bounded by the number of distinct (anchor, position)
    pairs actually reachable, each doing O(nodes) of ancestor-walk work.
    """
    if len(compounds) == 1:
        return True

    memo: dict[tuple[int, int], bool | str] = {}
    stack = [_new_search_frame(node_index, len(compounds) - 2, compounds, combinators, dom)]
    max_steps = (len(dom.nodes) + 2) * (len(dom.nodes) + 2) * (len(compounds) + 2) + 16
    steps = 0

    while stack:
        steps += 1
        assert steps <= max_steps, "selector backtracking exceeded bound — cycle in ancestry?"
        frame = stack[-1]
        anchor, position, candidates, next_index, saw_maybe = frame

        if next_index >= len(candidates):
            result = "maybe" if saw_maybe else False
            memo[(anchor, position)] = result
            stack.pop()
            if not stack:
                return result
            parent_frame = stack[-1]
            if result == "maybe":
                parent_frame[4] = True
            continue

        frame[3] += 1  # advance next_index for this frame
        candidate = candidates[next_index]
        if position == 0:
            return True  # existence of a match at the chain's root is enough

        key = (candidate, position - 1)
        cached = memo.get(key)
        if cached is None:
            stack.append(_new_search_frame(candidate, position - 1, compounds, combinators, dom))
            continue
        assert cached is not True, "search(anchor, position) is only ever memoized as False or 'maybe'"
        if cached == "maybe":
            frame[4] = True
        # cached is False: this candidate's ancestry doesn't satisfy the
        # remaining chain either — move on to the frame's next candidate.

    assert False, "unreachable: the initial frame always ends by popping (and returning) above"


def match(selectors: tuple[Complex, ...], dom: Dom, indexes: Indexes | None = None) -> MatchResult:
    """Every node any branch of `selectors` matches against `dom`.

    `indexes` is build_indexes(dom) — pass it when matching several selector
    lists against the same Dom (var_scope.analyze does, one call per
    distinct rule prelude) so each call doesn't rebuild it from scratch;
    left as None, match() builds its own (still correct, just slower across
    repeated calls).

    A node is "maybe" (unverified) if EVERY branch that reached it either
    crossed UNKNOWN_PARENT ancestry or only matched via a selector loosened
    to drop a JS-only class (a superset guess, not a verified match) — a
    definite match from any branch always wins for that node, even if
    another branch only reached it as maybe.
    """
    assert isinstance(selectors, tuple), f"selectors must be a tuple: {type(selectors)!r}"
    assert isinstance(dom, Dom), f"dom must be a Dom: {type(dom)!r}"

    by_tag, by_class, by_id = indexes if indexes is not None else build_indexes(dom)
    all_nodes = tuple(range(len(dom.nodes)))

    definite: set[int] = set()
    maybe: set[int] = set()

    for complex_selector in selectors:
        loosened, was_loosened = _loosen_for_dynamic_classes(complex_selector, dom.known_classes)
        if loosened is None:
            continue
        subject = loosened.compounds[-1]
        for node_index in _subject_candidates(subject, by_tag, by_class, by_id, all_nodes):
            if not _compound_matches(node_index, subject, dom):
                continue
            outcome = _match_from_subject(node_index, loosened.compounds, loosened.combinators, dom)
            if outcome is True and not was_loosened:
                definite.add(node_index)
            elif outcome is True or outcome == "maybe":
                maybe.add(node_index)

    maybe -= definite
    return MatchResult(nodes=tuple(sorted(definite | maybe)), maybe=frozenset(maybe))
