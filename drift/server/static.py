"""server/static.py — design file serving: component inlining and elements.css injection."""

from pathlib import Path

from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, HTMLResponse, Response

from drift.server.inline import inject_elements_css, resolve_components

# Design files are edited in place, so the browser must revalidate on every load.
_NO_CACHE = {"Cache-Control": "no-cache"}


def resolve_within(base_dir: Path, raw: str) -> Path | None:
    """base_dir/raw resolved, or None if it escapes base_dir (raw is untrusted, from the URL)."""
    base = base_dir.resolve()
    candidate = (base / raw).resolve()
    return candidate if candidate.is_relative_to(base) else None


def design_response(design_dir: Path, raw: str) -> Response:
    """Serve a design file; HTML gets includes resolved and elements.css injected."""
    path = resolve_within(design_dir, raw)
    if path is None or not path.is_file():
        raise HTTPException(404, "not found")
    if path.suffix.lower() != ".html":
        return FileResponse(path, headers=_NO_CACHE)

    html = path.read_text(encoding="utf-8")
    html = resolve_components(html, design_dir)
    html = inject_elements_css(html)

    return HTMLResponse(html, headers=_NO_CACHE)
