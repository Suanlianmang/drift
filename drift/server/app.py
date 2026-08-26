"""
server/app.py — router: wires server/api.py (pure) + static.py + inline.py +
sse.py to an actual http.server socket. This is the only module that talks
to a socket.
"""

import atexit
import json
import os
import re
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from drift import paths
from drift.db import entities as entities_db
from drift.db import variants as variants_db
from drift.capture.sheet import render_compare_sheet
from drift.server import api, sse, static

_UI_DIR = Path(__file__).resolve().parent.parent / "ui"

_RE_UI = re.compile(r"^/ui/([\w./\-]+)$")
_RE_DESIGN = re.compile(r"^/design/(.+)$")
_RE_SCREENSHOTS = re.compile(r"^/screenshots/(.+)$")
_RE_SCREEN_BY_ID = re.compile(r"^/screen/(\d+)$")
_RE_VARIANT_SCREENSHOT_UPLOAD = re.compile(r"^/variants/(\d+)/screenshot$")


def _send(handler: BaseHTTPRequestHandler, status: int, headers: dict, body: bytes) -> None:
    assert isinstance(body, bytes), "body must be bytes"
    handler.send_response(status)
    for key, value in headers.items():
        handler.send_header(key, value)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _json_error(handler: BaseHTTPRequestHandler, message: str, status: int) -> None:
    _send(handler, status, {"Content-Type": "application/json"}, json.dumps({"error": message}).encode("utf-8"))


class DriftHandler(BaseHTTPRequestHandler):

    def log_message(self, *_args) -> None:
        pass  # suppress default per-request logging

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", 0))
        return self.rfile.read(length) if length > 0 else b""

    def _query_dict(self, query_string: str) -> dict:
        return parse_qs(query_string)

    def _parse_multipart_file(self) -> bytes | None:
        from email.parser import BytesParser
        content_type = self.headers.get("Content-Type", "")
        body = self._read_body()
        raw = f"Content-Type: {content_type}\r\n\r\n".encode() + body
        msg = BytesParser().parsebytes(raw)
        for part in msg.walk():
            if "filename" in part.get("Content-Disposition", ""):
                return part.get_payload(decode=True)
        return None

    # ------------------------------------------------------------------
    # GET
    # ------------------------------------------------------------------

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        path, query = parsed.path, parsed.query

        if path == "/":
            self._serve_index()
            return

        match = _RE_UI.match(path)
        if match:
            if not static.is_safe_subpath(match.group(1)):
                _json_error(self, "invalid path", 400)
                return
            status, headers, body = static.read_static_file(_UI_DIR / match.group(1))
            _send(self, status, headers, body)
            return

        match = _RE_DESIGN.match(path)
        if match:
            raw = unquote(match.group(1))
            if not static.is_safe_subpath(raw):
                _json_error(self, "invalid path", 400)
                return
            status, headers, body = static.read_design_file(paths.DESIGN_DIR / raw, paths.DESIGN_DIR, query)
            _send(self, status, headers, body)
            return

        match = _RE_SCREENSHOTS.match(path)
        if match:
            raw = unquote(match.group(1))
            if not static.is_safe_subpath(raw):
                _json_error(self, "invalid path", 400)
                return
            status, headers, body = static.read_static_file(paths.SCREENSHOTS_DIR / raw)
            _send(self, status, headers, body)
            return

        match = _RE_SCREEN_BY_ID.match(path)
        if match:
            self._serve_screen(int(match.group(1)), query)
            return

        if path == "/system.md":
            self._serve_system_md()
            return

        if path == "/drift/elements.css":
            css = api.generate_elements_css()
            _send(self, 200, {"Content-Type": "text/css; charset=utf-8"}, css.encode("utf-8"))
            return

        if path == "/compare":
            self._serve_compare(query)
            return

        if path == "/sse/reload":
            self._serve_sse()
            return

        if path.startswith("/api/"):
            status, headers, body = api.handle("GET", path, self._query_dict(query), b"")
            _send(self, status, headers, body)
            return

        _json_error(self, "not found", 404)

    # ------------------------------------------------------------------
    # POST / PUT / PATCH / DELETE — all API routes delegate to api.handle,
    # except multipart screenshot upload which needs the raw socket.
    # ------------------------------------------------------------------

    def do_POST(self) -> None:
        match = _RE_VARIANT_SCREENSHOT_UPLOAD.match(urlparse(self.path).path)
        if match:
            self._upload_screenshot(int(match.group(1)))
            return
        self._delegate("POST")

    def do_PUT(self) -> None:
        self._delegate("PUT")

    def do_PATCH(self) -> None:
        self._delegate("PATCH")

    def do_DELETE(self) -> None:
        self._delegate("DELETE")

    def _delegate(self, method: str) -> None:
        parsed = urlparse(self.path)
        body = self._read_body()
        status, headers, response_body = api.handle(method, parsed.path, self._query_dict(parsed.query), body)
        _send(self, status, headers, response_body)
        if status < 400 and parsed.path.startswith("/api/elements"):
            sse.broadcast("elements")
        elif status < 400 and parsed.path.startswith("/api/"):
            sse.broadcast("reload")

    # ------------------------------------------------------------------
    # Handlers needing socket access directly
    # ------------------------------------------------------------------

    def _serve_index(self) -> None:
        index_path = _UI_DIR / "index.html"
        if not index_path.exists():
            _json_error(self, "ui/index.html not found — run the P7 UI build", 404)
            return
        html = index_path.read_text(encoding="utf-8")
        html = html.replace("{{PROJECT_NAME}}", Path.cwd().name)
        _send(self, 200, {"Content-Type": "text/html; charset=utf-8"}, html.encode("utf-8"))

    def _serve_system_md(self) -> None:
        if not paths.SYSTEM_MD_PATH.exists():
            _json_error(self, "system.md not found", 404)
            return
        body = paths.SYSTEM_MD_PATH.read_text(encoding="utf-8").encode("utf-8")
        _send(self, 200, {"Content-Type": "text/plain; charset=utf-8"}, body)

    def _serve_screen(self, screen_id: int, query: str) -> None:
        screen = entities_db.get_entity("screen", screen_id, None)
        if screen is None:
            _json_error(self, f"No screen with id {screen_id}", 404)
            return
        selected = screen.get("selected_file")
        if not selected:
            variants = screen.get("variants", [])
            if not variants:
                _json_error(self, "Screen has no variants", 404)
                return
            selected = variants[0]["file"]
        status, headers, body = static.read_design_file(paths.DESIGN_DIR / selected, paths.DESIGN_DIR, query)
        _send(self, status, headers, body)

    def _serve_compare(self, query: str) -> None:
        qs = parse_qs(query)
        raw_ids = qs.get("ids", [""])[0]
        try:
            variant_ids = [int(v) for v in raw_ids.split(",") if v.strip()]
        except ValueError:
            _json_error(self, "ids must be a comma-separated list of integers", 400)
            return
        if not (1 <= len(variant_ids) <= 4):
            _json_error(self, "compare supports 1-4 ids", 400)
            return

        entries = []
        for variant_id in variant_ids:
            entry = self._find_variant_entry(variant_id)
            if entry is None:
                _json_error(self, f"variant {variant_id} not found", 404)
                return
            entries.append(entry)

        html = render_compare_sheet(entries)
        _send(self, 200, {"Content-Type": "text/html; charset=utf-8"}, html.encode("utf-8"))

    @staticmethod
    def _find_variant_entry(variant_id: int) -> dict | None:
        for entity_type in ("screen", "component", "flow"):
            for entity in entities_db.list_entities(entity_type, None):
                for variant in entity.get("variants", []):
                    if variant["id"] == variant_id:
                        label = variant.get("label") or variant["file"]
                        return {"src": f"/design/{variant['file']}", "label": f"{entity['name']} — {label}"}
        return None

    def _serve_sse(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        sse.register(self.wfile)
        try:
            while True:
                import time
                time.sleep(sse._PING_INTERVAL_SECONDS)
                try:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                except OSError:
                    break
        finally:
            sse.unregister(self.wfile)

    def _upload_screenshot(self, variant_id: int) -> None:
        file_bytes = self._parse_multipart_file()
        if file_bytes is None:
            _json_error(self, "No file in request", 400)
            return
        paths.SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        safe_name = f"variant_{variant_id}.png"
        (paths.SCREENSHOTS_DIR / safe_name).write_bytes(file_bytes)
        updated = variants_db.update_any_variant_screenshot(variant_id, safe_name)
        if not updated:
            _json_error(self, f"Variant {variant_id} not found", 404)
            return
        _send(self, 200, {"Content-Type": "application/json"}, json.dumps({"screenshot": safe_name}).encode("utf-8"))


def _write_pid() -> None:
    paths.PID_FILE.parent.mkdir(parents=True, exist_ok=True)
    paths.PID_FILE.write_text(str(os.getpid()))


def _remove_pid() -> None:
    paths.PID_FILE.unlink(missing_ok=True)


def serve(host: str, port: int) -> None:
    """Start the drift server. Blocks forever (or until interrupted).

    Writes ~/.drift/server.pid on start and removes it on exit (normal or
    signaled) — `drift serve --stop` / `--restart` and the CLI's
    _running_server_port() both depend on this file existing while the
    server is alive.
    """
    try:
        from drift.cli.cmd_quality import run_scan
        run_scan()
    except Exception as exc:  # scan must never block server startup
        print(f"Warning: initial scan failed: {exc}")

    _write_pid()
    atexit.register(_remove_pid)
    signal.signal(signal.SIGTERM, lambda _sig, _frame: (_remove_pid(), exit(0)))
    signal.signal(signal.SIGINT, lambda _sig, _frame: (_remove_pid(), exit(0)))

    stop_event = threading.Event()
    watcher = threading.Thread(
        target=sse.watch_design_dir, args=(lambda: paths.DESIGN_DIR, stop_event),
        daemon=True, name="drift-watcher",
    )
    watcher.start()

    print(f"drift → http://{host}:{port}")
    print(f"  DB:     {paths.DB_PATH}")
    print(f"  Design: {paths.DESIGN_DIR}")
    print(f"  System: {paths.SYSTEM_MD_PATH}")

    try:
        ThreadingHTTPServer((host, port), DriftHandler).serve_forever()
    finally:
        stop_event.set()
