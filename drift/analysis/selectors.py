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
    nodes: tuple[int, ...]
    approximate: bool                              # True = only "maybe" matches (ancestry crossed UNKNOWN_PARENT)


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


def _loosen_for_dynamic_classes(complex_selector: Complex, known_classes: frozenset[str]) -> Complex | None:
    """Apply _strip_dynamic_classes across a whole selector. The subject
    (rightmost compound) becoming empty means the whole selector matches
    nothing (None). An ancestor compound becoming empty is dropped along
    with its combinator — collapsing that link to whichever neighbors
    survive, connected by the loosest (descendant) combinator. Superset
    matching (finding more than the "real" browser would) is acceptable;
    under-matching (missing a real target) is not.
    """
    subject = _strip_dynamic_classes(complex_selector.compounds[-1], known_classes)
    if subject is None:
        return None

    kept: list[Compound | None] = [
        _strip_dynamic_classes(c, known_classes) for c in complex_selector.compounds[:-1]
    ] + [subject]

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
    return Complex(compounds=tuple(compounds), combinators=tuple(combinators))


def _build_indexes(dom: Dom) -> tuple[dict[str, list[int]], dict[str, list[int]], dict[str, list[int]]]:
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


def _match_from_subject(node_index: int, compounds: tuple[Compound, ...], combinators: tuple[str, ...], dom: Dom):
    """True / False / "maybe" for whether node_index (already known to match
    the subject compound) satisfies the rest of the ancestry chain.

    Iterative backtracking (no recursion): a stack of "try these candidate
    ancestors for this compound position" frames, mirroring what a recursive
    descendant-combinator search would do, one candidate at a time.
    """
    if len(compounds) == 1:
        return True

    saw_unknown = False
    candidates, is_maybe = _ancestor_candidates(node_index, len(compounds) - 2, compounds, combinators, dom)
    saw_unknown = saw_unknown or is_maybe
    stack = [[len(compounds) - 2, candidates, 0]]  # [position, candidates, next_candidate_index]
    max_frames = (len(dom.nodes) + 1) * len(compounds) + 4
    steps = 0

    while stack:
        steps += 1
        assert steps <= max_frames, "selector backtracking exceeded bound — cycle in ancestry?"
        position, candidates, next_index = stack[-1]
        if next_index >= len(candidates):
            stack.pop()
            continue
        stack[-1][2] += 1
        candidate = candidates[next_index]
        if position == 0:
            return True
        next_candidates, is_maybe = _ancestor_candidates(candidate, position - 1, compounds, combinators, dom)
        saw_unknown = saw_unknown or is_maybe
        stack.append([position - 1, next_candidates, 0])

    return "maybe" if saw_unknown else False


def match(selectors: tuple[Complex, ...], dom: Dom) -> MatchResult:
    assert isinstance(selectors, tuple), f"selectors must be a tuple: {type(selectors)!r}"
    assert isinstance(dom, Dom), f"dom must be a Dom: {type(dom)!r}"

    by_tag, by_class, by_id = _build_indexes(dom)
    all_nodes = tuple(range(len(dom.nodes)))

    definite: list[int] = []
    approximate: list[int] = []
    seen_definite: set[int] = set()
    seen_approximate: set[int] = set()

    for complex_selector in selectors:
        loosened = _loosen_for_dynamic_classes(complex_selector, dom.known_classes)
        if loosened is None:
            continue
        subject = loosened.compounds[-1]
        for node_index in _subject_candidates(subject, by_tag, by_class, by_id, all_nodes):
            if not _compound_matches(node_index, subject, dom):
                continue
            outcome = _match_from_subject(node_index, loosened.compounds, loosened.combinators, dom)
            if outcome is True and node_index not in seen_definite:
                seen_definite.add(node_index)
                definite.append(node_index)
            elif outcome == "maybe" and node_index not in seen_approximate:
                seen_approximate.add(node_index)
                approximate.append(node_index)

    if definite:
        return MatchResult(nodes=tuple(sorted(definite)), approximate=False)
    return MatchResult(nodes=tuple(sorted(approximate)), approximate=bool(approximate))
