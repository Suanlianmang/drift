"""server/static.py — static file + design file serving (JS/class injection, component inlining)."""

import json
import mimetypes
import re
from pathlib import Path
from urllib.parse import parse_qs

from drift.server.inline import inject_elements_css, resolve_components

Response = tuple[int, dict, bytes]

_RE_BODY_CLOSE = re.compile(r"</body>", re.IGNORECASE)


def read_static_file(path: Path) -> Response:
    """Read a static file off disk and return it with a guessed MIME type."""
    if not path.exists() or not path.is_file():
        return 404, {"Content-Type": "application/json"}, json.dumps({"error": "not found"}).encode("utf-8")
    mime, _ = mimetypes.guess_type(str(path))
    if mime is None:
        mime = "application/octet-stream"
    return 200, {"Content-Type": mime}, path.read_bytes()


def _build_injection_script(query: str) -> str | None:
    """Build the <script> block for ?class=selector:cls and ?js=... query params."""
    if not query:
        return None
    qs = parse_qs(query)
    parts: list[str] = []
    for cls_spec in qs.get("class", []):
        if ":" not in cls_spec:
            continue
        selector, cls = cls_spec.split(":", 1)
        parts.append(
            f"(function(){{var el=document.querySelector({json.dumps(selector)});"
            f"if(el)el.classList.add({json.dumps(cls)});}})();"
        )
    for raw_js in qs.get("js", []):
        parts.append(raw_js)
    if not parts:
        return None
    inner = "\n".join(parts)
    return (
        "<script>(function(){function _fi(){" + inner + "}"
        "if(document.readyState==='loading'){document.addEventListener('DOMContentLoaded',_fi);}"
        "else{_fi();}})();</script>"
    )


def read_design_file(path: Path, design_dir: Path, query: str = "") -> Response:
    """Read a design HTML file, resolving includes and injecting elements.css + query JS."""
    if not path.exists() or not path.is_file():
        return 404, {"Content-Type": "application/json"}, json.dumps({"error": "not found"}).encode("utf-8")

    if path.suffix.lower() != ".html":
        return read_static_file(path)

    html = path.read_text(encoding="utf-8")
    html = resolve_components(html, design_dir)
    html = inject_elements_css(html)

    injection = _build_injection_script(query)
    if injection:
        if _RE_BODY_CLOSE.search(html):
            html = _RE_BODY_CLOSE.sub(injection + "</body>", html, count=1)
        else:
            html += injection

    return 200, {"Content-Type": "text/html; charset=utf-8"}, html.encode("utf-8")


_RE_TRAVERSAL_SAFE = re.compile(r"^[\w./\-]+$")


def is_safe_subpath(raw: str) -> bool:
    """Guard against path traversal for /ui/<subpath> and /design/<subpath> routes."""
    if not raw or not _RE_TRAVERSAL_SAFE.match(raw):
        return False
    return ".." not in Path(raw).parts
