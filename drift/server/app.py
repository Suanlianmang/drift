"""
server/app.py — the Starlette app (routes, middleware, live reload) and
serve(), which runs it under uvicorn for one project.
"""

import asyncio
import contextlib
import errno
import json
import os
import socket
import sys
from pathlib import Path
from urllib.parse import urlparse

import uvicorn
from starlette.applications import Starlette
from starlette.datastructures import MutableHeaders
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, PlainTextResponse, Response
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from drift import paths
from drift.db import entities as entities_db
from drift.db import screen_types as screen_types_db
from drift.db import variants as variants_db
from drift.server import api, liveness, sse, static

_UI_DIR = Path(__file__).resolve().parent.parent / "ui"

def _origin_allowed(request: Request) -> bool:
    """Reject cross-origin mutations: a present Origin must match Host. No Origin (curl) is allowed."""
    origin = request.headers.get("origin")
    if not origin:
        return True
    host = request.headers.get("host", "")
    return bool(host) and urlparse(origin).netloc == host


def _api(endpoint):
    """Wrap an API endpoint: origin check on mutations, then a live-reload event when one succeeds."""
    async def wrapped(request: Request) -> Response:
        if request.method == "GET":
            return await endpoint(request)
        if not _origin_allowed(request):
            return JSONResponse({"error": "cross-origin request rejected"}, 403)
        response = await endpoint(request)
        if response.status_code < 400:
            sse.broadcast("elements" if request.url.path.startswith("/api/elements") else "reload")
        return response
    return wrapped


class RevalidatingStaticFiles(StaticFiles):
    """StaticFiles that forces revalidation, so browsers never serve a stale UI after an update.

    ETag/Last-Modified stay in place, so an unchanged file still answers 304.
    """

    def file_response(self, *args, **kwargs) -> Response:
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


async def index(_request: Request) -> Response:
    html = (_UI_DIR / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(
        html.replace("{{PROJECT_NAME}}", Path.cwd().name),
        headers={"Cache-Control": "no-cache"},
    )


async def design_file(request: Request) -> Response:
    return static.design_response(paths.DESIGN_DIR, request.path_params["path"])


async def screen_page(request: Request) -> Response:
    """The screen's chosen variant. ?type=<screen type name>: that type's variant instead (the chosen
    one when it is of that type, else the type's first); 404 when the screen has none of the type."""
    screen_id = request.path_params["id"]
    screen = entities_db.get_entity("screen", screen_id, None)
    if screen is None:
        raise HTTPException(404, f"No screen with id {screen_id}")
    variants = screen.get("variants", [])
    type_name = request.query_params.get("type")
    if type_name:
        screen_type = screen_types_db.get_by_name(type_name)
        if screen_type is None:
            raise HTTPException(404, f"No screen type {type_name!r}")
        files = [v["file"] for v in variants if v["screen_type_id"] == screen_type["id"]]
        if not files:
            raise HTTPException(404, f"Screen has no {type_name} variant")
        selected = screen.get("selected_file") if screen.get("selected_file") in files else files[0]
        return static.design_response(paths.DESIGN_DIR, selected)
    selected = screen.get("selected_file")
    if not selected:
        if not variants:
            raise HTTPException(404, "Screen has no variants")
        selected = variants[0]["file"]
    return static.design_response(paths.DESIGN_DIR, selected)


async def system_md(_request: Request) -> Response:
    if not paths.SYSTEM_MD_PATH.exists():
        raise HTTPException(404, "system.md not found")
    return PlainTextResponse(paths.SYSTEM_MD_PATH.read_text(encoding="utf-8"))


async def elements_css(_request: Request) -> Response:
    return Response(api.generate_elements_css(), media_type="text/css; charset=utf-8")


async def upload_screenshot(request: Request) -> Response:
    if not _origin_allowed(request):
        return JSONResponse({"error": "cross-origin request rejected"}, 403)
    variant_id = request.path_params["id"]
    async with request.form() as form:
        upload = next((v for v in form.values() if hasattr(v, "read")), None)
        if upload is None:
            return JSONResponse({"error": "No file in request"}, 400)
        data = await upload.read()
    paths.SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    # Bare filename: /screenshots/<name> resolves names relative to SCREENSHOTS_DIR.
    name = f"variant_{variant_id}.png"
    (paths.SCREENSHOTS_DIR / name).write_bytes(data)
    if not variants_db.update_variant_screenshot(variant_id, name):
        return JSONResponse({"error": f"variant {variant_id} not found"}, 404)
    return JSONResponse({"screenshot": name})


async def _http_error(_request: Request, exc: HTTPException) -> Response:
    return JSONResponse({"error": exc.detail}, exc.status_code, headers=exc.headers)


class _FrameOptions:
    """Add X-Frame-Options: SAMEORIGIN to every HTTP response."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)

        async def send_with_header(message):
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).append("X-Frame-Options", "SAMEORIGIN")
            await send(message)

        await self.app(scope, receive, send_with_header)


@contextlib.asynccontextmanager
async def _lifespan(_app):
    watcher = asyncio.create_task(sse.watch_design_dir())
    try:
        yield
    finally:
        watcher.cancel()


def create_app() -> Starlette:
    """The app for the project paths.configure() last pointed at."""
    routes = [
        Route("/", index),
        Mount("/ui", RevalidatingStaticFiles(directory=_UI_DIR)),
        Route("/design/{path:path}", design_file),
        Mount("/screenshots", RevalidatingStaticFiles(directory=paths.SCREENSHOTS_DIR, check_dir=False)),
        Route("/screen/{id:int}", screen_page),
        Route("/system.md", system_md),
        Route("/drift/elements.css", elements_css),
        Route("/sse/reload", sse.stream),
        Route("/variants/{id:int}/screenshot", upload_screenshot, methods=["POST"]),
        *[Route(r.path, _api(r.endpoint), methods=r.methods) for r in api.ROUTES],
    ]
    middleware = [
        # DNS-rebinding defence: only loopback Host headers.
        Middleware(TrustedHostMiddleware, allowed_hosts=["localhost", "127.0.0.1"]),
        Middleware(_FrameOptions),
    ]
    return Starlette(routes=routes, middleware=middleware,
                     exception_handlers={HTTPException: _http_error}, lifespan=_lifespan)


PORT_TRIES = 20


def _bind_first_free(host: str, start: int, tries: int = PORT_TRIES) -> socket.socket:
    """A socket bound to the first free port in start..start+tries-1; other OSErrors propagate."""
    assert 0 < start and start + tries - 1 < 65536, "port range out of bounds"
    for port in range(start, start + tries):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((host, port))
            return sock
        except OSError as exc:
            sock.close()
            if exc.errno != errno.EADDRINUSE:
                raise
    raise OSError(errno.EADDRINUSE, f"ports {start}-{start + tries - 1} all in use")


def _write_server_info(port: int) -> None:
    """Write .drift/server.json (pid, bound port); the CLI reads it to find the live server."""
    paths.SERVER_INFO_FILE.parent.mkdir(parents=True, exist_ok=True)
    paths.SERVER_INFO_FILE.write_text(json.dumps({"pid": os.getpid(), "port": port}))


def _remove_server_info(lock_fd: int) -> None:
    """Remove this server's files, only while server.pid is still the inode we hold the lock on.

    Once our server.pid is unlinked the path may name a newer server's file,
    so a repeat call must do nothing. server.pid goes last: it is the guard.
    """
    try:
        if os.stat(paths.PID_FILE).st_ino != os.fstat(lock_fd).st_ino:
            return
    except FileNotFoundError:
        return
    paths.SERVER_INFO_FILE.unlink(missing_ok=True)
    paths.PID_FILE.unlink(missing_ok=True)


def serve(host: str, port: int) -> None:
    """Run the drift server until SIGINT/SIGTERM.

    Takes the lock on .drift/server.pid, binds the first free port from
    `port` upward, then writes .drift/server.json. Both files are removed on
    exit or bind failure.
    """
    lock_fd = liveness.acquire_server_lock()
    if lock_fd is None:
        sys.exit("drift server already running for this project (.drift/server.pid is locked).")

    if paths.DB_PATH.exists():
        from drift.cli import upgrade_line
        from drift.db import migrate
        try:
            upgraded = migrate.upgrade(paths.DB_PATH)
        except migrate.SchemaError as exc:
            os.close(lock_fd)
            sys.exit(str(exc))
        if upgraded is not None:
            print(upgrade_line(upgraded))

    try:
        from drift.cli.cmd_quality import run_scan
        run_scan()
    except Exception as exc:  # scan must never block server startup
        print(f"Warning: initial scan failed: {exc}")

    try:
        sock = _bind_first_free(host, port)
    except OSError as exc:
        _remove_server_info(lock_fd)
        os.close(lock_fd)
        sys.exit(f"drift server could not bind: {exc}")
    bound = sock.getsockname()[1]
    _write_server_info(bound)

    print(f"drift → http://{host}:{bound}", flush=True)
    print(f"  DB:     {paths.DB_PATH}")
    print(f"  Design: {paths.DESIGN_DIR}")
    print(f"  System: {paths.SYSTEM_MD_PATH}", flush=True)

    config = uvicorn.Config(create_app(), log_level="warning", timeout_graceful_shutdown=1)
    try:
        uvicorn.Server(config).run(sockets=[sock])
    finally:
        sock.close()
        _remove_server_info(lock_fd)
        os.close(lock_fd)
