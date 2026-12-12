"""
server/app.py — router: wires server/api.py (pure) + static.py + inline.py +
sse.py to an actual http.server socket. This is the only module that talks
to a socket.
"""

import errno
import json
import os
import re
import signal
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from drift import ids, paths
from drift.db import entities as entities_db
from drift.db import variants as variants_db
from drift.capture.sheet import render_compare_sheet
from drift.server import api, liveness, sse, static

_UI_DIR = Path(__file__).resolve().parent.parent / "ui"

# Largest request body the server will read (d-012).
_MAX_BODY_BYTES = 32 * 1024 * 1024

_RE_UI = re.compile(r"^/ui/([\w./\-]+)$")
_RE_DESIGN = re.compile(r"^/design/(.+)$")
_RE_SCREENSHOTS = re.compile(r"^/screenshots/(.+)$")
_RE_SCREEN_BY_ID = re.compile(r"^/screen/(\d+)$")
_RE_VARIANT_SCREENSHOT_UPLOAD = re.compile(r"^/variants/(screen|component|flow)/(\d+)/screenshot$")

# Per-process nonce gating ?js= execution on /design/*, set once in serve().
# See static._build_injection_script — a bare ?js= without a matching
# ?token= is dropped rather than executed. None outside serve() (e.g. in
# tests calling api.handle directly), which makes ?js= unconditionally inert.
_JS_NONCE: str | None = None


def _send(handler: BaseHTTPRequestHandler, status: int, headers: dict, body: bytes) -> None:
    assert isinstance(body, bytes), "body must be bytes"
    handler.send_response(status)
    headers = {**headers, "X-Frame-Options": "SAMEORIGIN"}
    for key, value in headers.items():
        handler.send_header(key, value)
    handler.send_header("Content-Length", str(len(body)))
    handler.end_headers()
    handler.wfile.write(body)


def _json_error(handler: BaseHTTPRequestHandler, message: str, status: int) -> None:
    _send(handler, status, {"Content-Type": "application/json"}, json.dumps({"error": message}).encode("utf-8"))


def _host_allowed(host: str | None, port: int) -> bool:
    """True iff host is localhost/127.0.0.1/[::1] with exactly the bound port (DNS-rebinding defence)."""
    assert isinstance(port, int) and port > 0, "port must be a positive int"
    if not host:
        return False
    name, sep, host_port = host.rpartition(":")
    if not sep or host_port != str(port):
        return False
    return name.lower() in ("localhost", "127.0.0.1", "[::1]")


def _content_length_error(raw: str | None) -> tuple[int, str] | None:
    """Classify a Content-Length header: (status, message) when unusable, None when readable."""
    if raw is None or raw == "":
        return None
    try:
        length = int(raw.strip())
    except ValueError:
        return 400, "invalid Content-Length"
    if length < 0:
        return 400, "invalid Content-Length"
    if length > _MAX_BODY_BYTES:
        return 413, "request body too large"
    return None


class DriftHandler(BaseHTTPRequestHandler):

    def parse_request(self) -> bool:
        """Reject any request whose Host is not this server's loopback address, before routing."""
        if not super().parse_request():
            return False
        port = self.server.server_address[1]
        if not _host_allowed(self.headers.get("Host"), port):
            _json_error(self, "host not allowed", 403)
            return False
        return True

    def log_message(self, *_args) -> None:
        pass  # suppress default per-request logging

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------

    def _read_body(self) -> bytes | None:
        """Read the request body; None means an error response was already sent."""
        raw = self.headers.get("Content-Length")
        err = _content_length_error(raw)
        if err:
            _json_error(self, err[1], err[0])
            return None
        length = int(raw) if raw else 0
        return self.rfile.read(length) if length > 0 else b""

    def _query_dict(self, query_string: str) -> dict:
        return parse_qs(query_string)

    def _parse_multipart_file(self, body: bytes) -> bytes | None:
        from email.parser import BytesParser
        content_type = self.headers.get("Content-Type", "")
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
            raw = unquote(match.group(1))
            if not static.is_safe_subpath(raw):
                _json_error(self, "invalid path", 400)
                return
            status, headers, body = static.read_static_file(_UI_DIR, raw)
            _send(self, status, headers, body)
            return

        match = _RE_DESIGN.match(path)
        if match:
            raw = unquote(match.group(1))
            if not static.is_safe_subpath(raw):
                _json_error(self, "invalid path", 400)
                return
            status, headers, body = static.read_design_file(paths.DESIGN_DIR, raw, query, _JS_NONCE)
            _send(self, status, headers, body)
            return

        match = _RE_SCREENSHOTS.match(path)
        if match:
            raw = unquote(match.group(1))
            if not static.is_safe_subpath(raw):
                _json_error(self, "invalid path", 400)
                return
            status, headers, body = static.read_static_file(paths.SCREENSHOTS_DIR, raw)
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
            self._upload_screenshot(match.group(1), int(match.group(2)))
            return
        self._delegate("POST")

    def do_PUT(self) -> None:
        self._delegate("PUT")

    def do_PATCH(self) -> None:
        self._delegate("PATCH")

    def do_DELETE(self) -> None:
        self._delegate("DELETE")

    def _origin_allowed(self) -> bool:
        """Reject cross-origin mutating /api/* requests.

        Browsers attach Origin on cross-origin fetch/XHR (always for
        non-GET/JSON requests, which is exactly what mutating /api/* calls
        are). No Origin header means the request didn't come from a browser
        context that sets one (curl, same-page form nav) — allow it through;
        a mismatched Origin is the actual cross-site attack this blocks.
        """
        origin = self.headers.get("Origin")
        if not origin:
            return True
        host = self.headers.get("Host", "")
        origin_host = urlparse(origin).netloc
        return bool(host) and origin_host == host

    def _delegate(self, method: str) -> None:
        parsed = urlparse(self.path)
        if not self._origin_allowed():
            _json_error(self, "cross-origin request rejected", 403)
            return
        body = self._read_body()
        if body is None:
            return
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
        status, headers, body = static.read_design_file(paths.DESIGN_DIR, selected, query, _JS_NONCE)
        _send(self, status, headers, body)

    def _serve_compare(self, query: str) -> None:
        qs = parse_qs(query)
        raw_ids = qs.get("ids", [""])[0]
        try:
            # "type:id" pairs, e.g. "screen:24,component:5" — variant ids are
            # only unique per entity-type table, so the type is required to
            # look up the right row (see _find_variant_entry).
            keys = [item for item in raw_ids.split(",") if item.strip()]
            variant_keys = []
            for item in keys:
                entity_type, _, id_str = item.partition(":")
                if entity_type not in ("screen", "component", "flow") or not id_str:
                    raise ValueError(item)
                variant_keys.append((entity_type, int(id_str)))
        except ValueError:
            _json_error(self, "ids must be a comma-separated list of type:id pairs, e.g. screen:24,component:5", 400)
            return
        if not (1 <= len(variant_keys) <= 4):
            _json_error(self, "compare supports 1-4 ids", 400)
            return

        entries = []
        for entity_type, variant_id in variant_keys:
            entry = self._find_variant_entry(entity_type, variant_id)
            if entry is None:
                _json_error(self, f"{entity_type} variant {variant_id} not found", 404)
                return
            entries.append(entry)

        html = render_compare_sheet(entries)
        _send(self, 200, {"Content-Type": "text/html; charset=utf-8"}, html.encode("utf-8"))

    @staticmethod
    def _find_variant_entry(entity_type: str, variant_id: int) -> dict | None:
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
        self.send_header("X-Frame-Options", "SAMEORIGIN")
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

    def _upload_screenshot(self, entity_type: str, variant_id: int) -> None:
        if not self._origin_allowed():
            _json_error(self, "cross-origin request rejected", 403)
            return
        body = self._read_body()
        if body is None:
            return
        file_bytes = self._parse_multipart_file(body)
        if file_bytes is None:
            _json_error(self, "No file in request", 400)
            return
        paths.SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
        # Bare filename, not an absolute path — matches how /screenshots/<name>
        # resolves names relative to SCREENSHOTS_DIR (see cli/cmd_top.py's
        # _cmd_screenshot, which stores the same bare-filename shape).
        safe_name = f"{entity_type}_variant_{variant_id}.png"
        (paths.SCREENSHOTS_DIR / safe_name).write_bytes(file_bytes)
        updated = variants_db.update_variant_screenshot(entity_type, variant_id, safe_name)
        if not updated:
            _json_error(self, f"{entity_type} variant {variant_id} not found", 404)
            return
        _send(self, 200, {"Content-Type": "application/json"}, json.dumps({"screenshot": safe_name}).encode("utf-8"))


PORT_TRIES = 20


def _bind_first_free(host: str, start: int, tries: int = PORT_TRIES) -> ThreadingHTTPServer:
    """Bind the first free port in start..start+tries-1; other OSErrors propagate."""
    assert 0 < start < 65536, "start port out of range"
    assert tries > 0, "tries must be positive"
    assert start + tries - 1 < 65536, "port range exceeds 65535"
    for port in range(start, start + tries):
        try:
            return ThreadingHTTPServer((host, port), DriftHandler)
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
    raise OSError(errno.EADDRINUSE, f"ports {start}-{start + tries - 1} all in use")


def _write_server_info(port: int, js_nonce: str) -> None:
    """Write .drift/server.json: pid + bound port + js_nonce.

    cli/cmd_top.py's _running_server_info() reads this back — the CLI
    process's own environment (DRIFT_PORT) has no relation to what port a
    separately-started server actually bound, so this file is the only
    source of truth for "what port/nonce does the live server use".
    server.pid is written by liveness.acquire_server_lock, not here.
    """
    paths.SERVER_INFO_FILE.parent.mkdir(parents=True, exist_ok=True)
    paths.SERVER_INFO_FILE.write_text(json.dumps({"pid": os.getpid(), "port": port, "js_nonce": js_nonce}))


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
    """Start the drift server. Blocks forever (or until interrupted).

    Takes the lock on .drift/server.pid, binds the first free port from
    `port` upward, and only then writes .drift/server.json. Both files are
    removed on exit (normal or signaled) or bind failure — `drift serve
    --stop` / `--restart` and the CLI's _running_server_info() both depend
    on server.json existing while the server is alive.
    """
    global _JS_NONCE
    lock_fd = liveness.acquire_server_lock()
    if lock_fd is None:
        sys.exit("drift server already running for this project (.drift/server.pid is locked).")
    _JS_NONCE = ids.token()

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
        httpd = _bind_first_free(host, port)
    except OSError as exc:
        _remove_server_info(lock_fd)
        os.close(lock_fd)
        sys.exit(f"drift server could not bind: {exc}")
    bound = httpd.server_address[1]
    _write_server_info(bound, _JS_NONCE)
    signal.signal(signal.SIGTERM, lambda _sig, _frame: (_remove_server_info(lock_fd), sys.exit(0)))
    signal.signal(signal.SIGINT, lambda _sig, _frame: (_remove_server_info(lock_fd), sys.exit(0)))

    stop_event = threading.Event()
    watcher = threading.Thread(
        target=sse.watch_design_dir, args=(lambda: paths.DESIGN_DIR, stop_event),
        daemon=True, name="drift-watcher",
    )
    watcher.start()

    print(f"drift → http://{host}:{bound}", flush=True)
    print(f"  DB:     {paths.DB_PATH}")
    print(f"  Design: {paths.DESIGN_DIR}")
    print(f"  System: {paths.SYSTEM_MD_PATH}")

    try:
        httpd.serve_forever()
    finally:
        stop_event.set()
        httpd.server_close()
        _remove_server_info(lock_fd)
        os.close(lock_fd)
