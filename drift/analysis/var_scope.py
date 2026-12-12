"""
analysis/var_scope.py — for every var() use in a design file, which data-drift
element(s) govern it and what the value resolves to.

The file text gives the uses (line, fallback, the rule's selector or the
inline style they sit in); the caller asks the real browser (capture/browser.py
var_targets, with the selectors from browser_selectors()) which elements each
selector or style attribute lands on and their data-drift ancestry.
resolve()/use_status() take already-resolved param data from the caller
(cmd_quality.params_by_key).

Shared by lint.py and `drift elements resolve`.
"""

import re
from typing import Iterable, Mapping, NamedTuple

from drift.analysis.css import find_var_calls
from drift.analysis.scan import scan_html


class Target(NamedTuple):
    element: str               # label of the first element collapsed into this target, e.g. "div#main.card"
    chain: tuple[str, ...]     # data-drift keys ancestor-or-self, nearest first; () = untagged
    count: int                 # elements collapsed into this target (same chain)


class VarScope(NamedTuple):
    name: str                   # "--radius"
    fallback: str | None
    line: int
    context: str                # "rule" | "inline"
    selector: str | None        # rule prelude (None for inline)
    match: str                  # "matched" | "no-match" | "unsupported"
    targets: tuple[Target, ...]


class ScopeReport(NamedTuple):
    uses: tuple[VarScope, ...]
    keys: tuple[str, ...]       # every data-drift key on the live page (scanned from text without one), deduped


class Resolution(NamedTuple):
    key: str
    value: str
    source: str                 # "param" | "element-pref" | "role-pref" | "global-pref"
    inherited: bool


ParamsByKey = Mapping[str, Mapping[str, tuple[str, str]]]

# States and pseudo-elements a static page never shows: strip them so
# `.btn:hover` is matched as `.btn`.
_RE_DYNAMIC_PSEUDO = re.compile(
    r"::?(?:hover|focus-visible|focus-within|focus|active|visited|link|target|before|after|placeholder"
    r"|selection|marker|first-line|first-letter|backdrop|file-selector-button|-webkit-[\w-]+|-moz-[\w-]+)(?![\w-])",
    re.IGNORECASE,
)


def _queryable(prelude: str | None) -> str | None:
    """The selector to ask the browser, or None if it can't be matched on its own
    (no selector of its own, or an `&` in it)."""
    if prelude is None or "&" in prelude:
        return None
    selector = _RE_DYNAMIC_PSEUDO.sub("", prelude).strip()
    return selector or None


def _group(elements: list[dict]) -> tuple[Target, ...]:
    """Collapse elements sharing a chain into one Target, first element's label, in order."""
    first: dict[tuple[str, ...], str] = {}
    counts: dict[tuple[str, ...], int] = {}
    for el in elements:
        chain = tuple(el["chain"])
        first.setdefault(chain, el["element"])
        counts[chain] = counts.get(chain, 0) + 1
    return tuple(Target(label, chain, counts[chain]) for chain, label in first.items())


def _dedupe(values: Iterable[str]) -> tuple[str, ...]:
    return tuple(dict.fromkeys(values))


def _is_key(value: str) -> bool:
    """"role/variant" with both halves non-empty and untrimmed."""
    role, slash, variant = value.partition("/")
    return bool(slash and role and variant and role == role.strip() and variant == variant.strip())


def browser_selectors(text: str) -> list[str] | None:
    """The selectors to ask the browser about, or None when `text` has no var() use (no browser needed)."""
    calls = find_var_calls(text)
    if not calls:
        return None
    return list(_dedupe(q for c in calls if c.context == "rule" and (q := _queryable(c.selector))))


def analyze(text: str, live: dict | None) -> ScopeReport:
    """For every var() use in `text`, its governing data-drift element(s), read
    from `live` (browser.var_targets for the same file and browser_selectors(text)).

    With live None (no browser, or it failed), every use comes back "unsupported"
    with no targets and keys come from the text scan, so lint still runs with
    its generic messages.
    """
    assert isinstance(text, str), f"text must be str: {type(text)!r}"
    calls = find_var_calls(text)

    uses = []
    for call in calls:
        match, targets = "unsupported", ()
        if live is not None:
            if call.context == "rule":
                query = _queryable(call.selector)
                elements = live["matches"].get(query) if query else None
            else:
                elements = [el for el in live["inline"] if el["style"] == call.style]
            if elements is not None:
                match, targets = ("matched", _group(elements)) if elements else ("no-match", ())
        uses.append(VarScope(call.name, call.fallback, call.line, call.context, call.selector, match, targets))

    if live is not None:
        keys = _dedupe(k for k in live["keys"] if _is_key(k))
    else:
        keys = _dedupe(e.key for e in scan_html(text).elements)
    return ScopeReport(uses=tuple(uses), keys=keys)


def governing_keys(targets: Iterable[Target]) -> tuple[str, ...]:
    """Distinct chain[0] (the nearest governing key) over targets that have one, source order."""
    return _dedupe(t.chain[0] for t in targets if t.chain)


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
    across all of its targets. "unknown": no targets to judge by."""
    if not use.targets:
        return "unknown"
    resolved = [resolve(target, use.name[2:], params) is not None for target in use.targets]
    if all(resolved):
        return "resolved"
    if not any(resolved):
        return "unresolved"
    return "partial"
