"""
cli/cmd_top.py — top-level commands: init, context, tree, log, serve,
add-variant, screenshot, update.
"""

import os
import shutil as _shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable

import difflib

import typer

from drift import ids, paths
from drift.cli.cmd_entities import Outcome
from drift.cli.common import ENTITY_TYPES, EntityType, command, root, variant_id_option
from drift.capture.browser import screenshot as browser_screenshot
from drift.db import init_db
from drift.db import deltas as deltas_db
from drift.db import elements as elements_db
from drift.db import entities as entities_db
from drift.db import prefs as prefs_db
from drift.db import screen_types as screen_types_db
from drift.db import variants as variants_db
from drift.server import liveness

_ENTITY_TYPES = ENTITY_TYPES
_TYPE = typer.Option(..., "--type")
SERVER_HOST = "127.0.0.1"
STOP_POLL_TRIES = 30
STOP_POLL_SECONDS = 0.1
_UPDATE_BASE_URL = "https://raw.githubusercontent.com/Suanlianmang/drift/main"


def _get_item(entity_type: str, entity_id: int) -> dict | None:
    return entities_db.get_entity(entity_type, entity_id)


def _not_found(entity_type: str, entity_id) -> dict:
    text = f"Error: {entity_type.capitalize()} #{entity_id} not found."
    return {"kind": "error", "text": text, "data": {"error": text}}


def _safe_lint_summary(file_name: str) -> tuple[dict | None, str]:
    """Lint `file_name`, isolated from analysis exceptions.

    `log`/`screenshot` already did the thing they're reporting on (the
    delta is written, the PNG is saved) by the time this runs — an
    unrelated analysis bug (e.g. a DB error inside params_by_key) must
    never turn that success into exit 1. Returns (summary, line):
    summary is None both when the file is missing/unreadable and when
    linting raised; the line always says which, by the same wording
    either way.
    """
    assert file_name and file_name.strip(), "file_name must not be empty"
    from drift.cli.cmd_quality import lint_summary, lint_summary_line

    try:
        summary = lint_summary(file_name)
    except Exception as exc:
        return None, f"lint: skipped (analysis failed: {type(exc).__name__}: {exc})"
    if summary is None:
        return None, f"lint: skipped (file missing or unreadable: {file_name})"
    return summary, lint_summary_line(summary)


@command(root, "init", help="Init DB, copy system.md, seed from design/")
def init() -> dict:
    init_db()
    lines = ["Initialized: DB schema created, screenshots dir ready."]

    top_level_design = Path.cwd() / "design"
    if top_level_design.is_dir():
        lines.append("Warning: found top-level design/ directory. drift serves files from .drift/design/ — move or copy your files there.")

    if paths.DESIGN_DIR.is_dir():
        html_files = sorted(p.name for p in paths.DESIGN_DIR.iterdir() if p.name.lower().endswith(".html"))
        # Idempotency: re-seeding a project that already has entities would
        # duplicate every screen (schema uses CREATE TABLE IF NOT EXISTS, so
        # a second `init` otherwise succeeds silently and doubles up).
        # Grouping-then-creating can't be made incremental without risking a
        # half-seeded screen (new variant of an already-seeded group creating
        # a second screen of the same name), so refuse outright instead.
        already_has_entities = any(entities_db.list_entities(t) for t in _ENTITY_TYPES)
        if already_has_entities:
            lines.append("Screens/components/flows already exist — skipping seed (init is not meant to be re-run after entities exist).")
        elif html_files:
            count = _seed_from_design(html_files)
            lines.append(f"Seeded {count} screen(s) from .drift/design/.")
        else:
            lines.append(".drift/design/ found but no HTML files to seed.")
    else:
        lines.append("No .drift/design/ directory found — skipping seed.")

    return {"kind": "lines", "lines": lines, "data": {"initialized": True}}


import re as _re

_RE_VARIANT_SUFFIX = _re.compile(r"(-v\d+|_alt\d*|-option-[^.]+)$", _re.IGNORECASE)


def _seed_from_design(html_files: list[str]) -> int:
    screen_type_id = screen_types_db.resolve(None)  # a fresh project has only desktop
    groups: dict[str, list[str]] = {}
    for filename in html_files:
        stem = Path(filename).stem
        base = _RE_VARIANT_SUFFIX.sub("", stem)
        groups.setdefault(base, []).append(filename)

    for base_stem, files in groups.items():
        name = base_stem.replace("-", " ").replace("_", " ").title()
        screen = entities_db.create_entity("screen", name)
        for index, filename in enumerate(files):
            variants_db.create_variant("screen", screen["id"], filename, label=f"v{index + 1}",
                                       screen_type_id=screen_type_id)
        entities_db.update_entity("screen", screen["id"], selected_file=files[0])
    return len(groups)


@command(root, "context", help="Show context: per-entity with --type/--id, project-wide otherwise")
def context(
    type: EntityType | None = typer.Option(None, "--type"),
    id: int | None = typer.Option(None, "--id"),
    new_screen: str | None = typer.Option(None, "--new-screen",
                                          help="Rank existing components as reuse candidates for this description"),
) -> dict:
    if type is None or id is None:
        return _context_global(new_screen)

    item = _get_item(type, id)
    if item is None:
        return _not_found(type, id)

    rules_text = None
    if paths.SYSTEM_MD_PATH.exists():
        content = paths.SYSTEM_MD_PATH.read_text(encoding="utf-8")
        start_marker, end_marker = "<!-- GLOBAL-RULES-START -->", "<!-- GLOBAL-RULES-END -->"
        if start_marker in content and end_marker in content:
            text = content[content.index(start_marker) + len(start_marker):content.index(end_marker)].strip()
            rules_text = text or None

    deltas = deltas_db.list_deltas(type, id)
    result = {"item": item, "entity_type": type, "rules_text": rules_text, "deltas": deltas}
    return {"kind": "context", **result, "data": {"item": item, "deltas": deltas}}


def _context_global(new_screen: str | None) -> dict:
    """Project-wide reuse briefing: preferred defaults, existing
    elements/components, recent outcomes — in that order, so Claude sees
    what exists before proposing anything new."""
    global_prefs = prefs_db.list_global_prefs()
    elements = elements_db.list_elements()
    components = entities_db.list_entities("component")
    recent_accepted = deltas_db.list_recent_outcome_deltas("accepted", days=14, limit=5)
    recent_rejected = deltas_db.list_recent_outcome_deltas("rejected", days=14, limit=5)

    lines = ["=== PROJECT CONTEXT ==="]

    lines += ["", "PREFERRED DEFAULTS"]
    if global_prefs:
        for p in global_prefs:
            lines.append(f"  {p['param']} = {p['value']}  (approved x{p['approve_count']})")
    else:
        lines.append("  (none approved yet)")

    lines += ["", f"EXISTING ELEMENTS ({len(elements)})"]
    for e in elements:
        params = ", ".join(f"{k}={v}" for k, v in e["params"].items()) or "(no params)"
        lines.append(f"  {e['key']}  {params}")
    if not elements:
        lines.append("  (none)")

    lines += ["", f"EXISTING COMPONENTS ({len(components)})"]
    for c in components:
        lines.append(f"  #{c['id']} {c['name']}  — {c.get('description') or '(no description)'}")
    if not components:
        lines.append("  (none)")

    if new_screen:
        lines += ["", f"REUSE CANDIDATES for \"{new_screen}\":"]
        scored = []
        for c in components:
            haystack = f"{c['name']} {c.get('description') or ''}"
            score = difflib.SequenceMatcher(None, new_screen.lower(), haystack.lower()).ratio()
            scored.append((score, c))
        scored.sort(key=lambda t: t[0], reverse=True)
        for score, c in scored[:5]:
            lines.append(f"  {score:.2f}  #{c['id']} {c['name']}")
        if not scored:
            lines.append("  (no components registered yet)")

    lines += ["", "RECENT OUTCOMES (last 14 days)"]
    for d in recent_accepted:
        lines.append(f"  accepted  {d['entity_type']} #{d['entity_id']}  {d.get('reason') or d.get('target') or ''}")
    for d in recent_rejected:
        lines.append(f"  rejected  {d['entity_type']} #{d['entity_id']}  {d.get('reason') or d.get('target') or ''}")
    if not recent_accepted and not recent_rejected:
        lines.append("  (none)")

    data = {
        "preferred_defaults": global_prefs, "elements": elements, "components": components,
        "recent_outcomes": {"accepted": recent_accepted, "rejected": recent_rejected},
    }
    return {"kind": "lines", "lines": lines, "data": data}


@command(root, "tree", help="Show project tree")
def tree(full: bool = typer.Option(False, "--full")) -> dict:
    screens = entities_db.list_entities("screen")
    components = entities_db.list_entities("component")
    flows = entities_db.list_entities("flow")
    data = {"screens": screens, "components": components, "flows": flows}
    return {"kind": "tree", "full": full, **data, "data": data}


@command(root, "log", help="Log a one-line iteration note")
def log(
    message: str,
    type: EntityType = _TYPE,
    id: int = typer.Option(..., "--id"),
    variant_id: int | None = variant_id_option(),
    outcome: Outcome | None = typer.Option(None, "--outcome"),
) -> dict:
    item = _get_item(type, id)
    if item is None:
        return _not_found(type, id)

    variant = None
    if variant_id is not None:
        variant = next((v for v in item["variants"] if v["id"] == variant_id), None)
        if variant is None:
            text = f"Error: variant #{variant_id} not found on {type} #{id}."
            return {"kind": "error", "text": text, "data": {"error": text}}

    delta = deltas_db.add_delta(
        entity_type=type, entity_id=id, type="other", reason=message,
        variant_id=variant_id, outcome_type=outcome,
    )
    outcome_suffix = f"  outcome: {outcome}" if outcome else ""
    variant_suffix = f" variant #{variant_id}" if variant_id is not None else ""
    text = f"Logged on {type} #{id}{variant_suffix} (delta #{delta['id']}): {message}{outcome_suffix}"

    lint_target_file = variant["file"] if variant is not None else item.get("selected_file")
    lines = [text]
    summary = None
    if lint_target_file is not None:
        summary, lint_line = _safe_lint_summary(lint_target_file)
        lines.append(lint_line)
    return {"kind": "lines", "lines": lines, "data": {**delta, "lint": summary}}


def _stop_server(pid: int, kill: Callable[[int, int], None] = os.kill,
                 sleep: Callable[[float], None] = time.sleep) -> bool:
    """SIGTERM a live server and wait for it to release its lock.

    Only call with a pid that liveness.live_server() reported. Returns True
    once the server is gone, False if it is still live after the wait.
    Never sends SIGKILL.
    """
    assert pid > 0, "pid must be positive"
    try:
        kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return True
    for _ in range(STOP_POLL_TRIES):
        sleep(STOP_POLL_SECONDS)
        if liveness.live_server() is None:
            return True
    return False


def _message(text: str, data: dict) -> dict:
    return {"kind": "message", "text": text, "data": data}


def _plain_error(text: str, data: dict) -> dict:
    return {"kind": "error", "text": text, "data": data}


@command(root, "serve", help="Start the drift server")
def serve(
    port: int = typer.Option(7842, "--port"),
    stop: bool = typer.Option(False, "--stop"),
    restart: bool = typer.Option(False, "--restart"),
    status: bool = typer.Option(False, "--status", help="Print this project's drift server URL, or that it is not running"),
    create_db: bool = typer.Option(False, "--create-db", help="Create the DB schema and .drift/ dirs first if they don't exist yet"),
) -> dict:
    if stop + restart + status > 1:
        return _plain_error("Error: --stop, --restart and --status are mutually exclusive.", {})
    live = liveness.live_server()
    stopped = live is None
    starting = live is not None and (live.pid is None or live.port is None)

    if status:
        if stopped:
            return _plain_error("drift server not running.", {"state": "stopped", "port": None, "pid": None})
        if starting:
            return _plain_error("drift server starting, retry.", {"state": "starting", "port": None, "pid": live.pid})
        return _message(f"drift server running at http://{SERVER_HOST}:{live.port} (PID {live.pid}).",
                        {"state": "running", "port": live.port, "pid": live.pid})

    if stop and stopped:
        return _message("drift server not running.", {"stopped": False, "pid": None})
    if (stop or restart) and starting:
        return _plain_error("drift server starting, retry.", {"state": "starting"})
    if (stop or restart) and not stopped:
        if _stop_server(live.pid):
            if stop:
                return _message(f"Stopped drift server (PID {live.pid}).", {"stopped": True, "pid": live.pid})
        else:
            text = f"Error: drift server (PID {live.pid}) did not stop within 3 s."
            return _plain_error(text, {"error": text})
    elif not stopped:
        if starting:
            return _message("drift server starting, retry.", {"state": "starting"})
        text = f"drift server already running at http://{SERVER_HOST}:{live.port} (PID {live.pid}). Use --stop to stop it."
        return _message(text, {"already_running": True, "port": live.port, "pid": live.pid})

    if create_db and not paths.DB_PATH.exists():
        init_db()

    server_module = "drift.server.app"
    os.environ["DRIFT_PORT"] = str(port)  # plain assignment: setdefault would silently ignore --port
                                            # if DRIFT_PORT happened to already be exported in the shell
    subprocess.run([sys.executable, "-c", f"import os; from drift import paths as p; from pathlib import Path; "
                                            f"p.configure(Path.cwd()); from drift.server.app import serve; "
                                            f"serve({SERVER_HOST!r}, int(os.environ.get('DRIFT_PORT', {port})))"])
    return {"kind": "message", "text": "drift server stopped.", "data": {}}


def _copy_source_file(src_path: str) -> str:
    """Copy a file (absolute or relative-with-directory) into DESIGN_DIR. Returns the stored filename."""
    src = Path(src_path)
    if not src.exists():
        raise ValueError(f"file not found: {src}")
    destination = paths.DESIGN_DIR / src.name
    if destination.exists() and destination.resolve() != src.resolve():
        destination = paths.DESIGN_DIR / f"{src.stem}-{ids.suffix()}{src.suffix}"
    if not destination.exists():
        paths.DESIGN_DIR.mkdir(parents=True, exist_ok=True)
        _shutil.copy2(src, destination)
    return destination.name


def _variant_screen_type(entity_type: str, screen_type: str | None, source_variant: dict | None) -> int | None:
    """The screen type id for the new variant (None for components and flows). ValueError when unresolvable."""
    if entity_type != "screen":
        if screen_type is not None:
            raise ValueError("--screen-type is for screen variants only.")
        return None
    if screen_type is None and source_variant is not None and source_variant["entity_type"] == "screen":
        return source_variant["screen_type_id"]
    return screen_types_db.resolve(screen_type)


@command(root, "add-variant", help="Add a variant to any item type")
def add_variant(
    type: EntityType = _TYPE,
    id: int = typer.Option(..., "--id"),
    file: str | None = typer.Option(None, "--file", help="Source file (path or filename already in .drift/design/)"),
    from_variant_id: int | None = variant_id_option(name="--from-variant-id", help="Copy an existing variant's file instead of --file"),
    label: str | None = typer.Option(None, "--label"),
    ui_description: str | None = typer.Option(None, "--ui-description"),
    notes: str | None = typer.Option(None, "--notes"),
    rationale: str | None = typer.Option(None, "--rationale"),
    screen_type: str | None = typer.Option(None, "--screen-type",
                                           help="Screen type name (screen variants; needed when the project has more than one)"),
) -> dict:
    source_variant = None
    if from_variant_id is not None:
        source_variant = variants_db.get_variant(from_variant_id)
        if source_variant is None:
            text = f"Error: variant #{from_variant_id} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
    try:
        screen_type_id = _variant_screen_type(type, screen_type, source_variant)
    except ValueError as exc:
        return {"kind": "error", "text": f"Error: {exc}", "data": {"error": f"Error: {exc}"}}

    if source_variant is not None:

        source_path = paths.DESIGN_DIR / source_variant["file"]
        if not source_path.exists():
            text = f"Error: source file not found: {source_path}"
            return {"kind": "error", "text": text, "data": {"error": text}}
        new_name = f"{source_path.stem}-{ids.suffix()}{source_path.suffix}"
        _shutil.copy2(source_path, paths.DESIGN_DIR / new_name)

        variant = variants_db.create_variant(
            type, id, new_name,
            label=label,
            ui_description=ui_description or source_variant.get("ui_description"),
            notes=notes,
            rationale=rationale or source_variant.get("rationale"),
            screen_type_id=screen_type_id,
        )
        text = f"Created {type} variant #{variant['id']}: {variant['file']} (copied from #{from_variant_id})"

        from drift.cli.cmd_quality import run_scan
        run_scan()

        return {"kind": "message", "text": text, "data": variant}

    file_arg = file
    if not file_arg:
        text = "Error: provide --file or --from-variant-id."
        return {"kind": "error", "text": text, "data": {"error": text}}

    src = Path(file_arg)
    lines = []
    if src.is_absolute() or src.parent != Path("."):
        try:
            stored = _copy_source_file(file_arg)
        except ValueError as exc:
            return {"kind": "error", "text": f"Error: {exc}", "data": {"error": str(exc)}}
        lines.append(f"Copied {stored} into .drift/design/")
    else:
        stored = file_arg
        if not (paths.DESIGN_DIR / stored).exists():
            lines.append("Warning: file not found in .drift/design/ — the server will 404. Copy the file there first.")

    variant = variants_db.create_variant(
        type, id, stored, label=label,
        ui_description=ui_description, notes=notes,
        rationale=rationale, screen_type_id=screen_type_id,
    )
    lines.append(f"Created {type} variant #{variant['id']}: {variant['file']}")

    from drift.cli.cmd_quality import run_scan
    run_scan()

    return {"kind": "lines", "lines": lines, "data": variant}


def _running_server_info() -> dict | None:
    """Return {"port", "pid"} for this project's live drift server, else None.

    Liveness and the bound port come from the flock on .drift/server.pid
    (liveness.live_server()).
    """
    live = liveness.live_server()
    if live is None or live.pid is None or live.port is None:
        return None
    return {"port": live.port, "pid": live.pid}


def _server_required_error(action_label: str) -> dict:
    text = f"Error: {action_label} requires the drift server running (`drift serve`)."
    return {"kind": "error", "text": text, "data": {"error": text}}


def _normalize_route(route: str) -> str:
    """Normalize a --route value to a "#/..." hash fragment.

    Accepts whatever a user pastes: a bare name ("elements"), a full path
    ("/#/elements"), a hash already present ("#elements" / "#/elements"),
    or a full URL copied from the browser's address bar
    ("http://localhost:7842/#/elements") — only the fragment after the
    LAST '#' matters; scheme/host/port are discarded.

    Raises AssertionError on an empty/whitespace-only route (a
    programmer/caller error for direct use of this helper) and ValueError
    if the value looks like a URL but carries no '#' fragment to extract
    at all. _cmd_screenshot_route converts both into a clean CLI error
    before they can reach a user as a bare traceback.
    """
    assert route and route.strip(), "route must not be empty"
    value = route.strip()
    if "://" in value and "#" not in value:
        raise ValueError(f"route looks like a URL but has no '#' fragment to extract: {route!r}")
    if "#" in value:
        value = "#" + value.rsplit("#", 1)[1]
    else:
        value = "#" + value
    if not value.startswith("#/"):
        value = "#/" + value[1:]
    return value


def _route_slug(route: str) -> str:
    """Turn a route into a filesystem-safe slug: lowercase ASCII [a-z0-9-]
    only, runs of non-alnum collapsed to one '-', capped at 60 chars.

    str.isalnum() alone would let non-ASCII letters/digits through (it's
    Unicode-aware) — explicitly restricting to .isascii() keeps the slug
    inside the documented charset.
    """
    raw = _normalize_route(route).lstrip("#/")
    chars = [c if (c.isascii() and c.isalnum()) else "-" for c in raw.lower()]
    slug = "".join(chars)
    while "--" in slug:
        slug = slug.replace("--", "-")
    slug = slug.strip("-")
    assert slug, f"route produced an empty slug: {route!r}"
    return slug[:60]


def _route_url(port: int, route: str) -> str:
    assert port > 0, f"port must be positive: {port}"
    return f"http://localhost:{port}/?capture=1{_normalize_route(route)}"


def _design_url(selected_file: str, port: int | None) -> str:
    """The served design file when the server runs (elements.css injected), else file://."""
    if port is None:
        return (paths.DESIGN_DIR / selected_file).as_uri()
    return f"http://localhost:{port}/design/{selected_file}"


def _screenshot_route(route: str, width: int | None, height: int | None, conflicts: bool) -> dict:
    """Capture a dashboard route (e.g. "elements") instead of a design file."""
    if conflicts:
        text = "Error: --route can't be combined with --type/--id/--variant-id/--element/--js/--class."
        return {"kind": "error", "text": text, "data": {"error": text}}

    if not route or not route.strip():
        text = "Error: --route must not be empty."
        return {"kind": "error", "text": text, "data": {"error": text}}
    try:
        slug = _route_slug(route)
    except (AssertionError, ValueError) as exc:
        text = f"Error: invalid --route {route!r}: {exc}"
        return {"kind": "error", "text": text, "data": {"error": text}}

    server_info = _running_server_info()
    if server_info is None:
        return _server_required_error("--route")
    port = int(server_info["port"])

    url = _route_url(port, route)
    paths.SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    out = paths.SCREENSHOTS_DIR / f"route-{slug}.png"
    out.unlink(missing_ok=True)  # a stale file from a previous failed run can't fake success

    error = browser_screenshot(url, out, width or _DEFAULT_WIDTH, height or _DEFAULT_HEIGHT)
    if error or not out.exists():
        text = error or "Error: screenshot not created."
        return {"kind": "error", "text": text, "data": {"error": text}}

    lines = [f"Screenshot saved: {out}"]
    data = {"path": str(out), "route": _normalize_route(route), "url": url}
    return {"kind": "lines", "lines": lines, "data": data}


_DEFAULT_WIDTH, _DEFAULT_HEIGHT = 1280, 800


def _capture_size(width_arg: int | None, height_arg: int | None, variant: dict | None) -> tuple[int, int]:
    """--width/--height when given, else the screen variant's screen type size, else 1280x800."""
    width, height = _DEFAULT_WIDTH, _DEFAULT_HEIGHT
    if variant is not None and variant.get("screen_type_id") is not None:
        screen_type = screen_types_db.get_by_id(variant["screen_type_id"])
        assert screen_type is not None, f"variant {variant['id']} has a missing screen type"
        width, height = screen_type["width"], screen_type["height"]
    return (width_arg if width_arg is not None else width,
            height_arg if height_arg is not None else height)


@command(root, "screenshot", help="Screenshot the selected file, or a specific variant")
def screenshot(
    type: EntityType | None = typer.Option(None, "--type",
                                    help="With --id: capture that item's selected variant"),
    id: int | None = typer.Option(None, "--id"),
    variant_id: int | None = variant_id_option(help="Capture this exact variant"),
    width: int | None = typer.Option(None, "--width", help="Default: the screen variant's screen type width, else 1280"),
    height: int | None = typer.Option(None, "--height",
                                      help="Default: the screen type height, else 800. With --element: the viewport height only"),
    js: str | None = typer.Option(None, "--js", help="Run this JS in the page before capture"),
    classes: list[str] = typer.Option([], "--class", metavar="SELECTOR:CLASS",
                                      help="Add CLASS to the first SELECTOR match before capture (repeatable)"),
    element: str | None = typer.Option(None, "--element", metavar="SELECTOR", help="Capture just this element's box"),
    route: str | None = typer.Option(None, "--route", metavar="ROUTE",
                                     help='Capture a dashboard route instead of a design file, e.g. "elements", '
                                          '"#/element?key=button/primary". Server must be running.'),
) -> dict:
    if route is not None:
        conflicts = type is not None or id is not None or variant_id is not None or bool(element or js or classes)
        return _screenshot_route(route, width, height, conflicts)

    variant = None
    entity_type = type
    entity_id = id

    if variant_id is not None:
        if type is not None or id is not None:
            text = "Error: --variant-id takes no --type/--id; variant ids are plain."
            return {"kind": "error", "text": text, "data": {"error": text}}
        variant = variants_db.get_variant(variant_id)
        if variant is None:
            text = f"Error: variant #{variant_id} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
        entity_type, entity_id = variant["entity_type"], variant["entity_id"]
        selected_file = variant["file"]
    else:
        if entity_type is None or entity_id is None:
            text = "Error: provide --variant-id, or both --type and --id."
            return {"kind": "error", "text": text, "data": {"error": text}}
        item = _get_item(entity_type, entity_id)
        if item is None:
            return _not_found(entity_type, entity_id)
        selected_file = item.get("selected_file")
        if not selected_file:
            text = f"Error: {entity_type} #{entity_id} has no selected file. Select a variant first."
            return {"kind": "error", "text": text, "data": {"error": text}}
        variant = next((v for v in item["variants"] if v["file"] == selected_file), None)

    width, height = _capture_size(width, height, variant)

    design_file = paths.DESIGN_DIR / selected_file
    if not design_file.exists():
        text = f"Error: Design file not found: {design_file}"
        return {"kind": "error", "text": text, "data": {"error": text}}

    paths.SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    out = paths.SCREENSHOTS_DIR / (f"variant_{variant['id']}.png" if variant else f"{entity_type}-{entity_id}-x.png")

    server_info = _running_server_info()
    port = int(server_info["port"]) if server_info else None
    error = browser_screenshot(_design_url(selected_file, port), out, width, height,
                               selector=element, js=js, classes=classes)
    if error:
        return {"kind": "error", "text": error, "data": {"error": error}}

    if not out.exists():
        text = "Error: screenshot not created."
        return {"kind": "error", "text": text, "data": {"error": text}}

    if variant:
        # Bare filename, not the absolute path — matches how /screenshots/<name>
        # (server/app.py) resolves names relative to SCREENSHOTS_DIR, and how
        # the server's own upload path (_upload_screenshot) stores screenshots.
        variants_db.update_variant_screenshot(variant["id"], out.name)

    summary, lint_line = _safe_lint_summary(selected_file)
    lines = [f"Screenshot saved: {out}"]
    if port is None:
        lines.append(
            "warning: drift server not running — captured via file://, /drift/elements.css NOT injected, "
            "so drift params are unresolved. Start `drift serve` and recapture."
        )
    lines.append(lint_line)
    return {"kind": "lines", "lines": lines, "data": {"path": str(out), "lint": summary, "elements_css": port is not None,
                     "width": width, "height": height}}


@command(root, "update", help="Update the drift CLI to the latest version")
def update() -> dict:
    r1 = subprocess.run(f"curl -fsSL {_UPDATE_BASE_URL}/get.sh | bash", shell=True)
    if r1.returncode != 0:
        text = "Error: CLI update failed."
        return {"kind": "error", "text": text, "data": {"error": text}}
    r2 = subprocess.run(f"curl -fsSL {_UPDATE_BASE_URL}/skill-install.sh | bash", shell=True)
    if r2.returncode != 0:
        text = "Error: skill update failed."
        return {"kind": "error", "text": text, "data": {"error": text}}
    return {"kind": "message", "text": "drift updated.", "data": {"updated": True}}
