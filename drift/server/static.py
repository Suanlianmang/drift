"""server/static.py — design file serving: component inlining and elements.css injection."""

from pathlib import Path

from starlette.exceptions import HTTPException
from starlette.responses import FileResponse, HTMLResponse, Response

from drift.swap import expand_uses
from drift.server.inline import inject_elements_css, resolve_components, resolve_within

# Design files are edited in place, so the browser must revalidate on every load.
_NO_CACHE = {"Cache-Control": "no-cache"}


def design_response(design_dir: Path, raw: str, use_files: list[str]) -> Response:
    """Serve a design file; HTML gets includes resolved and elements.css injected."""
    path = resolve_within(design_dir, raw)
    if path is None or not path.is_file():
        raise HTTPException(404, "not found")
    if path.suffix.lower() != ".html":
        if use_files:
            raise HTTPException(400, "?use applies to HTML design files only")
        return FileResponse(path, headers=_NO_CACHE)

    html = path.read_text(encoding="utf-8")
    try:
        swaps = expand_uses(use_files, raw, design_dir)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    html = resolve_components(html, design_dir, swaps)
    html = inject_elements_css(html)

    return HTMLResponse(html, headers=_NO_CACHE)
