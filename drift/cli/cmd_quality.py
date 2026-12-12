"""
cli/cmd_quality.py — `drift scan` and `drift lint`.

Scan orchestration lives here (not in analysis/) because it does file I/O
and DB writes; analysis/scan.py stays a pure str -> ScanResult function.
"""

import argparse
import hashlib
from typing import Iterable

from drift import paths
from drift.analysis import lint as lint_analysis
from drift.analysis.normalize import parse_custom_properties
from drift.analysis.scan import scan_html, shingle, structural_signature
from drift.db import elements as elements_db
from drift.db import entities as entities_db
from drift.db import prefs as prefs_db
from drift.db import quality as quality_db


def build_quality_parsers(sub) -> None:
    p_scan = sub.add_parser("scan", help="Scan .drift/design/ for data-drift identities and includes")
    p_scan.add_argument("--force", action="store_true", help="Rescan every file, ignoring the mtime/size cache")

    p_lint = sub.add_parser("lint", help="Run lint checks across .drift/design/")
    p_lint.add_argument("--file", default=None, help="Lint one file instead of every file")


def _file_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _all_variant_hosts() -> list[tuple[str, int, str]]:
    """Return (host_type, host_id, file) for every variant across all entity types."""
    hosts = []
    for entity_type in ("screen", "component", "flow"):
        for entity in entities_db.list_entities(entity_type):
            for variant in entity["variants"]:
                hosts.append((entity_type, entity["id"], variant["file"]))
    return hosts


def run_scan(force: bool = False) -> dict:
    """Scan every HTML file in .drift/design/, updating elements + usage + signatures.

    Returns a summary dict: {"scanned": n, "skipped": n, "elements_seen": n}.
    """
    if not paths.DESIGN_DIR.is_dir():
        return {"scanned": 0, "skipped": 0, "elements_seen": 0}

    hosts_by_file: dict[str, list[tuple[str, int]]] = {}
    for host_type, host_id, file in _all_variant_hosts():
        hosts_by_file.setdefault(file, []).append((host_type, host_id))

    scanned_count = 0
    skipped_count = 0
    elements_seen: set[str] = set()

    html_files = sorted(p for p in paths.DESIGN_DIR.iterdir() if p.is_file() and p.suffix.lower() == ".html")
    for path in html_files:
        stat = path.stat()
        cached = quality_db.get_file_signature(path.name)
        if not force and cached and cached["mtime"] == stat.st_mtime and cached["size"] == stat.st_size:
            skipped_count += 1
            continue

        text = path.read_text(encoding="utf-8")
        result = scan_html(text)
        elements_db.clear_usage_for_file(path.name)
        entities_db.clear_scanned_usage_for_file(path.name)

        element_hosts: dict[str, list[tuple[str, int, str]]] = {}
        hosts_for_file = hosts_by_file.get(path.name, [])

        for occurrence in result.elements:
            try:
                element = elements_db.get_or_create_element(occurrence.role, occurrence.variant, origin="scanned")
            except ValueError:
                # data-drift="role/variant" with a role or variant outside the
                # safe key charset (db/elements.py's _make_key) — skip this
                # occurrence rather than aborting the whole scan.
                continue
            elements_seen.add(element["key"])
            if occurrence.has_inline_override and occurrence.inline_style:
                overrides = parse_custom_properties(occurrence.inline_style)
                if overrides:
                    elements_db.replace_scanned_params(element["id"], overrides)
            for host_type, host_id in hosts_for_file:
                element_hosts.setdefault(element["key"], []).append((host_type, host_id, path.name))

        if element_hosts:
            elements_db.rebuild_usage(element_hosts)

        for host_type, host_id in hosts_for_file:
            if host_type == "screen":
                for include_file in result.includes:
                    _rebuild_scanned_component_usage(include_file, host_id, path.name)

        signature = structural_signature(result)
        shingles = sorted(shingle(result.text_tokens))
        quality_db.upsert_file_signature(path.name, stat.st_mtime, stat.st_size, signature, shingles)
        scanned_count += 1

    return {"scanned": scanned_count, "skipped": skipped_count, "elements_seen": len(elements_seen)}


def _rebuild_scanned_component_usage(include_file: str, screen_id: int, screen_file: str) -> None:
    """If an include filename matches a registered component's variant file, record scanned usage."""
    from drift.db import get_db

    matches = [
        component for component in entities_db.list_entities("component")
        if any(v["file"] == include_file for v in component["variants"])
    ]
    if not matches:
        return

    conn = get_db(None)
    for component in matches:
        conn.execute(
            "INSERT OR IGNORE INTO component_usage (component_id, screen_id, origin, variant_id, file) "
            "VALUES (?, ?, 'scanned', NULL, ?)",
            (component["id"], screen_id, screen_file),
        )
    conn.commit()
    conn.close()


def _cmd_scan(args: argparse.Namespace) -> dict:
    summary = run_scan(force=getattr(args, "force", False))
    text = f"Scanned {summary['scanned']} file(s), skipped {summary['skipped']} (cached), {summary['elements_seen']} element identities touched."
    return {"kind": "message", "text": text, "data": summary}


_PREF_SOURCE_BY_SCOPE = {"element": "element-pref", "role": "role-pref", "global": "global-pref"}


def params_by_key(keys: Iterable[str]) -> dict[str, dict[str, tuple[str, str]]]:
    """Per data-drift key: every bare param name resolvable for it, mapped to
    (value, source). Mirrors generate_elements_css's merge order (server/
    api.py) — live element params (source "param") win over the resolved
    role/global preference cascade — so var_scope.resolve's answer matches
    what elements.css would actually emit for this key.

    Keys with no data-drift elements at all define nothing — global prefs
    never reach a file without at least one data-drift element
    (generate_elements_css only emits scoped [data-drift="key"] blocks).

    A key with no `elements` row yet still gets its role/global prefs:
    resolve_all queries param_prefs directly, and drift scan (run on server
    start and after add-variant) registers every data-drift key it finds, so
    the row is expected to exist by the time elements.css is served.

    A key outside elements.py's safe charset (`_make_key`) is skipped
    entirely: run_scan never registers it and elements.css never emits a
    block for it, so counting its role/global prefs as "defined" here would
    be a false negative — the param really is unregistered for this file.
    """
    result: dict[str, dict[str, tuple[str, str]]] = {}
    for key in keys:
        role, _, variant = key.partition("/")
        try:
            elements_db._make_key(role, variant)
        except ValueError:
            continue
        entry: dict[str, tuple[str, str]] = {
            name: (value, _PREF_SOURCE_BY_SCOPE[scope]) for name, (value, scope) in prefs_db.resolve_all(key, role).items()
        }
        element = elements_db.get_element_by_key(key)
        if element is not None:
            entry.update({name: (value, "param") for name, value in element["params"].items()})
        result[key] = entry
    return result


def _defined_params(keys: set[str], keyed_params: dict[str, dict[str, tuple[str, str]]] | None = None) -> set[str]:
    """Bare param names ("radius", not "--radius") that drift defines for
    this file's data-drift keys — the union of params_by_key(keys)'s
    per-key param maps. See params_by_key's docstring for the exact merge
    order and the safe-charset skip rule.

    `keyed_params` lets a caller that already called params_by_key(keys)
    (lint_file does, for run_all's second argument) pass that result
    straight in instead of this function re-querying the DB a second time
    for the same keys.
    """
    entries = keyed_params if keyed_params is not None else params_by_key(keys)
    names: set[str] = set()
    for entry in entries.values():
        names |= entry.keys()
    return names


def lint_file(name: str) -> list[lint_analysis.LintIssue] | None:
    """Lint one file in DESIGN_DIR. None if missing/unreadable (OSError, UnicodeDecodeError).

    Beyond that file-read failure, this now also touches the DB (via
    params_by_key) to resolve params for the unregistered-param and
    var-fallback checks, so a DB error (e.g. sqlite3.OperationalError) can
    still propagate.
    """
    path = paths.DESIGN_DIR / name
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    keys = {e.key for e in scan_html(text).elements}
    keyed_params = params_by_key(keys)
    defined_params = _defined_params(keys, keyed_params)
    return lint_analysis.run_all(text, name, defined_params, keyed_params, url=path.resolve().as_uri())


def lint_summary(name: str) -> dict | None:
    """{"file": name, "total": n, "by_check": {check: count}} or None if the file can't be linted.

    by_check ordered by count desc, then check name asc.
    """
    issues = lint_file(name)
    if issues is None:
        return None
    counts: dict[str, int] = {}
    for issue in issues:
        counts[issue.check] = counts.get(issue.check, 0) + 1
    by_check = dict(sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))
    return {"file": name, "total": len(issues), "by_check": by_check}


def lint_summary_line(summary: dict) -> str:
    if summary["total"] == 0:
        return f"lint: clean ({summary['file']})"
    breakdown = ", ".join(f"{check} ×{count}" for check, count in summary["by_check"].items())
    return f"lint: {summary['total']} issue(s) in {summary['file']} — {breakdown} → run `drift lint --file {summary['file']}`"


def _cmd_lint(args: argparse.Namespace) -> dict:
    file_arg = getattr(args, "file", None)
    skipped: list[str] = []

    if file_arg:
        if not (paths.DESIGN_DIR / file_arg).is_file():
            text = f"Error: not found or unreadable in .drift/design/: {file_arg}"
            return {"kind": "error", "text": text, "data": {"error": text}}
        issues = lint_file(file_arg)
        if issues is None:
            text = f"Error: not found or unreadable in .drift/design/: {file_arg}"
            return {"kind": "error", "text": text, "data": {"error": text}}
        all_issues = list(issues)
    else:
        names = sorted(
            p.name for p in paths.DESIGN_DIR.iterdir() if p.is_file() and p.suffix.lower() == ".html"
        ) if paths.DESIGN_DIR.is_dir() else []
        all_issues = []
        for name in names:
            issues = lint_file(name)
            if issues is None:
                skipped.append(name)
                continue
            all_issues.extend(issues)

    lines = [f"=== LINT: {len(all_issues)} issue(s) ==="]
    for issue in all_issues:
        lines.append(f"  [{issue.severity}] {issue.check}  {issue.file}  {issue.message}")
    for name in skipped:
        lines.append(f"  skipped (unreadable): {name}")
    if not all_issues and not skipped:
        lines.append("  (none)")
    if any(issue.check in ("var-fallback", "unregistered-param") for issue in all_issues):
        lines.append("  tip: `drift elements resolve --file <f> --unresolved` shows which data-drift key each var() resolves against")
    data = {
        "issues": [{"check": i.check, "file": i.file, "message": i.message, "severity": i.severity} for i in all_issues],
        "skipped": skipped,
    }
    return {"kind": "lines", "lines": lines, "data": data}


def dispatch_quality(args: argparse.Namespace) -> dict:
    if args.group == "scan":
        return _cmd_scan(args)
    if args.group == "lint":
        return _cmd_lint(args)
    text = f"Error: Unknown group: {args.group!r}"
    return {"kind": "error", "text": text, "data": {"error": text}}
