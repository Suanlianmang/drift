"""
analysis/css.py — the CSS in a design file, parsed with tinycss2.

Regions (each <style> body and each style="" attribute) are located in the
raw text so every var() use keeps its source line; inside a region tinycss2
does the parsing.
"""

import html
import re
from typing import Iterable, NamedTuple

import tinycss2
from tinycss2 import ast

_RE_SCRIPT_TAG = re.compile(r"<script\b[^>]*>.*?(?:</script>|\Z)", re.IGNORECASE | re.DOTALL)
_RE_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_RE_STYLE_BLOCK = re.compile(r"<style\b[^>]*>(.*?)</style>", re.IGNORECASE | re.DOTALL)
_RE_STYLE_ATTR = re.compile(r"""(?<![\w-])style\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.IGNORECASE)
_RE_HEX = re.compile(r"[0-9a-fA-F]{3,8}")
_RE_ATTR_HEX = re.compile(r"\s*#[0-9a-fA-F]{3,8}\s*")
_RE_WHITESPACE = re.compile(r"\s+")

# At-rules whose children are ordinary rules with selectors of their own.
_TRANSPARENT_AT_RULES = frozenset({"media", "supports", "container", "layer"})


class Region(NamedTuple):
    css: str                # unescaped CSS text
    line: int               # 1-based line in the file where `css` starts
    inline: bool            # True = style="" attribute, False = <style> body


class VarCall(NamedTuple):
    name: str               # "--radius"
    fallback: str | None    # None = no comma; "" = var(--x,)
    line: int               # 1-based line in the file
    selector: str | None    # rule selector; None = inline style, or a block with no selector of its own
    context: str            # "rule" | "inline"
    style: str | None       # the style="" value an inline use sits in


def regions(text: str) -> list[Region]:
    """Every <style> body and style="" attribute value, in source order.
    Scripts and HTML comments are masked first so text inside them is not CSS."""
    masked = _RE_SCRIPT_TAG.sub(lambda m: " " * len(m.group(0)), text)
    masked = _RE_HTML_COMMENT.sub(lambda m: " " * len(m.group(0)), masked)

    found = [(m.start(1), m.group(1), False) for m in _RE_STYLE_BLOCK.finditer(masked)]
    for m in _RE_STYLE_ATTR.finditer(masked):
        group = 1 if m.group(1) is not None else 2
        found.append((m.start(group), html.unescape(m.group(group)), True))
    found.sort()
    return [Region(css, text.count("\n", 0, start) + 1, inline) for start, css, inline in found]


def _selector(prelude: list) -> str:
    return _RE_WHITESPACE.sub(" ", tinycss2.serialize(prelude)).strip()


def _var_calls(tokens: Iterable, line0: int, selector: str | None, context: str, style: str | None) -> list[VarCall]:
    """Every var() in `tokens`, nested ones (inside a fallback or another function) included."""
    calls = []
    for token in tokens:
        if token.type not in ("function", "() block", "[] block", "{} block"):
            continue
        inner = token.arguments if token.type == "function" else token.content
        if token.type == "function" and token.lower_name == "var":
            args = [t for t in inner if t.type not in ("whitespace", "comment")]
            if args and args[0].type == "ident" and args[0].value.startswith("--"):
                comma = next((i for i, t in enumerate(inner) if t == ","), None)
                fallback = None if comma is None else tinycss2.serialize(inner[comma + 1:]).strip()
                calls.append(VarCall(args[0].value, fallback, line0 + token.source_line - 1, selector, context, style))
        calls.extend(_var_calls(inner, line0, selector, context, style))
    return calls


def _rules(nodes: list, line0: int, calls: list[VarCall], root_props: list[str], selector_ok: bool) -> None:
    """Walk a rule list. selector_ok=False inside a block whose children have no
    selector of their own (@keyframes, @font-face, ...)."""
    for node in nodes:
        if node.type == "qualified-rule":
            selector = _selector(node.prelude) if selector_ok else None
            _rule_body(node.content, line0, selector, calls, root_props)
        elif node.type == "at-rule" and node.content is not None:
            if node.lower_at_keyword in _TRANSPARENT_AT_RULES:
                _rules(tinycss2.parse_rule_list(node.content, skip_comments=True, skip_whitespace=True),
                       line0, calls, root_props, selector_ok)
            else:
                _rules(tinycss2.parse_blocks_contents(node.content, skip_comments=True, skip_whitespace=True),
                       line0, calls, root_props, False)


def _rule_body(content: list, line0: int, selector: str | None, calls: list[VarCall], root_props: list[str]) -> None:
    """A style rule's declarations; a nested rule inside it (native CSS nesting)
    has no selector that can be asked on its own, so its uses get None."""
    for item in tinycss2.parse_blocks_contents(content, skip_comments=True, skip_whitespace=True):
        if item.type == "declaration":
            calls.extend(_var_calls(item.value, line0, selector, "rule", None))
            if selector == ":root" and item.name.startswith("--"):
                root_props.append(item.name)
        elif item.type in ("qualified-rule", "at-rule") and item.content is not None:
            _rule_body(item.content, line0, None, calls, root_props)


def analyze(text: str) -> tuple[list[VarCall], list[str]]:
    """(every var() use in the file's CSS in source order, custom properties declared in :root)."""
    assert isinstance(text, str), f"text must be str: {type(text)!r}"
    calls: list[VarCall] = []
    root_props: list[str] = []
    for region in regions(text):
        if region.inline:
            for decl in _declarations(region.css):
                calls.extend(_var_calls(decl.value, region.line, None, "inline", region.css))
        else:
            rules = tinycss2.parse_stylesheet(region.css, skip_comments=True, skip_whitespace=True)
            _rules(rules, region.line, calls, root_props, True)
    calls.sort(key=lambda call: call.line)
    return calls, root_props


def find_var_calls(text: str) -> list[VarCall]:
    return analyze(text)[0]


def find_root_custom_properties(text: str) -> list[str]:
    """Custom properties declared in a `:root { ... }` rule of the file's own <style>."""
    return analyze(text)[1]


def _declarations(css: str) -> list[ast.Declaration]:
    return [d for d in tinycss2.parse_blocks_contents(css, skip_comments=True, skip_whitespace=True)
            if d.type == "declaration"]


def _hex_tokens(tokens: Iterable) -> list[str]:
    """Hex colors in `tokens`, skipping var() calls entirely (a fallback is var-fallback's to report)."""
    found = []
    for token in tokens:
        if token.type == "hash" and _RE_HEX.fullmatch(token.value):
            found.append("#" + token.value)
        elif token.type == "function" and token.lower_name != "var":
            found.extend(_hex_tokens(token.arguments))
        elif token.type in ("() block", "[] block"):
            found.extend(_hex_tokens(token.content))
    return found


def _rule_hex(nodes: list) -> list[str]:
    found = []
    for node in nodes:
        if node.type == "declaration":
            if not node.name.startswith("--"):
                found.extend(_hex_tokens(node.value))
        elif node.type in ("qualified-rule", "at-rule") and node.content is not None:
            found.extend(_rule_hex(tinycss2.parse_blocks_contents(node.content, skip_comments=True, skip_whitespace=True)))
    return found


def find_raw_hex(text: str, attribute_values: Iterable[str] = ()) -> list[str]:
    """Raw hex color literals in the file's CSS, plus any attribute value that
    is just a hex color (an SVG fill="#abc"). Custom-property declarations
    (the token definition itself) and var() fallbacks are not raw uses."""
    found = []
    for region in regions(text):
        if region.inline:
            found.extend(_rule_hex(_declarations(region.css)))
        else:
            found.extend(_rule_hex(tinycss2.parse_stylesheet(region.css, skip_comments=True, skip_whitespace=True)))
    found.extend(value.strip() for value in attribute_values if _RE_ATTR_HEX.fullmatch(value))
    return found


def parse_custom_properties(style: str) -> dict[str, str]:
    """`--name: value` declarations of a style="" value, as {"name": "value"}."""
    return {
        decl.name[2:]: tinycss2.serialize(decl.value).strip()
        for decl in _declarations(style) if decl.name.startswith("--")
    }
