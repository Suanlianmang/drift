"""
analysis/var_scope.py — for every var() use in a design file, which data-drift
element(s) govern it and what the value actually resolves to. Pure:
analyze(text) -> ScopeReport. No file or DB I/O — resolve()/use_status() take
already-resolved param data from the caller (cmd_quality.params_by_key).

One implementation shared by lint.py (item 1/3's key-aware messages) and
cmd_elements.py's `drift elements resolve` (item 2) — both need the same
answer to "what governs this var(), and does it resolve".
"""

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


def _innermost_block(rule_blocks: list[RuleBlock], offset: int) -> RuleBlock | None:
    """The smallest rule block containing `offset` — a var() nested inside a
    native-CSS-nesting inner block must resolve against THAT block, not its
    (larger) enclosing rule."""
    best: RuleBlock | None = None
    for block in rule_blocks:
        if block.start <= offset < block.end:
            if best is None or (block.end - block.start) < (best.end - best.start):
                best = block
    return best


def _group_targets(node_indices: tuple[int, ...], dom: dom_analysis.Dom) -> tuple[Target, ...]:
    """Collapse matched nodes sharing the same (chain, complete) into one
    Target, keeping the first node's describe() and origin, counting the rest."""
    order: list[tuple[tuple[str, ...], bool]] = []
    by_key: dict[tuple[tuple[str, ...], bool], dict] = {}
    for node_index in node_indices:
        chain, complete = dom.chain(node_index)
        group_key = (chain, complete)
        if group_key not in by_key:
            by_key[group_key] = {"element": dom.describe(node_index), "origin": dom.nodes[node_index].origin, "count": 0}
            order.append(group_key)
        by_key[group_key]["count"] += 1
    return tuple(
        Target(element=by_key[key]["element"], origin=by_key[key]["origin"], chain=key[0], complete=key[1], count=by_key[key]["count"])
        for key in order
    )


def _analyze_rule(
    call: VarCall, block: RuleBlock, dom: dom_analysis.Dom,
    selector_cache: dict[str, tuple[selectors_analysis.Complex, ...] | None],
    match_cache: dict[str, selectors_analysis.MatchResult],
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
        match_cache[prelude] = selectors_analysis.match(selectors, dom)
    result = match_cache[prelude]
    if not result.nodes:
        return VarScope(call.name, call.fallback, call.line, call.start, "rule", prelude, "no-match", ())

    targets = _group_targets(result.nodes, dom)
    match_kind = "approximate" if result.approximate else "matched"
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


def analyze(text: str) -> ScopeReport:
    """For every var() use in `text`, work out its governing data-drift
    element(s). Rule uses: match the rule's own selector against the file's
    DOM. Inline (style="") uses: the element that attribute belongs to.
    """
    assert isinstance(text, str), f"text must be str: {type(text)!r}"

    dom = dom_analysis.parse_dom(text)
    rule_blocks = css_rule_blocks(text)
    selector_cache: dict[str, tuple[selectors_analysis.Complex, ...] | None] = {}
    match_cache: dict[str, selectors_analysis.MatchResult] = {}

    uses = []
    for call in find_var_calls(text):
        block = _innermost_block(rule_blocks, call.start)
        if block is not None:
            uses.append(_analyze_rule(call, block, dom, selector_cache, match_cache))
        else:
            uses.append(_analyze_inline(call, dom.node_for_style_offset(call.start), dom))

    return ScopeReport(uses=tuple(uses), keys=_collect_file_keys(dom))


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
    one governing chain) targets."""
    if not use.targets:
        return "unknown"

    bare_name = use.name[2:]
    resolutions = [resolve(target, bare_name, params) is not None for target in use.targets]

    if all(resolutions):
        return "resolved"
    if all(not resolved and target.complete for resolved, target in zip(resolutions, use.targets)):
        return "unresolved"
    if all(not resolved and not target.complete for resolved, target in zip(resolutions, use.targets)):
        return "unknown"
    return "partial"
