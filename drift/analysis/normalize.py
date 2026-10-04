"""analysis/normalize.py — string normalization shared by lint + rule promotion."""

import bisect
import re
from typing import NamedTuple

_RE_HEX = re.compile(r"(?<!&)#[0-9a-fA-F]{3,8}\b")
_RE_WHITESPACE = re.compile(r"\s+")
_RE_CUSTOM_PROP_DECL = re.compile(r"--[\w-]+\s*:\s*[^;]*;?")
_RE_STYLE_CUSTOM_PROP = re.compile(r'--([\w-]+)\s*:\s*([^;]+);?')
_RE_ROOT_BLOCK = re.compile(r":root\s*\{([^}]*)\}", re.IGNORECASE | re.DOTALL)
_RE_CUSTOM_PROP_NAME = re.compile(r"(--[\w-]+)\s*:")
_RE_SCRIPT_TAG = re.compile(r"<script\b[^>]*>.*?</script>", re.IGNORECASE | re.DOTALL)
_RE_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_RE_STYLE_BLOCK = re.compile(r"<style\b[^>]*>(.*?)</style>", re.IGNORECASE | re.DOTALL)
_RE_STYLE_ATTR_REGION = re.compile(r"""(?<![\w-])style\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
_RE_VAR_NAME = re.compile(r"--[\w-]+")
_RE_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_RE_AT_KEYWORD = re.compile(r"@([a-zA-Z-]+)")
_TRANSPARENT_AT_RULES = frozenset({"media", "supports", "container", "layer"})


class VarFallback(NamedTuple):
    name: str        # "--radius"
    fallback: str    # stripped fallback text, "" for `var(--x,)`
    start: int       # offset in ORIGINAL text of the "var(" token
    end: int         # offset just past the matching ")"
    line: int        # 1-based line of `start`


class VarUse(NamedTuple):
    name: str               # "--radius"
    fallback: str | None    # None = no comma; "" = var(--x,)
    line: int               # 1-based


class VarCall(NamedTuple):
    name: str               # "--radius"
    fallback: str | None    # None = no comma; "" = var(--x,)
    start: int              # offset in ORIGINAL text of the "var(" token
    end: int                # offset just past the matching ")"
    line: int               # 1-based line of `start`


class RuleBlock(NamedTuple):
    prelude: str | None     # whitespace-collapsed, comments-stripped selector text; None = non-style block
    start: int              # body start (just after "{")
    end: int                # body end (at the matching "}", or region end if unterminated)


def normalize_value(value: str) -> str:
    """Lowercase + collapse whitespace, for comparing delta to_val strings."""
    assert isinstance(value, str), f"value must be str: {type(value)!r}"
    return _RE_WHITESPACE.sub(" ", value.strip().lower())


def normalize_target(target: str) -> str:
    """Normalize a delta target string the same way, kept as a separate name
    so callers state intent even though the transform is identical today."""
    return normalize_value(target)


def _merge_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Merge overlapping/touching (start, end) spans into a sorted, disjoint list.

    Disjointness is what lets find_raw_hex below use one bisect lookup per
    hex match instead of scanning every span (O((H+S) log S) vs O(H×S)).
    """
    if not spans:
        return []
    spans = sorted(spans)
    merged = [spans[0]]
    for start, end in spans[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return merged


def find_raw_hex(text: str) -> list[str]:
    """Return every raw hex color literal found in a string.

    Excludes hex values that appear as the value of a CSS custom-property
    declaration (--name: #hex;) — that's the token *definition* itself
    (e.g. tokens.css), not a raw-hex violation. Also excludes hex values
    inside a flagged var(--x, #hex) fallback — var-fallback (lint.py's
    check_var_fallback) already reports it, so no-raw-hex doesn't double up.
    Only hex values used directly outside of a token declaration or a
    fallback are flagged by the no-raw-hex lint rule (check_no_raw_hex).
    """
    excluded_spans = _merge_spans(
        [m.span() for m in _RE_CUSTOM_PROP_DECL.finditer(text)]
        + [(f.start, f.end) for f in find_var_fallbacks(text)]
    )
    excluded_starts = [start for start, _ in excluded_spans]

    results = []
    for m in _RE_HEX.finditer(text):
        pos = m.start()
        index = bisect.bisect_right(excluded_starts, pos) - 1
        if index >= 0 and pos < excluded_spans[index][1]:
            continue
        results.append(m.group(0))
    return results


def css_regions(text: str) -> list[tuple[int, int]]:
    """(start, end) spans of CSS in an HTML doc: <style>...</style> bodies and
    style="..."/'...' attribute values. Offsets are in the original text.

    Known limitation: _RE_STYLE_ATTR_REGION matches any literal `style="..."`
    text, including inside the page body or a <pre>/<code> block that merely
    displays markup as text rather than being live CSS. Not fixed — rare in
    practice (design files aren't documentation pages) and masking every
    <pre>/<code> block would risk swallowing real style="" attributes too.
    """
    masked = _RE_SCRIPT_TAG.sub(lambda m: " " * len(m.group(0)), text)
    masked = _RE_HTML_COMMENT.sub(lambda m: " " * len(m.group(0)), masked)

    regions = [m.span(1) for m in _RE_STYLE_BLOCK.finditer(masked)]
    for m in _RE_STYLE_ATTR_REGION.finditer(masked):
        regions.append(m.span(1) if m.group(1) is not None else m.span(2))
    regions.sort()
    for start, end in regions:
        assert start <= end, f"css region start must not exceed end: {(start, end)!r}"
    return regions


def _skip_quoted_string(text: str, start: int, end: int) -> int:
    """Return the offset just past the string that opens at `start` (text[start] is the quote char)."""
    quote = text[start]
    pos = start + 1
    while pos < end:
        if text[pos] == "\\":
            pos += 2
            continue
        if text[pos] == quote:
            return pos + 1
        pos += 1
    return end


def _skip_css_comment(text: str, start: int, end: int) -> int:
    """text[start:start+2] is "/*" — return the offset just past the matching "*/",
    or `end` if the comment is unterminated within the region."""
    assert text[start:start + 2] == "/*", f"_skip_css_comment must start at a comment open: {text[start:start + 2]!r}"
    close = text.find("*/", start + 2, end)
    return (close + 2) if close != -1 else end


def _find_matching_paren_close(text: str, start: int, end: int) -> int | None:
    """Scan from `start` (depth already 1, i.e. inside one open paren) for the
    matching `)`, honoring nested parens, comments and quoted strings. None
    if the region ends before depth returns to 0.
    """
    depth = 1
    pos = start
    while pos < end:
        ch = text[pos]
        if ch == "/" and text[pos:pos + 2] == "/*":
            pos = _skip_css_comment(text, pos, end)
            continue
        if ch in "'\"":
            pos = _skip_quoted_string(text, pos, end)
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                return pos
        pos += 1
    return None


def _preceded_by_identifier_char(text: str, index: int) -> bool:
    """True if text[index - 1] could be part of the same identifier as text[index]
    (alnum, `-`, or `_`) — used to reject "var(" matches inside a longer token
    like "--myvar(" or "somevar(" rather than a real var() call."""
    if index == 0:
        return False
    previous_char = text[index - 1]
    return previous_char.isalnum() or previous_char in "-_"


def _find_var_calls_in_region(
    text: str, start: int, end: int, newline_offsets: list[int]
) -> list[tuple[str, str | None, int, int, int]]:
    """Every var() call in one region, with or without a fallback.

    Returns (name, fallback, start, end, line) tuples — fallback is None when
    the call has no comma (`var(--x)`), matching VarUse's convention.
    """
    results: list[tuple[str, str | None, int, int, int]] = []
    i = start
    while i < end:
        ch = text[i]
        if ch == "/" and text[i:i + 2] == "/*":
            i = _skip_css_comment(text, i, end)
            continue
        if ch in "'\"":
            i = _skip_quoted_string(text, i, end)
            continue

        is_var_call = text[i:i + 4].lower() == "var(" and not _preceded_by_identifier_char(text, i)
        if not is_var_call:
            i += 1
            continue

        var_start = i
        pos = i + 4
        while pos < end and text[pos].isspace():
            pos += 1
        name_match = _RE_VAR_NAME.match(text, pos)
        if not name_match:
            i += 1
            continue
        name = name_match.group(0)
        pos = name_match.end()
        while pos < end and text[pos].isspace():
            pos += 1
        if pos >= end:
            i += 1
            continue

        if text[pos] == ")":
            line = bisect.bisect_right(newline_offsets, var_start) + 1
            results.append((name, None, var_start, pos + 1, line))
            i = pos + 1
            continue
        if text[pos] != ",":
            i += 1
            continue

        comma = pos
        close = _find_matching_paren_close(text, comma + 1, end)
        if close is None:
            i += 1
            continue
        fallback = text[comma + 1:close].strip()
        line = bisect.bisect_right(newline_offsets, var_start) + 1
        results.append((name, fallback, var_start, close + 1, line))
        # Continue from comma+1, not close+1, so a nested var(--b, red)
        # inside this fallback is also found.
        i = comma + 1
    return results


def find_var_calls(text: str) -> list[VarCall]:
    """Every var() call in CSS regions (style blocks + style attrs), with or
    without a fallback (nested fallback var() calls included), sorted by
    position in the text. Shared basis for find_var_uses and
    find_var_fallbacks below — both are just filters/projections over this.
    """
    # Computed once up front (single O(n) pass) so _find_var_calls_in_region
    # can look up a match's line number with bisect instead of re-counting
    # newlines from the start of the text for every match (was O(n) per match).
    newline_offsets = [i for i, ch in enumerate(text) if ch == "\n"]

    calls = []
    for start, end in css_regions(text):
        calls.extend(_find_var_calls_in_region(text, start, end, newline_offsets))
    calls.sort(key=lambda call: call[2])  # sort by start offset
    for _name, _fallback, call_start, _end, _line in calls:
        assert text[call_start:call_start + 4].lower() == "var(", f"var() call start must point at a var( token: {call_start!r}"
    return [VarCall(name, fallback, start, end, line) for name, fallback, start, end, line in calls]


def find_var_fallbacks(text: str) -> list[VarFallback]:
    """Every var() carrying a fallback, inside CSS regions only. var(--x)
    without a comma is never returned. Nested var() inside a fallback is
    scanned too.
    """
    return [
        VarFallback(call.name, call.fallback, call.start, call.end, call.line)
        for call in find_var_calls(text) if call.fallback is not None
    ]


def find_var_uses(text: str) -> list[VarUse]:
    """Every var() call in CSS regions, with or without a fallback (nested
    fallback var() calls included), sorted by position in the text.
    """
    return [VarUse(call.name, call.fallback, call.line) for call in find_var_calls(text)]


def find_root_custom_properties(text: str) -> list[str]:
    """Return every custom-property name declared inside a `:root { ... }` block.

    A `:root`-scoped custom property declared in a design file's own <style>
    duplicates what drift's shared element-param system (data-drift +
    elements.css — server/inline.py's inject_elements_css) is meant to own,
    so a global/role-scope theme change won't propagate to this file. Flagged
    by lint.py's check_local_root_tokens.
    """
    names = []
    for block in _RE_ROOT_BLOCK.finditer(text):
        names.extend(m.group(1) for m in _RE_CUSTOM_PROP_NAME.finditer(block.group(1)))
    return names


def is_hex_color(value: str) -> bool:
    """True if value looks like a #rgb/#rrggbb/#rrggbbaa literal."""
    return bool(_RE_HEX.fullmatch(value.strip()))


def parse_custom_properties(style: str) -> dict[str, str]:
    """Parse a `style="--name: value; --other: value2"` attribute into a dict.

    Pure string parsing shared by the scanner (cmd_quality.py's run_scan
    reads a data-drift element's inline style override) — this belongs
    here, not inline in the CLI layer, for the same reason scan_html does:
    it's parsing, not orchestration.
    """
    return {m.group(1): m.group(2).strip() for m in _RE_STYLE_CUSTOM_PROP.finditer(style)}


def _style_block_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) spans of every <style>...</style> BODY, masking scripts
    and HTML comments first (same masking css_regions uses) so a "<style>"
    string sitting inside either one isn't mistaken for a real block.
    """
    masked = _RE_SCRIPT_TAG.sub(lambda m: " " * len(m.group(0)), text)
    masked = _RE_HTML_COMMENT.sub(lambda m: " " * len(m.group(0)), masked)
    return [m.span(1) for m in _RE_STYLE_BLOCK.finditer(masked)]


def _find_matching_brace_close(text: str, start: int, end: int) -> int | None:
    """Scan from `start` (depth already 1, i.e. inside one open brace) for the
    matching `}`, honoring nested braces, comments and quoted strings. None
    if the region ends before depth returns to 0 (unterminated block)."""
    depth = 1
    pos = start
    while pos < end:
        ch = text[pos]
        if ch == "/" and text[pos:pos + 2] == "/*":
            pos = _skip_css_comment(text, pos, end)
            continue
        if ch in "'\"":
            pos = _skip_quoted_string(text, pos, end)
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return pos
        pos += 1
    return None


def _skip_insignificant(text: str, pos: int, end: int) -> int:
    """Advance past whitespace and comments (what sits between CSS items)."""
    while pos < end:
        if text[pos].isspace():
            pos += 1
            continue
        if text[pos] == "/" and text[pos:pos + 2] == "/*":
            pos = _skip_css_comment(text, pos, end)
            continue
        break
    return pos


def _find_block_open_or_statement_end(text: str, start: int, end: int) -> tuple[str, int] | None:
    """From `start`, find whichever comes first: an item's own "{" (it has a
    body) or a bare ";" (an at-rule statement with no body, e.g. @import).
    Skips comments, quoted strings, and the interior of any "(...)" (a
    selector/at-rule prelude can carry either without them ending the item).
    None if neither is found before `end` (malformed trailing text)."""
    pos = start
    while pos < end:
        ch = text[pos]
        if ch == "/" and text[pos:pos + 2] == "/*":
            pos = _skip_css_comment(text, pos, end)
            continue
        if ch in "'\"":
            pos = _skip_quoted_string(text, pos, end)
            continue
        if ch == "(":
            close = _find_matching_paren_close(text, pos + 1, end)
            pos = (close + 1) if close is not None else end
            continue
        if ch == "{":
            return ("brace", pos)
        if ch == ";":
            return ("semicolon", pos)
        pos += 1
    return None


def _normalize_prelude(text: str) -> str:
    """Comments stripped, whitespace collapsed — the form RuleBlock.prelude
    and selectors.parse_selector_list expect."""
    without_comments = _RE_CSS_COMMENT.sub(" ", text)
    return _RE_WHITESPACE.sub(" ", without_comments).strip()


def _record_nested_opaque_blocks(text: str, start: int, end: int, results: list) -> None:
    """Record every "{...}" found directly or nested within [start, end) as an
    opaque (prelude=None) RuleBlock: used both for an at-rule whose children
    aren't parsed as selectors (@keyframes, @font-face, ...) and for native
    CSS nesting inside a plain rule's own body (a "{" where only declarations
    are expected). Iterative (an explicit work list, not recursion): a var()
    inside a doubly-nested block still needs its own innermost RuleBlock.
    """
    work = [(start, end)]
    max_iterations = (end - start) * 2 + 10
    iterations = 0
    while work:
        span_start, span_end = work.pop()
        pos = span_start
        while pos < span_end:
            iterations += 1
            assert iterations <= max_iterations, "_record_nested_opaque_blocks exceeded bound"
            ch = text[pos]
            if ch == "/" and text[pos:pos + 2] == "/*":
                pos = _skip_css_comment(text, pos, span_end)
                continue
            if ch in "'\"":
                pos = _skip_quoted_string(text, pos, span_end)
                continue
            if ch == "(":
                close = _find_matching_paren_close(text, pos + 1, span_end)
                pos = (close + 1) if close is not None else span_end
                continue
            if ch == "{":
                close = _find_matching_brace_close(text, pos + 1, span_end)
                inner_end = close if close is not None else span_end
                results.append(RuleBlock(prelude=None, start=pos + 1, end=inner_end))
                work.append((pos + 1, inner_end))
                pos = (close + 1) if close is not None else span_end
                continue
            pos += 1


def css_rule_blocks(text: str) -> list[RuleBlock]:
    """Every CSS rule/at-rule block inside this document's <style> regions
    (not style="" attrs — those have no rule to speak of), as a flat list of
    (prelude, start, end) body spans.

    @media/@supports/@container/@layer are transparent: their children are
    parsed as further top-level blocks, not folded into one opaque span.
    Any other at-rule (@keyframes, @font-face, @page, @property, ...) becomes
    one RuleBlock(prelude=None) covering its whole body; its children are not
    parsed as selectors. A "{" nested inside a plain rule's own body (native
    CSS nesting) likewise becomes an inner RuleBlock(prelude=None) — a var()
    in that inner block resolves against no selector, i.e. "unsupported".
    """
    results: list[RuleBlock] = []
    pending_ranges = list(_style_block_spans(text))
    max_ranges = len(pending_ranges) + text.count("{") + 10
    processed = 0

    while pending_ranges:
        processed += 1
        assert processed <= max_ranges, "css_rule_blocks exceeded pending-range bound — malformed <style> content?"
        range_start, range_end = pending_ranges.pop()

        pos = range_start
        iterations = 0
        max_iterations = (range_end - range_start) + 10
        while pos < range_end:
            iterations += 1
            assert iterations <= max_iterations, "css_rule_blocks item loop exceeded bound"
            pos = _skip_insignificant(text, pos, range_end)
            if pos >= range_end:
                break

            item_start = pos
            found = _find_block_open_or_statement_end(text, pos, range_end)
            if found is None:
                break  # trailing text with no block/terminator — nothing more to record
            kind, marker_pos = found
            if kind == "semicolon":
                pos = marker_pos + 1
                continue

            prelude_text = text[item_start:marker_pos]
            close = _find_matching_brace_close(text, marker_pos + 1, range_end)
            body_end = close if close is not None else range_end

            at_match = _RE_AT_KEYWORD.match(prelude_text.strip())
            if at_match and at_match.group(1).lower() in _TRANSPARENT_AT_RULES:
                pending_ranges.append((marker_pos + 1, body_end))
            elif at_match:
                results.append(RuleBlock(prelude=None, start=marker_pos + 1, end=body_end))
            else:
                results.append(RuleBlock(prelude=_normalize_prelude(prelude_text), start=marker_pos + 1, end=body_end))
                _record_nested_opaque_blocks(text, marker_pos + 1, body_end, results)

            pos = (close + 1) if close is not None else range_end

    results.sort(key=lambda block: block.start)
    return results
