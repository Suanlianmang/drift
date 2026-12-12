"""server/static.py — design file serving: component inlining, elements.css and ?class= / ?js= injection."""

import json
import re
from pathlib import Path
from urllib.parse import parse_qs

from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, HTMLResponse, Response

from drift.server.inline import inject_elements_css, resolve_components

_RE_BODY_CLOSE = re.compile(r"</body>", re.IGNORECASE)


def resolve_within(base_dir: Path, raw: str) -> Path | None:
    """base_dir/raw resolved, or None if it escapes base_dir (raw is untrusted, from the URL)."""
    base = base_dir.resolve()
    candidate = (base / raw).resolve()
    return candidate if candidate.is_relative_to(base) else None


def _build_injection_script(query: str, js_nonce: str | None) -> str | None:
    """Build the <script> block for ?class=selector:cls and ?js=... query params.

    ?class= is harmless (adds a class name) and always allowed. ?js= executes
    arbitrary same-origin script, so it only fires when the request carries
    ?token=<js_nonce> matching this server's per-process nonce — a bare ?js=
    from an arbitrary referrer is silently dropped rather than executed.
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
    if js_nonce is not None and token == js_nonce:
        parts.extend(qs.get("js", []))
    if not parts:
        return None
    inner = "\n".join(parts)
    return (
        "<script>(function(){function _fi(){" + inner + "}"
        "if(document.readyState==='loading'){document.addEventListener('DOMContentLoaded',_fi);}"
        "else{_fi();}})();</script>"
    )


def design_response(design_dir: Path, raw: str, query: str = "", js_nonce: str | None = None) -> Response:
    """Serve a design file; HTML gets includes resolved, elements.css and query JS injected."""
    path = resolve_within(design_dir, raw)
    if path is None or not path.is_file():
        raise HTTPException(404, "not found")
    if path.suffix.lower() != ".html":
        return FileResponse(path)

    html = path.read_text(encoding="utf-8")
    html = resolve_components(html, design_dir)
    html = inject_elements_css(html)

    injection = _build_injection_script(query, js_nonce)
    if injection:
        if _RE_BODY_CLOSE.search(html):
            html = _RE_BODY_CLOSE.sub(injection + "</body>", html, count=1)
        else:
            html += injection
    return HTMLResponse(html)
