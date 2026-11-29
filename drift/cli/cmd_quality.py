"""
cli/cmd_quality.py — `drift scan`, `audit`, `lint`, `check`, `rules`,
`suggestions` (P2 scanner orchestration + P8 quality gates).

Scan orchestration lives here (not in analysis/) because it does file I/O
and DB writes; analysis/scan.py stays a pure str -> ScanResult function.
"""

import argparse
import hashlib
from typing import Iterable

from drift import paths
from drift.analysis import contrast as contrast_analysis
from drift.analysis import lint as lint_analysis
from drift.analysis import promote as promote_analysis
from drift.analysis import similarity as similarity_analysis
from drift.analysis.normalize import parse_custom_properties
from drift.analysis.scan import scan_html, shingle, structural_signature
from drift.db import deltas as deltas_db
from drift.db import elements as elements_db
from drift.db import entities as entities_db
from drift.db import prefs as prefs_db
from drift.db import quality as quality_db


def build_quality_parsers(sub) -> None:
    p_scan = sub.add_parser("scan", help="Scan .drift/design/ for data-drift identities and includes")
    p_scan.add_argument("--force", action="store_true", help="Rescan every file, ignoring the mtime/size cache")

    sub.add_parser("audit", help="Find near-duplicate markup across files, suggest extract-component")

    p_lint = sub.add_parser("lint", help="Run lint checks across .drift/design/")
    p_lint.add_argument("--file", default=None, help="Lint one file instead of every file")

    p_check = sub.add_parser("check", help="Quality gates")
    check_sub = p_check.add_subparsers(dest="command", required=True)
    p_contrast = check_sub.add_parser("contrast", help="WCAG contrast over fg/bg-style element params")
    p_contrast.add_argument("--pair", default=None, help="Override param name pair, e.g. text:surface")
    p_impl = check_sub.add_parser("impl", help="Compare linked shipped files against their mock's hash + data-drift keys")

    p_rules = sub.add_parser("rules", help="Promoted design rules")
    rules_sub = p_rules.add_subparsers(dest="command", required=True)
    rules_sub.add_parser("list", help="List promoted rules")
    p_promote = rules_sub.add_parser("promote", help="Promote a suggestion into a rule")
    p_promote.add_argument("--suggestion-id", type=int, required=True, dest="suggestion_id")

    p_sugg = sub.add_parser("suggestions", help="Open suggestions")
    sugg_sub = p_sugg.add_subparsers(dest="command", required=True)
    sugg_sub.add_parser("list", help="List open suggestions")
    p_dismiss = sugg_sub.add_parser("dismiss", help="Dismiss a suggestion (never resurfaces)")
    p_dismiss.add_argument("--id", type=int, required=True)

    p_link = sub.add_parser("link-impl", help="Record a shipped-file link for a screen")
    p_link.add_argument("--id", type=int, required=True, help="Screen id")
    p_link.add_argument("--path", required=True, help="Path to the shipped implementation file")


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


def _cmd_audit(_args: argparse.Namespace) -> dict:
    signatures = quality_db.all_file_signatures()
    pairs = similarity_analysis.near_duplicates(signatures, threshold=0.6)

    created = []
    for pair in pairs:
        fingerprint = "|".join(sorted([pair["file_a"], pair["file_b"]]))
        suggestion = quality_db.add_suggestion("extract-component", fingerprint, pair)
        if suggestion:
            created.append(suggestion)

    recent_deltas = deltas_db.list_deltas_since(days=30)
    candidates = promote_analysis.find_promotion_candidates(recent_deltas)
    for candidate in candidates:
        fingerprint = f"promote-rule|{candidate['target']}|{candidate['to_val']}"
        suggestion = quality_db.add_suggestion("promote-rule", fingerprint, candidate)
        if suggestion:
            created.append(suggestion)

    lines = [f"=== AUDIT: {len(pairs)} near-duplicate pair(s), {len(candidates)} rule candidate(s), {len(created)} new suggestion(s) ==="]
    for pair in pairs:
        lines.append(f"  duplicate: {pair['file_a']}  ~  {pair['file_b']}   score={pair['score']}")
    for candidate in candidates:
        lines.append(f"  rule candidate: {candidate['target']} → {candidate['to_val']}  ({candidate['count']}x across {len(candidate['entities'])} entities)")
    if not pairs and not candidates:
        lines.append("  (none)")
    return {"kind": "lines", "lines": lines, "data": {"pairs": pairs, "rule_candidates": candidates, "created": created}}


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

    A key that DOES appear in this file but has no `elements` row yet (not
    scanned, or scanned but never registered — e.g. a freshly-typed
    data-drift that `drift scan` hasn't run against) ALSO defines nothing:
    generate_elements_css only emits a [data-drift="key"] block for a
    registered element, so a role/global pref would resolve here on paper
    but never actually reach this file's rendered CSS — crediting it would
    be a false "resolved". This exactly mirrors generate_elements_css's own
    gate, not just the file-has-no-elements-at-all case above.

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
        element = elements_db.get_element_by_key(key)
        if element is None:
            result[key] = {}
            continue
        entry: dict[str, tuple[str, str]] = {
            name: (value, _PREF_SOURCE_BY_SCOPE[scope]) for name, (value, scope) in prefs_db.resolve_all(key, role).items()
        }
        entry.update({name: (value, "param") for name, value in element["params"].items()})
        result[key] = entry
    return result


def _defined_params(keys: set[str], keyed_params: dict[str, dict[str, tuple[str, str]]] | None = None) -> set[str]:
    """Bare param names ("radius", not "--radius") that drift defines for
    this file's data-drift keys — the union of params_by_key(keys)'s
    per-key param maps. See params_by_key's docstring for the exact merge
    order and the no-elements-row / safe-charset skip rules.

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
    try:
        text = (paths.DESIGN_DIR / name).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return None
    keys = {e.key for e in scan_html(text).elements}
    keyed_params = params_by_key(keys)
    defined_params = _defined_params(keys, keyed_params)
    return lint_analysis.run_all(text, name, defined_params, keyed_params)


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


def _cmd_check_contrast(args: argparse.Namespace) -> dict:
    pair_names = contrast_analysis.DEFAULT_PAIR_NAMES
    if getattr(args, "pair", None):
        fg, _, bg = args.pair.partition(":")
        pair_names = ((fg, bg),)

    results = []
    for element in elements_db.list_elements():
        for fg_hex, bg_hex in contrast_analysis.find_pairs_in_params(element["params"], pair_names):
            try:
                check = contrast_analysis.check_pair(fg_hex, bg_hex)
            except AssertionError:
                continue
            results.append({"key": element["key"], "fg": fg_hex, "bg": bg_hex, **check})

    failing = [r for r in results if not r["passes"]]
    lines = [f"=== CONTRAST: {len(results)} pair(s) checked, {len(failing)} failing ==="]
    for r in results:
        marker = "OK " if r["passes"] else "FAIL"
        lines.append(f"  [{marker}] {r['key']}  {r['fg']} on {r['bg']}  ratio={r['ratio']} (need {r['threshold']})")
    if not results:
        lines.append("  (no fg/bg-style param pairs found)")
    return {"kind": "lines", "lines": lines, "data": results}


def _cmd_check_impl(_args: argparse.Namespace) -> dict:
    links = quality_db.list_impl_links()
    results = []
    for link in links:
        from pathlib import Path
        shipped_path = Path(link["path"])
        if not shipped_path.exists():
            results.append({**link, "status": "missing"})
            continue
        text = shipped_path.read_text(encoding="utf-8")
        current_hash = _file_hash(text)

        screen = entities_db.get_entity("screen", link["screen_id"])
        mock_keys: set[str] = set()
        shipped_keys = {e.key for e in scan_html(text).elements}
        if screen and screen.get("selected_file"):
            mock_path = paths.DESIGN_DIR / screen["selected_file"]
            if mock_path.exists():
                mock_keys = {e.key for e in scan_html(mock_path.read_text(encoding="utf-8")).elements}

        results.append({
            **link,
            "status": "diverged" if current_hash != link.get("hash") else "in-sync",
            "missing_in_shipped": sorted(mock_keys - shipped_keys),
            "extra_in_shipped": sorted(shipped_keys - mock_keys),
        })

    lines = [f"=== IMPL CHECK: {len(results)} link(s) ==="]
    for r in results:
        lines.append(f"  screen #{r['screen_id']}  {r['path']}  [{r['status']}]")
        if r.get("missing_in_shipped"):
            lines.append(f"      missing in shipped: {', '.join(r['missing_in_shipped'])}")
        if r.get("extra_in_shipped"):
            lines.append(f"      extra in shipped: {', '.join(r['extra_in_shipped'])}")
    if not results:
        lines.append("  (none linked — use `drift link-impl --id N --path <file>`)")
    return {"kind": "lines", "lines": lines, "data": results}


def _cmd_link_impl(args: argparse.Namespace) -> dict:
    from pathlib import Path
    shipped_path = Path(args.path)
    if not shipped_path.exists():
        text = f"Error: file not found: {shipped_path}"
        return {"kind": "error", "text": text, "data": {"error": text}}
    file_hash = _file_hash(shipped_path.read_text(encoding="utf-8"))
    link = quality_db.link_impl(args.id, args.path, file_hash)
    text = f"Linked screen #{args.id} to {args.path}"
    return {"kind": "message", "text": text, "data": link}


def _cmd_rules_list(_args: argparse.Namespace) -> dict:
    rules = quality_db.list_rules()
    lines = [f"=== RULES ({len(rules)}) ==="]
    for r in rules:
        lines.append(f"  #{r['id']}  {r['target']} → {r['to_val']}  {r.get('description') or ''}")
    if not rules:
        lines.append("  (none)")
    return {"kind": "lines", "lines": lines, "data": rules}


def _cmd_rules_promote(args: argparse.Namespace) -> dict:
    suggestions = quality_db.list_suggestions("open")
    suggestion = next((s for s in suggestions if s["id"] == args.suggestion_id), None)
    if suggestion is None:
        text = f"Error: open suggestion #{args.suggestion_id} not found."
        return {"kind": "error", "text": text, "data": {"error": text}}
    payload = suggestion["payload"]
    rule = quality_db.add_rule(
        target=payload.get("target", suggestion["kind"]), to_val=payload.get("to_val", ""),
        description=f"Promoted from suggestion #{suggestion['id']}", source_suggestion_id=suggestion["id"],
    )
    quality_db.dismiss_suggestion(suggestion["id"])
    text = f"Promoted suggestion #{suggestion['id']} to rule #{rule['id']}"
    return {"kind": "message", "text": text, "data": rule}


def _cmd_suggestions_list(_args: argparse.Namespace) -> dict:
    items = quality_db.list_suggestions("open")
    lines = [f"=== SUGGESTIONS ({len(items)}) ==="]
    for s in items:
        lines.append(f"  #{s['id']}  {s['kind']}  {s['payload']}")
    if not items:
        lines.append("  (none)")
    return {"kind": "lines", "lines": lines, "data": items}


def _cmd_suggestions_dismiss(args: argparse.Namespace) -> dict:
    dismissed = quality_db.dismiss_suggestion(args.id)
    if not dismissed:
        text = f"Error: open suggestion #{args.id} not found."
        return {"kind": "error", "text": text, "data": {"error": text}}
    return {"kind": "message", "text": f"Suggestion #{args.id} dismissed.", "data": {"dismissed": True}}


def dispatch_quality(args: argparse.Namespace) -> dict:
    if args.group == "scan":
        return _cmd_scan(args)
    if args.group == "audit":
        return _cmd_audit(args)
    if args.group == "lint":
        return _cmd_lint(args)
    if args.group == "link-impl":
        return _cmd_link_impl(args)
    if args.group == "check":
        return _cmd_check_contrast(args) if args.command == "contrast" else _cmd_check_impl(args)
    if args.group == "rules":
        return _cmd_rules_list(args) if args.command == "list" else _cmd_rules_promote(args)
    if args.group == "suggestions":
        return _cmd_suggestions_list(args) if args.command == "list" else _cmd_suggestions_dismiss(args)
    text = f"Error: Unknown group: {args.group!r}"
    return {"kind": "error", "text": text, "data": {"error": text}}
