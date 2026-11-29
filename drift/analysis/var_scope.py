"""
analysis/var_scope.py — for every var() use in a design file, which data-drift
element(s) govern it and what the value actually resolves to. Pure:
analyze(text) -> ScopeReport. No file or DB I/O — resolve()/use_status() take
already-resolved param data from the caller (cmd_quality.params_by_key).

One implementation shared by lint.py (item 1/3's key-aware messages) and
cmd_elements.py's `drift elements resolve` (item 2) — both need the same
answer to "what governs this var(), and does it resolve".
"""

import bisect
from typing import Iterable, Mapping, NamedTuple

from drift.analysis import dom as dom_analysis
from drift.analysis import selectors as selectors_analysis
from drift.analysis.normalize import RuleBlock, VarCall, css_rule_blocks, find_var_calls


class Target(NamedTuple):
    element: str              # Dom.describe of the first node collapsed into this target
    origin: str                # "markup" | "script"
    chain: tuple[str, ...]     # drift keys ancestor-or-self, nearest first
    complete: bool
    count: int                  # nodes collapsed into this target (same chain + completeness)
    maybe: bool = False          # True iff this target's match is unverified (see selectors.MatchResult.maybe) —
                                  # use_status must never call such a target "resolved" or "unresolved" on its own.


class VarScope(NamedTuple):
    name: str                   # "--radius"
    fallback: str | None
    line: int
    start: int
    context: str                # "rule" | "inline"
    selector: str | None        # rule prelude (None for inline)
    match: str                  # "matched" | "approximate" | "no-match" | "unsupported"
    targets: tuple[Target, ...]


class ScopeReport(NamedTuple):
    uses: tuple[VarScope, ...]
    keys: tuple[str, ...]       # every data-drift key in the file (markup + script), deduped, source order


class Resolution(NamedTuple):
    key: str
    value: str
    source: str                 # "param" | "element-pref" | "role-pref" | "global-pref"
    inherited: bool


ParamsByKey = Mapping[str, Mapping[str, tuple[str, str]]]


def _innermost_block(sorted_blocks: list[RuleBlock], offset: int) -> RuleBlock | None:
    """The smallest rule block containing `offset` — a var() nested inside a
    native-CSS-nesting inner block must resolve against THAT block, not its
    (larger) enclosing rule.

    `sorted_blocks` must already be sorted ascending by `.start`. css_rule_blocks's
    blocks form a laminar family (properly nested or disjoint, never partially
    overlapping), so a nested block always starts strictly later than its
    enclosing block — meaning that among the blocks starting at-or-before
    `offset`, scanning backward from the largest start, the FIRST one that
    actually contains `offset` is necessarily the innermost one.
    """
    index = bisect.bisect_right(sorted_blocks, offset, key=lambda block: block.start) - 1
    while index >= 0:
        block = sorted_blocks[index]
        if block.start <= offset < block.end:
            return block
        index -= 1
    return None


def _group_targets(node_indices: tuple[int, ...], maybe_nodes: frozenset[int], dom: dom_analysis.Dom) -> tuple[Target, ...]:
    """Collapse matched nodes sharing the same (chain, complete, maybe) into
    one Target, keeping the first node's describe() and origin, counting the rest."""
    order: list[tuple[tuple[str, ...], bool, bool]] = []
    by_key: dict[tuple[tuple[str, ...], bool, bool], dict] = {}
    for node_index in node_indices:
        chain, complete = dom.chain(node_index)
        group_key = (chain, complete, node_index in maybe_nodes)
        if group_key not in by_key:
            by_key[group_key] = {"element": dom.describe(node_index), "origin": dom.nodes[node_index].origin, "count": 0}
            order.append(group_key)
        by_key[group_key]["count"] += 1
    return tuple(
        Target(
            element=by_key[key]["element"], origin=by_key[key]["origin"], chain=key[0], complete=key[1],
            count=by_key[key]["count"], maybe=key[2],
        )
        for key in order
    )


def _analyze_rule(
    call: VarCall, block: RuleBlock, dom: dom_analysis.Dom,
    selector_cache: dict[str, tuple[selectors_analysis.Complex, ...] | None],
    match_cache: dict[str, selectors_analysis.MatchResult],
    indexes: selectors_analysis.Indexes,
) -> VarScope:
    if block.prelude is None:
        return VarScope(call.name, call.fallback, call.line, call.start, "rule", None, "unsupported", ())

    prelude = block.prelude
    if prelude not in selector_cache:
        selector_cache[prelude] = selectors_analysis.parse_selector_list(prelude)
    selectors = selector_cache[prelude]
    if selectors is None:
        return VarScope(call.name, call.fallback, call.line, call.start, "rule", prelude, "unsupported", ())

    if prelude not in match_cache:
        match_cache[prelude] = selectors_analysis.match(selectors, dom, indexes)
    result = match_cache[prelude]
    if not result.nodes:
        return VarScope(call.name, call.fallback, call.line, call.start, "rule", prelude, "no-match", ())

    targets = _group_targets(result.nodes, result.maybe, dom)
    match_kind = "approximate" if result.maybe else "matched"
    return VarScope(call.name, call.fallback, call.line, call.start, "rule", prelude, match_kind, targets)


def _analyze_inline(call: VarCall, node_index: int | None, dom: dom_analysis.Dom) -> VarScope:
    if node_index is None:
        return VarScope(call.name, call.fallback, call.line, call.start, "inline", None, "unsupported", ())
    chain, complete = dom.chain(node_index)
    target = Target(element=dom.describe(node_index), origin=dom.nodes[node_index].origin, chain=chain, complete=complete, count=1)
    return VarScope(call.name, call.fallback, call.line, call.start, "inline", None, "matched", (target,))


def _collect_file_keys(dom: dom_analysis.Dom) -> tuple[str, ...]:
    """Every data-drift key in the file, markup + script, deduped, source order."""
    keys: list[str] = []
    seen: set[str] = set()
    for node in dom.nodes:
        if node.drift_key is not None and node.drift_key not in seen:
            seen.add(node.drift_key)
            keys.append(node.drift_key)
    for key in dom.script_keys:
        if key not in seen:
            seen.add(key)
            keys.append(key)
    return tuple(keys)


def _degraded_report(text: str) -> ScopeReport:
    """Last-resort fallback when the normal analysis pipeline below raises on
    some malformed/edge-case input (e.g. a stdlib HTMLParser AssertionError
    on '<![foo[ ]]>' inside dom.parse_dom). Every var() use degrades to
    "unsupported" with no targets, so lint falls back to its placeholder
    messaging instead of a caller seeing a crash. If even finding the var()
    uses themselves fails, degrade all the way to an empty report.
    """
    try:
        sorted_blocks = sorted(css_rule_blocks(text), key=lambda block: block.start)
        calls = find_var_calls(text)
    except Exception:
        return ScopeReport(uses=(), keys=())

    uses = []
    for call in calls:
        block = _innermost_block(sorted_blocks, call.start)
        context, selector = ("rule", block.prelude) if block is not None else ("inline", None)
        uses.append(VarScope(call.name, call.fallback, call.line, call.start, context, selector, "unsupported", ()))
    return ScopeReport(uses=tuple(uses), keys=())


def _analyze_impl(text: str) -> ScopeReport:
    dom = dom_analysis.parse_dom(text)
    sorted_blocks = sorted(css_rule_blocks(text), key=lambda block: block.start)
    indexes = selectors_analysis.build_indexes(dom)
    selector_cache: dict[str, tuple[selectors_analysis.Complex, ...] | None] = {}
    match_cache: dict[str, selectors_analysis.MatchResult] = {}

    uses = []
    for call in find_var_calls(text):
        block = _innermost_block(sorted_blocks, call.start)
        if block is not None:
            uses.append(_analyze_rule(call, block, dom, selector_cache, match_cache, indexes))
        else:
            uses.append(_analyze_inline(call, dom.node_for_style_offset(call.start), dom))

    return ScopeReport(uses=tuple(uses), keys=_collect_file_keys(dom))


def analyze(text: str) -> ScopeReport:
    """For every var() use in `text`, work out its governing data-drift
    element(s). Rule uses: match the rule's own selector against the file's
    DOM. Inline (style="") uses: the element that attribute belongs to.

    Never raises: a failure anywhere in the pipeline (most notably dom.py's
    HTMLParser-based parse_dom, which can hit stdlib bugs on pathological
    markup) degrades to _degraded_report rather than propagating a crash up
    through lint/cmd_elements to the CLI.
    """
    assert isinstance(text, str), f"text must be str: {type(text)!r}"
    try:
        return _analyze_impl(text)
    except Exception:
        return _degraded_report(text)


def governing_keys(targets: Iterable[Target]) -> tuple[str, ...]:
    """Distinct chain[0] (the nearest governing key) over targets that have one, source order."""
    keys: list[str] = []
    seen: set[str] = set()
    for target in targets:
        if target.chain and target.chain[0] not in seen:
            seen.add(target.chain[0])
            keys.append(target.chain[0])
    return tuple(keys)


def resolve(target: Target, bare_name: str, params: ParamsByKey) -> Resolution | None:
    """Walk target.chain nearest -> farthest; the first key whose params
    define `bare_name` wins — the same rule CSS custom-property inheritance
    follows against generate_elements_css's [data-drift] blocks."""
    assert bare_name and bare_name.strip(), "bare_name must not be empty"
    for key in target.chain:
        entry = params.get(key)
        if entry and bare_name in entry:
            value, source = entry[bare_name]
            return Resolution(key=key, value=value, source=source, inherited=key != target.chain[0])
    return None


def use_status(use: VarScope, params: ParamsByKey) -> str:
    """"resolved" | "unresolved" | "partial" | "unknown" for one var() use,
    across all of its (possibly several, if the selector matched more than
    one governing chain) targets.

    A target.maybe=True target (unverified: crossed UNKNOWN_PARENT ancestry,
    or only matched via a selector loosened to drop a JS-only class) is a
    superset guess, not a confirmed match — it can never by itself make a
    use "resolved" or "unresolved"; the best such a use can report is
    "partial" (something resolved somewhere) or "unknown" (nothing did).
    """
    if not use.targets:
        return "unknown"

    bare_name = use.name[2:]
    resolutions = [resolve(target, bare_name, params) is not None for target in use.targets]

    if any(target.maybe for target in use.targets):
        return "partial" if any(resolutions) else "unknown"

    if all(resolutions):
        return "resolved"
    if all(not resolved and target.complete for resolved, target in zip(resolutions, use.targets)):
        return "unresolved"
    if all(not resolved and not target.complete for resolved, target in zip(resolutions, use.targets)):
        return "unknown"
    return "partial"
