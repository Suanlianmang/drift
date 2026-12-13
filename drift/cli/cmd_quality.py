"""
cli/cmd_quality.py — `drift scan` and `drift lint` (incl. `lint --resolve`).

Scan orchestration lives here (not in analysis/) because it does file I/O
and DB writes; analysis/scan.py stays a pure str -> ScanResult function.
"""

from typing import Iterable

import typer

from drift import paths
from drift.analysis import lint as lint_analysis
from drift.analysis import var_scope
from drift.analysis.scan import scan_html
from drift.capture import browser
from drift.cli import resolve_view
from drift.cli.common import command, error, message, root
from drift.db import elements as elements_db
from drift.db import entities as entities_db
from drift.db import prefs as prefs_db
from drift.db import quality as quality_db


def _all_variant_hosts() -> list[tuple[str, int, str]]:
    """Return (host_type, host_id, file) for every variant across all entity types."""
    hosts = []
    for entity_type in entities_db.VARIANT_TYPES:
        for entity in entities_db.list_entities(entity_type):
            for variant in entity["variants"]:
                hosts.append((entity_type, entity["id"], variant["file"]))
    return hosts


def run_scan(force: bool = False) -> dict:
    """Scan every HTML file in .drift/design/, updating elements, usage and the scan cache.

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
        unchanged = cached and cached["mtime"] == stat.st_mtime and cached["size"] == stat.st_size
        # An unchanged file is scanned again when its hosts changed (it became a variant after its
        # last scan, or its variant moved or went): its usage rows name the hosts of that scan. A
        # variant file without any element never records a host, so it is scanned every time.
        hosts_now = set(hosts_by_file.get(path.name, []))
        if not force and unchanged and elements_db.usage_hosts_for_file(path.name) == hosts_now:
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
            for host_type, host_id in hosts_for_file:
                element_hosts.setdefault(element["key"], []).append((host_type, host_id, path.name))

        if element_hosts:
            elements_db.rebuild_usage(element_hosts)

        for host_type, host_id in hosts_for_file:
            if host_type == "screen":
                for include_file in result.includes:
                    _rebuild_scanned_component_usage(include_file, host_id, path.name)

        quality_db.upsert_file_signature(path.name, stat.st_mtime, stat.st_size)
        scanned_count += 1

    return {"scanned": scanned_count, "skipped": skipped_count, "elements_seen": len(elements_seen)}


def _rebuild_scanned_component_usage(include_file: str, screen_id: int, screen_file: str) -> None:
    """If an include filename matches a registered component's variant file, record scanned usage."""
    matches = [
        component["id"] for component in entities_db.list_entities("component")
        if any(v["file"] == include_file for v in component["variants"])
    ]
    if matches:
        entities_db.add_scanned_component_usage(matches, screen_id, screen_file)


@command(root, "scan", help="Scan .drift/design/ for data-drift identities and includes")
def scan(force: bool = typer.Option(False, "--force", help="Rescan every file, ignoring the mtime/size cache")) -> dict:
    summary = run_scan(force=force)
    text = f"Scanned {summary['scanned']} file(s), skipped {summary['skipped']} (cached), {summary['elements_seen']} element identities touched."
    return message(text, summary)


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


def scope_report(text: str, path) -> var_scope.ScopeReport:
    """var_scope.analyze for a design file, with the browser's view of the page at `path` when it loads."""
    selectors, live = var_scope.browser_selectors(text), None
    if selectors is not None:
        try:
            live = browser.var_targets(path.resolve().as_uri(), selectors)
        except browser.BrowserError:
            live = None
    return var_scope.analyze(text, live)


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
    return lint_analysis.run_all(text, name, scope_report(text, path), defined_params, keyed_params)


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


def resolve_file(file_name: str, line: int | None, var: str | None, unresolved: bool) -> dict:
    """The `lint --resolve` report for one design file (lines + JSON data)."""
    path = paths.DESIGN_DIR / file_name
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return error(f"Error: not found or unreadable in .drift/design/: {file_name}")

    report = scope_report(text, path)
    scan_keys = [element.key for element in scan_html(text).elements]
    keyed_params = params_by_key(resolve_view.ordered_key_union(report, scan_keys))

    uses = list(report.uses)
    if line is not None:
        uses = [use for use in uses if use.line == line]
    if var:
        wanted_name = var[2:] if var.startswith("--") else var
        uses = [use for use in uses if use.name[2:] == wanted_name]

    # VarScope/Target are NamedTuples of only hashable fields, so `use` itself
    # is a safe, collision-free dict key here (no need for id()).
    statuses = {use: var_scope.use_status(use, keyed_params) for use in uses}
    if unresolved:
        uses = [use for use in uses if statuses[use] != "resolved"]

    counts = {"total": len(uses), "resolved": 0, "unresolved": 0, "partial": 0, "unknown": 0}
    for use in uses:
        counts[statuses[use]] += 1

    out = [
        f"=== RESOLVE {file_name}: {counts['total']} var() use(s) — {counts['resolved']} resolved, "
        f"{counts['unresolved']} unresolved, {counts['partial']} partial, {counts['unknown']} unknown ==="
    ]
    uses_json = []
    for use in uses:
        out.extend(resolve_view.format_resolve_use(use, keyed_params, report))
        uses_json.append(resolve_view.use_to_json(use, keyed_params, report, statuses[use]))
    if not uses:
        out.append("  (none)")

    data = {"file": file_name, "summary": counts, "uses": uses_json}
    return {"kind": "lines", "lines": out, "data": data}


@command(root, "lint", help="Run lint checks across .drift/design/")
def lint(
    file_arg: str | None = typer.Option(None, "--file", help="Lint one file instead of every file"),
    resolve: bool = typer.Option(False, "--resolve", help="Instead of linting, show what each var() in --file resolves to"),
    line: int | None = typer.Option(None, "--line", help="With --resolve: only var() uses on this line"),
    var: str | None = typer.Option(None, "--var", help='With --resolve: only this param, e.g. "radius" or "--radius"'),
    unresolved: bool = typer.Option(False, "--unresolved", help="With --resolve: only uses whose status isn't fully resolved"),
) -> dict:
    if resolve:
        if not file_arg:
            return error("--resolve requires --file.")
        return resolve_file(file_arg, line, var, unresolved)
    if line is not None or var is not None or unresolved:
        return error("--line, --var and --unresolved only apply with --resolve.")

    skipped: list[str] = []

    if file_arg:
        if not (paths.DESIGN_DIR / file_arg).is_file():
            text = f"Error: not found or unreadable in .drift/design/: {file_arg}"
            return error(text)
        issues = lint_file(file_arg)
        if issues is None:
            text = f"Error: not found or unreadable in .drift/design/: {file_arg}"
            return error(text)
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
        lines.append("  tip: `drift lint --resolve --file <f> --unresolved` shows which data-drift key each var() resolves against")
    data = {
        "issues": [{"check": i.check, "file": i.file, "message": i.message, "severity": i.severity} for i in all_issues],
        "skipped": skipped,
    }
    return {"kind": "lines", "lines": lines, "data": data}
