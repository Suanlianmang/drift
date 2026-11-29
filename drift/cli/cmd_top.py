"""
cli/cmd_top.py — top-level commands: init, start, sync-system, context, tree,
explain, suggest, log, serve, add-variant, screenshot, update.
"""

import argparse
import shutil as _shutil
import subprocess
import sys
from pathlib import Path

import difflib

from drift import clock, ids, paths
from drift.capture.chrome import find_chrome, run_chrome
from drift.db import init_db
from drift.db import deltas as deltas_db
from drift.db import elements as elements_db
from drift.db import entities as entities_db
from drift.db import prefs as prefs_db
from drift.db import quality as quality_db
from drift.db import variants as variants_db

_ENTITY_TYPES = ("screen", "component", "flow")
_UPDATE_BASE_URL = "https://raw.githubusercontent.com/Suanlianmang/drift/main"


def build_top_parsers(sub) -> None:
    sub.add_parser("start", help="Session brief: needs-review, hypotheses, open items, recent outcomes")
    sub.add_parser("init", help="Init DB, copy system.md, seed from design/")
    sub.add_parser("sync-system", help="Write decisions table to system.md")
    sub.add_parser("update", help="Update the drift CLI to the latest version")

    p_serve = sub.add_parser("serve", help="Start the drift server")
    p_serve.add_argument("--port", type=int, default=7842)
    p_serve.add_argument("--stop", action="store_true")
    p_serve.add_argument("--restart", action="store_true")
    p_serve.add_argument("--create-db", action="store_true", help="Create the DB schema and .drift/ dirs first if they don't exist yet")

    p_av = sub.add_parser("add-variant", help="Add a variant to any item type")
    p_av.add_argument("--type", required=True, choices=_ENTITY_TYPES)
    p_av.add_argument("--id", type=int, required=True)
    p_av.add_argument("--file", default=None, help="Source file (path or filename already in .drift/design/)")
    p_av.add_argument("--from-variant-id", type=int, default=None, dest="from_variant_id",
                       help="Copy an existing variant's file instead of --file")
    p_av.add_argument("--label")
    p_av.add_argument("--ui-description", dest="ui_description")
    p_av.add_argument("--notes")
    p_av.add_argument("--rationale", default=None)

    p_sc = sub.add_parser("screenshot", help="Screenshot the selected file, or a specific variant")
    p_sc.add_argument("--type", choices=_ENTITY_TYPES, default=None,
                       help="Only needed with --variant-id when that id exists in more than one type")
    p_sc.add_argument("--id", type=int, default=None)
    p_sc.add_argument("--variant-id", type=int, default=None, dest="variant_id",
                       help="Capture this exact variant. --type only needed if the id is ambiguous.")
    p_sc.add_argument("--width", type=int, default=1280)
    p_sc.add_argument("--height", type=int, default=800, help="Ignored when --element is set (crop height is measured, not chosen)")
    p_sc.add_argument("--js", default=None)
    p_sc.add_argument("--class", dest="classes", action="append", default=[], metavar="SELECTOR:CLASS")
    p_sc.add_argument("--element", default=None, metavar="SELECTOR",
                       help="Capture just this element's bounding box (two-pass: measure, then crop). Requires the server running.")
    p_sc.add_argument("--route", default=None, metavar="ROUTE",
                       help='Capture a dashboard route instead of a design file, e.g. "elements", '
                            '"#/element?key=button/primary". Server must be running.')

    p_ctx = sub.add_parser("context", help="Show context: per-entity with --type/--id, project-wide otherwise")
    p_ctx.add_argument("--type", choices=_ENTITY_TYPES, default=None)
    p_ctx.add_argument("--id", type=int, default=None)
    p_ctx.add_argument("--new-screen", dest="new_screen", default=None,
                        help="Rank existing components as reuse candidates for this description")

    p_tree = sub.add_parser("tree", help="Show project tree")
    p_tree.add_argument("--full", action="store_true")

    p_exp = sub.add_parser("explain", help="Show reorientation doc for a screen/component/flow")
    p_exp.add_argument("--type", required=True, choices=_ENTITY_TYPES)
    p_exp.add_argument("--id", type=int, required=True)

    p_cmp = sub.add_parser("compare", help="Capture a contact-sheet PNG of 1-4 variants (server must be running)")
    p_cmp.add_argument("--variant-ids", required=True, dest="variant_ids",
                        help="Comma-separated type:id pairs, e.g. screen:24,component:5 "
                             "(variant ids are only unique per entity type, so the type is required)")
    p_cmp.add_argument("--width", type=int, default=1200)
    p_cmp.add_argument("--height", type=int, default=900)

    p_log = sub.add_parser("log", help="Log a one-line iteration note")
    p_log.add_argument("--type", required=True, choices=_ENTITY_TYPES)
    p_log.add_argument("--id", type=int, required=True)
    p_log.add_argument("--variant-id", type=int, default=None, dest="variant_id")
    p_log.add_argument("--outcome", choices=["accepted", "rejected", "revised"], default=None)
    p_log.add_argument("message")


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


def _cmd_init(_args: argparse.Namespace) -> dict:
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
    groups: dict[str, list[str]] = {}
    for filename in html_files:
        stem = Path(filename).stem
        base = _RE_VARIANT_SUFFIX.sub("", stem)
        groups.setdefault(base, []).append(filename)

    for base_stem, files in groups.items():
        name = base_stem.replace("-", " ").replace("_", " ").title()
        screen = entities_db.create_entity("screen", name)
        for index, filename in enumerate(files):
            variants_db.create_variant("screen", screen["id"], filename, label=f"v{index + 1}")
        entities_db.update_entity("screen", screen["id"], selected_file=files[0])
    return len(groups)


_DECISIONS_START, _DECISIONS_END = "<!-- DECISIONS-START -->", "<!-- DECISIONS-END -->"
_PENDING_START, _PENDING_END = "<!-- PENDING-START -->", "<!-- PENDING-END -->"


def _cmd_sync_system(_args: argparse.Namespace) -> dict:
    assert paths.SYSTEM_MD_PATH.exists(), f"system.md not found at {paths.SYSTEM_MD_PATH!r} — run init first"

    decided, pending = [], []
    for entity_type in _ENTITY_TYPES:
        for item in entities_db.list_entities(entity_type):
            row = {**item, "type": entity_type}
            if item["status"] in ("approved", "finalised"):
                decided.append(row)
            elif item["status"] == "exploring":
                pending.append(row)
    decided.sort(key=lambda r: (r["type"], r["name"]))
    pending.sort(key=lambda r: (r["type"], r["name"]))

    decision_lines = ["", "| # | Type | Name | Status | Selected File | Rationale |", "|---|------|------|--------|--------------|-----------|"]
    for item in decided:
        rationale = (item.get("rationale") or "").replace("|", "\\|")
        decision_lines.append(f"| {item['id']} | {item['type']} | {item['name']} | {item['status']} | {item.get('selected_file') or ''} | {rationale} |")
    decision_lines.append("")

    content = paths.SYSTEM_MD_PATH.read_text(encoding="utf-8")
    assert _DECISIONS_START in content and _DECISIONS_END in content, "DECISIONS markers not found in system.md"
    start = content.index(_DECISIONS_START) + len(_DECISIONS_START)
    end = content.index(_DECISIONS_END)
    content = content[:start] + "\n".join(decision_lines) + content[end:]

    if _PENDING_START in content and _PENDING_END in content:
        pending_lines = ["", "| # | Type | Name | Variants | Hypothesis |", "|---|------|------|----------|------------|"]
        for item in pending:
            hyp = (item.get("hypothesis") or "").replace("|", "\\|")
            pending_lines.append(f"| {item['id']} | {item['type']} | {item['name']} | {len(item['variants'])} | {hyp} |")
        pending_lines.append("")
        ps = content.index(_PENDING_START) + len(_PENDING_START)
        pe = content.index(_PENDING_END)
        content = content[:ps] + "\n".join(pending_lines) + content[pe:]

    paths.SYSTEM_MD_PATH.write_text(content, encoding="utf-8")
    text = f"system.md updated: {paths.SYSTEM_MD_PATH}"
    return {"kind": "message", "text": text, "data": {"path": str(paths.SYSTEM_MD_PATH)}}


def _cmd_context(args: argparse.Namespace) -> dict:
    if args.type is None or args.id is None:
        return _cmd_context_global(args)

    item = _get_item(args.type, args.id)
    if item is None:
        return _not_found(args.type, args.id)

    rules_text = None
    if paths.SYSTEM_MD_PATH.exists():
        content = paths.SYSTEM_MD_PATH.read_text(encoding="utf-8")
        start_marker, end_marker = "<!-- GLOBAL-RULES-START -->", "<!-- GLOBAL-RULES-END -->"
        if start_marker in content and end_marker in content:
            text = content[content.index(start_marker) + len(start_marker):content.index(end_marker)].strip()
            rules_text = text or None

    deltas = deltas_db.list_deltas(args.type, args.id, limit=5)
    result = {"item": item, "entity_type": args.type, "rules_text": rules_text, "deltas": deltas}
    return {"kind": "context", **result, "data": {"item": item, "deltas": deltas}}


def _cmd_context_global(args: argparse.Namespace) -> dict:
    """Project-wide reuse briefing (P10): preferred defaults, existing
    elements/components, open suggestions, rules, recent outcomes — in that
    order, so Claude sees what exists before proposing anything new."""
    global_prefs = prefs_db.list_global_prefs()
    elements = elements_db.list_elements()
    components = entities_db.list_entities("component")
    suggestions = quality_db.list_suggestions("open")
    rules = quality_db.list_rules()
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

    if args.new_screen:
        lines += ["", f"REUSE CANDIDATES for \"{args.new_screen}\":"]
        scored = []
        for c in components:
            haystack = f"{c['name']} {c.get('description') or ''}"
            score = difflib.SequenceMatcher(None, args.new_screen.lower(), haystack.lower()).ratio()
            scored.append((score, c))
        scored.sort(key=lambda t: t[0], reverse=True)
        for score, c in scored[:5]:
            lines.append(f"  {score:.2f}  #{c['id']} {c['name']}")
        if not scored:
            lines.append("  (no components registered yet)")

    lines += ["", f"OPEN SUGGESTIONS ({len(suggestions)})"]
    for s in suggestions:
        lines.append(f"  #{s['id']} {s['kind']}")
    if not suggestions:
        lines.append("  (none)")

    lines += ["", f"RULES ({len(rules)})"]
    for r in rules:
        lines.append(f"  {r['target']} → {r['to_val']}")
    if not rules:
        lines.append("  (none)")

    lines += ["", "RECENT OUTCOMES (last 14 days)"]
    for d in recent_accepted:
        lines.append(f"  accepted  {d['entity_type']} #{d['entity_id']}  {d.get('reason') or d.get('target') or ''}")
    for d in recent_rejected:
        lines.append(f"  rejected  {d['entity_type']} #{d['entity_id']}  {d.get('reason') or d.get('target') or ''}")
    if not recent_accepted and not recent_rejected:
        lines.append("  (none)")

    data = {
        "preferred_defaults": global_prefs, "elements": elements, "components": components,
        "suggestions": suggestions, "rules": rules,
        "recent_outcomes": {"accepted": recent_accepted, "rejected": recent_rejected},
    }
    return {"kind": "lines", "lines": lines, "data": data}


def _cmd_tree(args: argparse.Namespace) -> dict:
    screens = entities_db.list_entities("screen")
    components = entities_db.list_entities("component")
    flows = entities_db.list_entities("flow")
    data = {"screens": screens, "components": components, "flows": flows}
    return {"kind": "tree", "full": getattr(args, "full", False), **data, "data": data}


def _cmd_explain(args: argparse.Namespace) -> dict:
    item = _get_item(args.type, args.id)
    if item is None:
        return _not_found(args.type, args.id)
    deltas = deltas_db.list_deltas(args.type, args.id)
    return {"kind": "explain", "item": item, "entity_type": args.type, "deltas": deltas, "data": {"item": item, "deltas": deltas}}


def _cmd_log(args: argparse.Namespace) -> dict:
    item = _get_item(args.type, args.id)
    if item is None:
        return _not_found(args.type, args.id)

    variant = None
    if args.variant_id is not None:
        variant = next((v for v in item["variants"] if v["id"] == args.variant_id), None)
        if variant is None:
            text = f"Error: variant #{args.variant_id} not found on {args.type} #{args.id}."
            return {"kind": "error", "text": text, "data": {"error": text}}

    delta = deltas_db.add_delta(
        entity_type=args.type, entity_id=args.id, type="other", reason=args.message,
        variant_id=args.variant_id, outcome_type=args.outcome,
    )
    outcome_suffix = f"  outcome: {args.outcome}" if args.outcome else ""
    variant_suffix = f" variant #{args.variant_id}" if args.variant_id is not None else ""
    text = f"Logged on {args.type} #{args.id}{variant_suffix} (delta #{delta['id']}): {args.message}{outcome_suffix}"

    lint_target_file = variant["file"] if variant is not None else item.get("selected_file")
    lines = [text]
    summary = None
    if lint_target_file is not None:
        summary, lint_line = _safe_lint_summary(lint_target_file)
        lines.append(lint_line)
    return {"kind": "lines", "lines": lines, "data": {**delta, "lint": summary}}


def _cmd_serve(args: argparse.Namespace) -> dict:
    import os
    import signal as _signal
    import time as _time

    if getattr(args, "stop", False):
        if not paths.PID_FILE.exists():
            return {"kind": "message", "text": "drift server not running (no PID file).", "data": {"stopped": False}}
        pid = int(paths.PID_FILE.read_text().strip())
        try:
            os.kill(pid, _signal.SIGTERM)
            paths.PID_FILE.unlink(missing_ok=True)
            return {"kind": "message", "text": f"Stopped drift server (PID {pid}).", "data": {"stopped": True}}
        except ProcessLookupError:
            paths.PID_FILE.unlink(missing_ok=True)
            return {"kind": "message", "text": f"Process {pid} not found — PID file removed.", "data": {"stopped": True}}

    if getattr(args, "restart", False) and paths.PID_FILE.exists():
        try:
            pid = int(paths.PID_FILE.read_text().strip())
            os.kill(pid, _signal.SIGTERM)
            max_wait_ticks = 30
            for _ in range(max_wait_ticks):
                _time.sleep(0.1)
                try:
                    os.kill(pid, 0)
                except ProcessLookupError:
                    break
        except (ProcessLookupError, ValueError):
            pass
        paths.PID_FILE.unlink(missing_ok=True)

    if paths.PID_FILE.exists():
        pid = paths.PID_FILE.read_text().strip()
        text = f"drift server already running (PID {pid}). Use --stop to stop it."
        return {"kind": "message", "text": text, "data": {"already_running": True}}

    if getattr(args, "create_db", False) and not paths.DB_PATH.exists():
        init_db()

    server_module = "drift.server.app"
    port = getattr(args, "port", 7842)
    os.environ["DRIFT_PORT"] = str(port)  # plain assignment: setdefault would silently ignore --port
                                            # if DRIFT_PORT happened to already be exported in the shell
    subprocess.run([sys.executable, "-c", f"import os; from drift import paths as p; from pathlib import Path; "
                                            f"p.configure(Path.cwd()); from drift.server.app import serve; "
                                            f"serve('127.0.0.1', int(os.environ.get('DRIFT_PORT', {port})))"])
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


def _cmd_add_variant(args: argparse.Namespace) -> dict:
    if args.from_variant_id is not None:
        source_variant = None
        for entity in entities_db.list_entities(args.type):
            source_variant = next((v for v in entity["variants"] if v["id"] == args.from_variant_id), None)
            if source_variant:
                break
        if source_variant is None:
            text = f"Error: variant #{args.from_variant_id} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}

        source_path = paths.DESIGN_DIR / source_variant["file"]
        if not source_path.exists():
            text = f"Error: source file not found: {source_path}"
            return {"kind": "error", "text": text, "data": {"error": text}}
        new_name = f"{source_path.stem}-{ids.suffix()}{source_path.suffix}"
        _shutil.copy2(source_path, paths.DESIGN_DIR / new_name)

        variant = variants_db.create_variant(
            args.type, args.id, new_name,
            label=getattr(args, "label", None),
            ui_description=getattr(args, "ui_description", None) or source_variant.get("ui_description"),
            notes=getattr(args, "notes", None),
            rationale=getattr(args, "rationale", None) or source_variant.get("rationale"),
        )
        text = f"Created {args.type} variant #{variant['id']}: {variant['file']} (copied from #{args.from_variant_id})"

        from drift.cli.cmd_quality import run_scan
        run_scan()

        return {"kind": "message", "text": text, "data": variant}

    if not args.file:
        text = "Error: provide --file or --from-variant-id."
        return {"kind": "error", "text": text, "data": {"error": text}}

    src = Path(args.file)
    lines = []
    if src.is_absolute() or src.parent != Path("."):
        try:
            file = _copy_source_file(args.file)
        except ValueError as exc:
            return {"kind": "error", "text": f"Error: {exc}", "data": {"error": str(exc)}}
        lines.append(f"Copied {file} into .drift/design/")
    else:
        file = args.file
        if not (paths.DESIGN_DIR / file).exists():
            lines.append("Warning: file not found in .drift/design/ — the server will 404. Copy the file there first.")

    variant = variants_db.create_variant(
        args.type, args.id, file, label=getattr(args, "label", None),
        ui_description=getattr(args, "ui_description", None), notes=getattr(args, "notes", None),
        rationale=getattr(args, "rationale", None),
    )
    lines.append(f"Created {args.type} variant #{variant['id']}: {variant['file']}")

    from drift.cli.cmd_quality import run_scan
    run_scan()

    return {"kind": "lines", "lines": lines, "data": variant}


def _running_server_info() -> dict | None:
    """Return {"pid", "port", "js_nonce", "root"} for a live drift server, else None.

    Reads ~/.drift/server.json, written by server/app.py's serve() — the
    only source of truth for what port/nonce a separately-started server
    actually bound (the CLI's own DRIFT_PORT env var is unrelated to that).

    "root" is the resolved project directory the server was started for
    (added alongside the project-mismatch check below) — a server.json
    written before that change simply has no "root" key; see
    _server_project_status.
    """
    import json
    import os

    if not paths.SERVER_INFO_FILE.exists():
        return None
    try:
        info = json.loads(paths.SERVER_INFO_FILE.read_text())
        os.kill(int(info["pid"]), 0)
    except (ProcessLookupError, ValueError, OSError, KeyError, json.JSONDecodeError):
        return None
    return info


def _running_server_port() -> int | None:
    """Return the drift server's port if a live process is behind server.json, else None.

    Does NOT check which project that server is serving — callers that
    need the server for an action tied to the current project (--route,
    --element/--js/--class, compare) must go through
    _server_project_status/_server_required_error instead, or risk
    silently operating on another project's dashboard/design files.
    """
    info = _running_server_info()
    return int(info["port"]) if info else None


def _current_project_root() -> str:
    """This CLI invocation's project root, resolved the same way
    server/app.py's _write_server_info resolves the root it writes to
    server.json — so the two strings compare equal iff they really are
    the same project, regardless of trailing slashes or how the path was
    typed."""
    return str(paths.DRIFT_DIR.parent.resolve())


def _server_project_status(info: dict | None) -> str:
    """Classify a server.json snapshot against the current project.

    "none"     — no live server at all (info is None).
    "ok"       — live server, started for this exact project.
    "mismatch" — live server, started for a DIFFERENT project.
    "unknown"  — live server, but its server.json predates project
                 tracking (no "root" key) — can't confirm which project
                 it serves, so it must not be trusted either way.
    """
    if info is None:
        return "none"
    root = info.get("root")
    if root is None:
        return "unknown"
    return "ok" if root == _current_project_root() else "mismatch"


def _server_required_error(action_label: str, status: str, info: dict | None) -> dict:
    """Error result for an action that needs the server running for THIS
    project (--route, --element/--js/--class, compare), given a non-"ok"
    _server_project_status. Never call this with status == "ok"."""
    assert status != "ok", "caller must only build an error for a non-ok status"
    assert status in ("none", "mismatch", "unknown"), f"unexpected server project status: {status!r}"

    if status == "none":
        text = f"Error: {action_label} requires the drift server running (`drift serve`)."
    elif status == "mismatch":
        other_root = info["root"]
        text = (
            f"Error: the running drift server is serving {other_root}, not this project "
            f"({_current_project_root()}). Stop it (`drift serve --stop` from {other_root}) "
            f"or run drift from {other_root}."
        )
    else:
        text = (
            f"Error: the running drift server predates project tracking — restart it "
            f"(`drift serve --restart`) before using {action_label}."
        )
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


def _build_capture_url(selected_file: str, port: int | None, js: str | None, classes: list[str],
                        js_nonce: str | None = None, extra_query: list[tuple[str, str]] | None = None) -> tuple[str, list[str]]:
    """Build the URL + extra Chrome args for one capture pass.

    js_nonce must match the running server's per-process nonce (from
    _running_server_info) or the server drops ?js= silently — see
    server/static.py's _build_injection_script.
    """
    from urllib.parse import urlencode

    if port is None:
        return (paths.DESIGN_DIR / selected_file).as_uri(), []

    params = [("class", c) for c in classes] + list(extra_query or [])
    if js:
        params.append(("js", js))
        if js_nonce:
            params.append(("token", js_nonce))
    url = f"http://localhost:{port}/design/{selected_file}" + ("?" + urlencode(params) if params else "")
    return url, ["--virtual-time-budget=5000"]


def _capture_element(selected_file: str, selector: str, viewport_width: int, port: int, js_nonce: str | None, out) -> str | None:
    """Two-pass element capture (P4/D5): measure the bbox, then crop to it.

    Returns an error message string, or None on success (out is written).
    """
    import json
    import time
    import urllib.request

    from drift.capture.bbox import BBox, crop_window_size, layout_pin_script, measure_script, translate_script

    token = ids.token()
    measure_js = layout_pin_script(viewport_width) + measure_script(selector, token, port)
    measure_url, measure_extra = _build_capture_url(selected_file, port, measure_js, [], js_nonce)

    throwaway = paths.SCREENSHOTS_DIR / f"_measure-{token}.png"
    result = run_chrome(measure_url, throwaway, viewport_width, 600, measure_extra)
    throwaway.unlink(missing_ok=True)
    if result.returncode != 0:
        return f"Error: Chrome exited {result.returncode} during measure pass."

    # Give the fetch() in measure_script a moment to land before polling.
    bbox_data = None
    max_poll_attempts = 20
    for _ in range(max_poll_attempts):
        try:
            with urllib.request.urlopen(f"http://localhost:{port}/api/measure/{token}", timeout=1) as resp:
                bbox_data = json.loads(resp.read())
                break
        except Exception:
            time.sleep(0.1)

    if bbox_data is None:
        return f"Error: no bbox measured for selector {selector!r} — element not found?"

    bbox = BBox(bbox_data["x"], bbox_data["y"], bbox_data["width"], bbox_data["height"])
    crop_width, crop_height = crop_window_size(bbox)
    capture_js = layout_pin_script(viewport_width) + translate_script(bbox)
    capture_url, capture_extra = _build_capture_url(selected_file, port, capture_js, [], js_nonce)

    result = run_chrome(capture_url, out, crop_width, crop_height, capture_extra)
    if result.returncode != 0:
        return f"Error: Chrome exited {result.returncode} during capture pass."
    return None


def _cmd_screenshot_route(args: argparse.Namespace, route: str) -> dict:
    """Capture a dashboard route (e.g. "elements") instead of a design file."""
    conflicts = []
    if args.type is not None:
        conflicts.append("--type")
    if args.id is not None:
        conflicts.append("--id")
    if args.variant_id is not None:
        conflicts.append("--variant-id")
    if getattr(args, "element", None):
        conflicts.append("--element")
    if getattr(args, "js", None):
        conflicts.append("--js")
    if getattr(args, "classes", []):
        conflicts.append("--class")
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
    status = _server_project_status(server_info)
    if status != "ok":
        return _server_required_error("--route", status, server_info)
    port = int(server_info["port"])

    if find_chrome() is None:
        text = "Error: Chrome/Chromium not found. Install Google Chrome and retry."
        return {"kind": "error", "text": text, "data": {"error": text}}

    url = _route_url(port, route)
    paths.SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    out = paths.SCREENSHOTS_DIR / f"route-{slug}.png"
    out.unlink(missing_ok=True)  # a stale file from a previous failed run can't fake success

    result = run_chrome(url, out, args.width, args.height, ["--virtual-time-budget=5000"])
    if not out.exists() or result.returncode not in (0, 124):
        text = f"Error: Chrome exited {result.returncode}. {result.stderr[:400] if result.stderr else ''}"
        return {"kind": "error", "text": text, "data": {"error": text}}

    lines = [f"Screenshot saved: {out}"]
    if result.returncode == 124:
        lines.append("warning: Chrome timed out after writing the PNG — a long-lived connection may still be open.")
    data = {"path": str(out), "route": _normalize_route(route), "url": url}
    return {"kind": "lines", "lines": lines, "data": data}


def _cmd_screenshot(args: argparse.Namespace) -> dict:
    route = getattr(args, "route", None)
    if route is not None:
        return _cmd_screenshot_route(args, route)

    variant = None
    entity_type = args.type
    entity_id = args.id

    if args.variant_id is not None:
        # Variant ids are only unique per entity-type table (screen_variants /
        # component_variants / flow_variants each have their own AUTOINCREMENT
        # space), so id 3 in screen_variants can collide with id 3 in
        # component_variants — --type disambiguates when that happens, but
        # isn't required up front: search every type (or just the given one)
        # and only demand --type when more than one type actually matches.
        types = [entity_type] if entity_type else list(_ENTITY_TYPES)
        matches = [
            (t, entity["id"], v)
            for t in types
            for entity in entities_db.list_entities(t)
            for v in entity["variants"]
            if v["id"] == args.variant_id
        ]
        if not matches:
            if entity_type:
                text = f"Error: {entity_type} variant #{args.variant_id} not found."
            else:
                text = f"Error: variant #{args.variant_id} not found."
            return {"kind": "error", "text": text, "data": {"error": text}}
        if len(matches) > 1:
            found_types = [t for t in _ENTITY_TYPES if t in {m[0] for m in matches}]
            text = (
                f"Error: variant #{args.variant_id} exists as {', '.join(found_types)} "
                f"— add --type {'|'.join(found_types)}."
            )
            return {"kind": "error", "text": text, "data": {"error": text, "types": found_types}}
        entity_type, entity_id, variant = matches[0]
        if args.id is not None and args.id != entity_id:
            text = (
                f"Error: --id {args.id} does not match #{entity_id}, the entity that owns "
                f"variant #{args.variant_id} — pass just --variant-id, or an --id that agrees with it."
            )
            return {"kind": "error", "text": text, "data": {"error": text}}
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

    if find_chrome() is None:
        text = "Error: Chrome/Chromium not found. Install Google Chrome and retry."
        return {"kind": "error", "text": text, "data": {"error": text}}

    design_file = paths.DESIGN_DIR / selected_file
    if not design_file.exists():
        text = f"Error: Design file not found: {design_file}"
        return {"kind": "error", "text": text, "data": {"error": text}}

    paths.SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    out = paths.SCREENSHOTS_DIR / f"{entity_type}-{entity_id}-{variant['id'] if variant else 'x'}.png"

    server_info = _running_server_info()
    status = _server_project_status(server_info)
    element_selector = getattr(args, "element", None)
    needs_server = bool(getattr(args, "js", None) or getattr(args, "classes", []) or element_selector)

    if needs_server and status != "ok":
        if status == "none":
            text = "Error: --js / --class / --element require the drift server to be running."
            return {"kind": "error", "text": text, "data": {"error": text}}
        return _server_required_error("--js/--class/--element", status, server_info)

    # Plain capture: a server for a DIFFERENT project (or one whose
    # server.json predates project tracking) is treated the same as "no
    # server for this project" — fall back to file://, rather than risk
    # serving this file through another project's dashboard/design dir.
    port = int(server_info["port"]) if status == "ok" else None
    js_nonce = server_info["js_nonce"] if status == "ok" else None

    if element_selector:
        error = _capture_element(selected_file, element_selector, args.width, port, js_nonce, out)
        if error:
            return {"kind": "error", "text": error, "data": {"error": error}}
    else:
        url, extra_args = _build_capture_url(selected_file, port, getattr(args, "js", None), getattr(args, "classes", []), js_nonce)
        result = run_chrome(url, out, args.width, args.height, extra_args)
        if result.returncode != 0:
            text = f"Error: Chrome exited {result.returncode}. {result.stderr[:400] if result.stderr else ''}"
            return {"kind": "error", "text": text, "data": {"error": text}}

    if not out.exists():
        text = "Error: Screenshot not created — Chrome may have failed silently."
        return {"kind": "error", "text": text, "data": {"error": text}}

    if variant:
        # Bare filename, not the absolute path — matches how /screenshots/<name>
        # (server/app.py) resolves names relative to SCREENSHOTS_DIR, and how
        # the server's own upload path (_upload_screenshot) stores screenshots.
        variants_db.update_variant_screenshot(entity_type, variant["id"], out.name)

    summary, lint_line = _safe_lint_summary(selected_file)
    lines = [f"Screenshot saved: {out}"]
    if port is None:
        lines.append(
            "warning: drift server not running — captured via file://, /drift/elements.css NOT injected, "
            "so drift params are unresolved. Start `drift serve` and recapture."
        )
    lines.append(lint_line)
    return {"kind": "lines", "lines": lines, "data": {"path": str(out), "lint": summary, "elements_css": port is not None}}


def _cmd_compare(args: argparse.Namespace) -> dict:
    server_info = _running_server_info()
    status = _server_project_status(server_info)
    if status != "ok":
        return _server_required_error("compare", status, server_info)
    port = int(server_info["port"])

    try:
        # "type:id" pairs — variant ids are only unique per entity-type table.
        pairs = [item for item in args.variant_ids.split(",") if item.strip()]
        for item in pairs:
            entity_type, _, id_str = item.partition(":")
            if entity_type not in _ENTITY_TYPES or not id_str.isdigit():
                raise ValueError(item)
    except ValueError:
        text = "Error: --variant-ids must be a comma-separated list of type:id pairs, e.g. screen:24,component:5."
        return {"kind": "error", "text": text, "data": {"error": text}}
    if not (1 <= len(pairs) <= 4):
        text = "Error: compare supports 1-4 variant ids."
        return {"kind": "error", "text": text, "data": {"error": text}}

    paths.SCREENSHOTS_DIR.mkdir(parents=True, exist_ok=True)
    slug = "-".join(item.replace(":", "") for item in pairs)
    out = paths.SCREENSHOTS_DIR / f"compare-{slug}-{ids.suffix()}.png"
    url = f"http://localhost:{port}/compare?ids={args.variant_ids}"

    result = run_chrome(url, out, args.width, args.height, ["--virtual-time-budget=5000"])
    if result.returncode != 0:
        text = f"Error: Chrome exited {result.returncode}. {result.stderr[:400] if result.stderr else ''}"
        return {"kind": "error", "text": text, "data": {"error": text}}
    if not out.exists():
        text = "Error: compare screenshot not created — Chrome may have failed silently."
        return {"kind": "error", "text": text, "data": {"error": text}}

    text = f"Compare screenshot saved: {out}"
    return {"kind": "message", "text": text, "data": {"path": str(out)}}


def _cmd_update(_args: argparse.Namespace) -> dict:
    r1 = subprocess.run(f"curl -fsSL {_UPDATE_BASE_URL}/get.sh | bash", shell=True)
    if r1.returncode != 0:
        text = "Error: CLI update failed."
        return {"kind": "error", "text": text, "data": {"error": text}}
    r2 = subprocess.run(f"curl -fsSL {_UPDATE_BASE_URL}/skill-install.sh | bash", shell=True)
    if r2.returncode != 0:
        text = "Error: skill update failed."
        return {"kind": "error", "text": text, "data": {"error": text}}
    return {"kind": "message", "text": "drift updated.", "data": {"updated": True}}


_DISPATCH = {
    "init": _cmd_init, "sync-system": _cmd_sync_system, "serve": _cmd_serve,
    "add-variant": _cmd_add_variant, "screenshot": _cmd_screenshot, "update": _cmd_update,
    "context": _cmd_context, "tree": _cmd_tree, "explain": _cmd_explain, "log": _cmd_log,
    "compare": _cmd_compare,
}


def dispatch_top(args: argparse.Namespace) -> dict:
    if args.group == "start":
        from drift.cli.cmd_start import cmd_start
        return cmd_start(args)
    handler = _DISPATCH.get(args.group)
    if handler is None:
        text = f"Error: Unknown group: {args.group!r}"
        return {"kind": "error", "text": text, "data": {"error": text}}
    return handler(args)
