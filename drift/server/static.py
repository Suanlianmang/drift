"""server/static.py — static file + design file serving (JS/class injection, component inlining)."""

import json
import mimetypes
import re
from pathlib import Path
from urllib.parse import parse_qs

from drift.server.inline import inject_elements_css, resolve_components

Response = tuple[int, dict, bytes]

_RE_BODY_CLOSE = re.compile(r"</body>", re.IGNORECASE)


_RE_TRAVERSAL_SAFE = re.compile(r"^[\w./\-]+$")


def is_safe_subpath(raw: str) -> bool:
    """Guard against path traversal for /ui/<subpath> and /design/<subpath> routes.

    Rejects absolute paths outright (an absolute second operand overrides a
    Path join instead of being contained by it — `Path("/a") / "/etc/passwd"`
    resolves to `/etc/passwd`) and rejects any `..` segment.
    """
    if not raw or not _RE_TRAVERSAL_SAFE.match(raw):
        return False
    path = Path(raw)
    if path.is_absolute():
        return False
    return ".." not in path.parts


def resolve_within(base_dir: Path, raw: str) -> Path | None:
    """Join raw onto base_dir and return the resolved path, or None if it escapes base_dir.

    Defense in depth on top of is_safe_subpath: catches symlink escapes and
    any traversal the regex/segment check above didn't anticipate. The
    containment check (resolved.relative_to(base)) is the actual guarantee —
    is_safe_subpath alone is a fast-path pre-filter, not the guarantee itself.
    """
    if not is_safe_subpath(raw):
        return None
    candidate = base_dir / raw
    try:
        resolved = candidate.resolve()
        resolved.relative_to(base_dir.resolve())
    except ValueError:
        return None
    return resolved


def read_static_file(base_dir: Path, raw: str) -> Response:
    """Read base_dir/raw off disk and return it with a guessed MIME type.

    raw is untrusted (from the URL path) — always resolved and containment
    checked against base_dir before any filesystem access.
    """
    path = resolve_within(base_dir, raw)
    if path is None or not path.exists() or not path.is_file():
        return 404, {"Content-Type": "application/json"}, json.dumps({"error": "not found"}).encode("utf-8")
    mime, _ = mimetypes.guess_type(str(path))
    if mime is None:
        mime = "application/octet-stream"
    return 200, {"Content-Type": mime}, path.read_bytes()


def _build_injection_script(query: str, js_nonce: str | None) -> str | None:
    """Build the <script> block for ?class=selector:cls and ?js=... query params.

    ?class= is harmless (adds a class name) and always allowed. ?js= executes
    arbitrary same-origin script, so it only fires when the request carries
    ?token=<js_nonce> matching this server's per-process nonce — a bare ?js=
    from an arbitrary referrer (e.g. an iframe/redirect from another site)
    is silently dropped rather than executed.
    """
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
    token = qs.get("token", [None])[0]
    js_allowed = js_nonce is not None and token == js_nonce
    if js_allowed:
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


def read_design_file(design_dir: Path, raw: str, query: str = "", js_nonce: str | None = None) -> Response:
    """Read a design HTML file, resolving includes and injecting elements.css + query JS.

    raw is untrusted (from the URL path) — always resolved and containment
    checked against design_dir before any filesystem access.
    """
    path = resolve_within(design_dir, raw)
    if path is None or not path.exists() or not path.is_file():
        return 404, {"Content-Type": "application/json"}, json.dumps({"error": "not found"}).encode("utf-8")

    if path.suffix.lower() != ".html":
        return read_static_file(design_dir, raw)

    html = path.read_text(encoding="utf-8")
    html = resolve_components(html, design_dir)
    html = inject_elements_css(html)

    injection = _build_injection_script(query, js_nonce)
    if injection:
        if _RE_BODY_CLOSE.search(html):
            html = _RE_BODY_CLOSE.sub(injection + "</body>", html, count=1)
        else:
            html += injection

    return 200, {"Content-Type": "text/html; charset=utf-8"}, html.encode("utf-8")
