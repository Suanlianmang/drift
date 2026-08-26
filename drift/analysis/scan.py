"""
analysis/scan.py — extract element identities, includes, and overrides from
design HTML markup. Pure: scan_html(text) -> ScanResult. Callers own file I/O.
"""

from dataclasses import dataclass, field
from html.parser import HTMLParser

_RE_COMPONENT_REL = "drift-component"


@dataclass
class ElementOccurrence:
    role: str
    variant: str
    key: str
    has_inline_override: bool
    inline_style: str | None


@dataclass
class ScanResult:
    elements: list[ElementOccurrence] = field(default_factory=list)
    includes: list[str] = field(default_factory=list)
    tag_count: int = 0
    text_tokens: list[str] = field(default_factory=list)


class _DriftHTMLParser(HTMLParser):
    """Extracts data-drift identities, drift-component includes, tag structure,
    and normalized text tokens (for shingling) from one HTML document.
    """

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.elements: list[ElementOccurrence] = []
        self.includes: list[str] = []
        self.tag_count = 0
        self.text_tokens: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tag_count += 1
        attr_map = {name: (value or "") for name, value in attrs}

        drift_attr = attr_map.get("data-drift")
        if drift_attr and "/" in drift_attr:
            role, _, variant = drift_attr.partition("/")
            role = role.strip()
            variant = variant.strip()
            if role and variant:
                style = attr_map.get("style")
                self.elements.append(
                    ElementOccurrence(
                        role=role,
                        variant=variant,
                        key=f"{role}/{variant}",
                        has_inline_override=bool(style and style.strip()),
                        inline_style=style if (style and style.strip()) else None,
                    )
                )

        if tag == "link" and attr_map.get("rel", "").strip().lower() == _RE_COMPONENT_REL:
            href = attr_map.get("href")
            if href:
                self.includes.append(href)

    def handle_data(self, data: str) -> None:
        for token in data.split():
            cleaned = token.strip().lower()
            if cleaned:
                self.text_tokens.append(cleaned)


def scan_html(text: str) -> ScanResult:
    """Parse one HTML document's text and return its ScanResult.

    Pure function: no file access, no DB access. Never raises on malformed
    markup — html.parser degrades gracefully on bad input.
    """
    assert isinstance(text, str), f"text must be str: {type(text)!r}"

    parser = _DriftHTMLParser()
    parser.feed(text)
    parser.close()

    result = ScanResult(
        elements=parser.elements,
        includes=parser.includes,
        tag_count=parser.tag_count,
        text_tokens=parser.text_tokens,
    )
    assert isinstance(result.elements, list), "scan_html must return a list of elements"
    return result


_SHINGLE_SIZE = 5


def shingle(tokens: list[str], size: int = _SHINGLE_SIZE) -> set[str]:
    """Return the set of size-gram shingles (joined token windows) from a token list.

    Used for cross-file near-duplicate detection (P8). Pure, no I/O.
    """
    assert isinstance(tokens, list), f"tokens must be a list: {type(tokens)!r}"
    assert size > 0, f"size must be positive: {size}"

    if len(tokens) < size:
        return {" ".join(tokens)} if tokens else set()

    shingles: set[str] = set()
    last_start = len(tokens) - size
    for start in range(last_start + 1):
        shingles.add(" ".join(tokens[start:start + size]))
    return shingles


def structural_signature(result: ScanResult) -> str:
    """A cheap structural fingerprint: tag count + sorted element keys + include list.

    Two files with the same signature are very likely visually identical
    structure; used as a fast pre-filter before the full shingle Jaccard (P8).
    """
    parts = [
        str(result.tag_count),
        ",".join(sorted(e.key for e in result.elements)),
        ",".join(sorted(result.includes)),
    ]
    return "|".join(parts)
