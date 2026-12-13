"""
cli/render.py — the ONLY place CLI output is printed.

Every command function returns a result dict: {"kind": ..., "data": ...,
plus kind-specific fields used only for human formatting}. render() prints
JSON (from "data") or the human text. Text goes through Rich: headers,
errors and warnings are styled on a terminal, plain when piped; never
wrapped, never read as markup.
"""

import json
import sys
from datetime import datetime

from rich.console import Console
from rich.text import Text

from drift import clock
from drift.db.deltas import BOARD_DELTA_TYPES

_STYLES = (
    ("Error:", "bold red"),
    ("===", "bold"),
    ("Warning:", "yellow"),
    ("warning:", "yellow"),
    ("  [warn]", "yellow"),
    ("lint: clean", "green"),
    ("lint:", "yellow"),
)


def _console(out) -> Console:
    return Console(file=out, highlight=False, markup=False, emoji=False, soft_wrap=True)


def _style(line: str, kind: str) -> str | None:
    if kind == "error":
        return "red"
    return next((style for prefix, style in _STYLES if line.startswith(prefix)), None)


def render(result: dict, json_mode: bool, out=None) -> None:
    assert "kind" in result, f"result missing 'kind': {result!r}"
    assert "data" in result, f"result missing 'data': {result!r}"
    out = out or sys.stdout

    if json_mode:
        print(json.dumps(result["data"]), file=out)
        return

    console = _console(out)
    if result.get("upgrade_line"):
        console.print(Text(result["upgrade_line"], style="dim"))

    formatter = _FORMATTERS.get(result["kind"], _format_message)
    for line in formatter(result):
        console.print(Text(line, style=_style(line, result["kind"]) or ""))


def _format_message(result: dict) -> list[str]:
    return [result.get("text", "")]


def _selected_marker(variant: dict, selected_file: str | None) -> str:
    return "●" if variant["file"] == selected_file else " "


def _format_variant_line(variant: dict, selected_file: str | None, indent: str = "      ") -> str:
    marker = _selected_marker(variant, selected_file)
    label = f" — {variant['label']}" if variant.get("label") else ""
    return f"{indent}{marker} {variant['file']}{label}"


def _flow_graph_lines(item: dict, indent: str = "  ") -> list[str]:
    """A flow's steps (in order, with ids), its arrows per screen type (the /screen/<id> links in
    the step files, with the link text as label) and the links to screens outside the flow."""
    steps = {s["id"]: s for s in item.get("steps", [])}
    if not steps:
        return [f"{indent}Steps: (none) — add with `drift flows add-step --id {item['id']} --screen N`"]
    lanes = {t["type_id"]: t["name"] for t in item.get("lanes", [])}
    out = [f"{indent}Steps:"]
    for n, s in enumerate(item["steps"], start=1):
        out.append(f"{indent}  {n:>2}. step #{s['id']}  {s['name']} (screen #{s['screen_id']})")
    out.append(f"{indent}Arrows (links in the files):" if item.get("edges") else f"{indent}Arrows: (none)")
    for type_id, name in lanes.items():
        for e in (e for e in item.get("edges", []) if e["type_id"] == type_id):
            a, b = steps[e["from_step"]], steps[e["to_step"]]
            label = f'  "{e["label"]}"' if e.get("label") else ""
            out.append(f"{indent}  [{name}] #{a['id']} {a['name']} → #{b['id']} {b['name']}{label}")
    off_flow = item.get("off_flow", [])
    if off_flow:
        out.append(f"{indent}Links off the flow:")
        for x in off_flow:
            a = steps[x["step_id"]]
            out.append(f"{indent}  [{lanes.get(x['type_id'], x['type_id'])}] #{a['id']} {a['name']} → "
                       f"screen #{x['screen_id']} {x['name'] or '(missing)'}")
    return out


def _format_flow_graph(result: dict) -> list[str]:
    return [result["text"], *_flow_graph_lines(result["item"])]


def _open_rows(item: dict) -> list[dict]:
    return [c for c in item.get("conditions") or [] if c["status"] == "open"]


def _open_conditions(item: dict) -> str | None:
    """"#7 desktop only; #8 mobile TBD" over the open conditions of an entity; None when none are open."""
    open_rows = _open_rows(item)
    return "; ".join(f"#{c['id']} {c['text']}" for c in open_rows) or None


def _format_entity_summary(item: dict, entity_type: str) -> list[str]:
    lines = []
    lines.append(f"  #{item['id']} [{entity_type}] {item['name']} ({item['status']})")
    open_text = _open_conditions(item)
    if open_text:
        lines.append(f"      Open conditions: {open_text}")
    if entity_type == "component":
        used_in = item.get("used_in", [])
        if len(used_in) >= 2:
            names = ", ".join(s["name"] for s in used_in)
            lines.append(f"      Used in: {names}")
        elif used_in:
            names = ", ".join(s["name"] for s in used_in)
            lines.append(f"      Used in: {names}")
            lines.append("      ⚠ speculative — not confirmed in 2+ screens")
        else:
            lines.append("      ⚠ speculative — not confirmed in 2+ screens")
    if entity_type == "flow":
        steps = item.get("steps", [])
        lines.append(f"      Steps: {' · '.join(s['name'] for s in steps)}" if steps else "      Steps: (none)")
    for variant in item.get("variants", []):
        lines.append(_format_variant_line(variant, item.get("selected_file")))
    return lines


def _render_screen_line(screen: dict, indent: int, full: bool) -> list[str]:
    prefix, sub = "  " * indent, "  " * (indent + 1)
    variants = screen.get("variants", [])
    file_str = f"  ● {screen['selected_file']}" if screen.get("selected_file") else ""
    var_str = f"  ({len(variants)} variant{'s' if len(variants) != 1 else ''})" if variants else ""
    lines = [f"{prefix}#{screen['id']}  [{screen['status']}]  {screen['name']}{file_str}{var_str}"]
    if screen.get("hypothesis"):
        lines.append(f"{sub}Hypothesis: {screen['hypothesis']}")
    if screen.get("context"):
        lines.append(f"{sub}Context: {screen['context']}")
    open_text = _open_conditions(screen)
    if open_text:
        lines.append(f"{sub}Open conditions: {open_text}")
    if screen.get("needs_review"):
        lines.append(f"{sub}needs-review")
    if full:
        lines += _full_lines(screen, sub)
    return lines


# The board's own delta types carry their outcome in the row itself, so they never count as open questions.
_VERDICT_WORD = {"accepted": "kept", "revised": "revised", "rejected": "dropped"}


def _verdict_text(verdict: dict, joiner: str = ": ") -> str:
    """`kept: "note"` / `revised` / `dropped` for a variant's verdict dict or a verdict delta."""
    word = _VERDICT_WORD.get(verdict.get("outcome_type"), "?")
    return f'{word}{joiner}"{verdict["reason"]}"' if verdict.get("reason") else word


def _board_delta_text(d: dict) -> str:
    """One readable line body for a board delta: `v2: kept — "note"`, `v2`, `exploring → approved`."""
    kind, target = d["type"], d.get("target") or ""
    if kind == "verdict":
        return f"{target}: {_verdict_text(d, ' — ')}"
    if kind == "chosen":
        return target
    if kind == "status":
        text = f"{d.get('from_val')} → {d.get('to_val')}"
        return f'{text} — "{d["reason"]}"' if d.get("reason") else text
    return d.get("to_val") or ""


def _delta_summary(d: dict) -> str:
    """`date  type  what` for a delta; a board delta's what already includes its reason and outcome."""
    if d["type"] in BOARD_DELTA_TYPES:
        what = _board_delta_text(d)
    else:
        change = f"{d.get('from_val') or ''!r} → {d.get('to_val') or ''!r}" if (d.get("from_val") or d.get("to_val")) else ""
        what = f"{d.get('target') or ''}: {change}" if change else (d.get("target") or "")
    return "  ".join(x for x in ((d.get("created_at") or "")[:10], d["type"], what) if x)


def _change_line(d: dict) -> str:
    head = _delta_summary(d)
    if d["type"] in BOARD_DELTA_TYPES:
        return head
    reason = f" — {d['reason']}" if d.get("reason") else ""
    outcome = f" [{d['outcome_type']}]" if d.get("outcome_type") else ""
    return f"{head}{reason}{outcome}"


def _full_lines(item: dict, sub: str, variants: bool = True) -> list[str]:
    """`tree --full` extras for one item: rationale, every variant, the last 3 changes."""
    lines = [f"{sub}Rationale: {item['rationale']}"] if item.get("rationale") else []
    if variants:
        lines += [_format_variant_line(v, item.get("selected_file"), sub) for v in item.get("variants", [])]
    changes = item.get("recent_changes") or []
    if changes:
        lines.append(f"{sub}Last changes:")
        lines += [f"{sub}  {_change_line(d)}" for d in changes]
    return lines


def _format_tree(result: dict) -> list[str]:
    lines = ["=== PROJECT TREE ==="]
    full = result["full"]

    screens = result["screens"]

    lines.append("")
    lines.append(f"SCREENS ({len(screens)})")
    if screens:
        for screen in screens:
            lines += _render_screen_line(screen, 1, full)
    else:
        lines.append("  (none)")

    lines.append("")
    lines.append(f"COMPONENTS ({len(result['components'])})")
    if result["components"]:
        for c in result["components"]:
            lines += [f"  {l}" for l in _format_entity_summary(c, "component")]
            if full:  # the summary already lists the variants
                lines += _full_lines(c, "        ", variants=False)
    else:
        lines.append("  (none)")

    lines.append("")
    lines.append(f"FLOWS ({len(result['flows'])})")
    if result["flows"]:
        for f in result["flows"]:
            lines += [f"  {l}" for l in _format_entity_summary(f, "flow")]
            if full:
                lines += _full_lines(f, "        ", variants=False)
    else:
        lines.append("  (none)")
    return lines


def _coverage_line(lanes: list[dict] | None) -> str | None:
    """`coverage: desktop ✓, phone missing, tablet N/A` for a screen; None for other entities."""
    if not lanes:
        return None
    parts = []
    for lane in lanes:
        state = "✓" if lane["variant_ids"] else "N/A" if lane["na"] else "missing"
        parts.append(f"{lane['name']} {state}")
    return "coverage: " + ", ".join(parts)


def _since_lines(since: dict | None, show_entity: bool) -> list[str]:
    """The "since last context" block; empty on a first read (since is None)."""
    if since is None:
        return []
    board, added = since["board"], since["variants_added"]
    files, edits = since["files_edited"], since["element_edits"]
    noted, resolved = since["notes_added"], since["notes_resolved"]
    if not (board or added or files or edits or noted or resolved):
        return ["Since last context: no changes."]

    lines = [f"SINCE LAST CONTEXT ({clock.ago(since['last_read_at'])}):"]
    for d in board:
        where = f"{d['entity_type']} #{d['entity_id']} {d['entity_name']}  " if show_entity else ""
        lines.append(f"  board    {where}{d['type']}  {_board_delta_text(d)}")
    for v in added:
        label = f"  [{v['label']}]" if v.get("label") else ""
        where = f"{v['entity_type']} #{v['entity_id']}  " if show_entity else ""
        lines.append(f"  added    {where}#{v['id']} {v['file']}{label}")
    for f in files:
        label = f"  [{f['label']}]" if f.get("label") else ""
        lines.append(f"  {f['file']} edited outside drift{label}")
    for e in edits:
        lines.append(f"  element  {e['key']}  {e['name']} set to {e['value']}")
    for kind, group in (("note", noted), ("resolved", resolved)):
        for n in group:
            where = f"{n['entity_type']} #{n['entity_id']} {n['entity_name']}  " if show_entity else ""
            tag = f" [{n['variant_label']}]" if n.get("variant_label") else ""
            lines.append(f"  {kind}  {where}n#{n['id']}{tag}: {n['body']}")
    return lines


def _note_date(created_at: str) -> str:
    """`Dec 12` for a stored "YYYY-MM-DD ..." timestamp."""
    return datetime.strptime(created_at[:10], "%Y-%m-%d").strftime("%b %d")


def _notes_lines(notes: list[dict]) -> list[str]:
    """OPEN NOTES (unresolved) and HANDOFF (every handoff note) blocks for one entity's notes."""
    lines = []
    open_notes = [n for n in notes if n["resolved_at"] is None]
    if open_notes:
        lines += ["", f"OPEN NOTES ({len(open_notes)}):"]
        for n in open_notes:
            tag = f"  [{n['variant_label']}]" if n.get("variant_label") else ""
            lines.append(f"  n#{n['id']}  {n['kind']}{tag}  {n['author']}  — {n['body']}  ({_note_date(n['created_at'])})")
    handoff = [n for n in notes if n["kind"] == "handoff"]
    if handoff:
        lines += ["", "HANDOFF:"]
        for n in handoff:
            mark = "✓ " if n["resolved_at"] is not None else ""
            lines.append(f"  n#{n['id']}  {mark}{n['body']}")
    return lines


def _format_context_global(result: dict) -> list[str]:
    block = _since_lines(result["since"], show_entity=True)
    head, rest = result["lines"][:1], result["lines"][1:]
    return head + (["", *block] if block else []) + rest


def _format_context(result: dict) -> list[str]:
    item, entity_type = result["item"], result["entity_type"]
    lines = [f"=== CONTEXT: {entity_type.capitalize()} #{item['id']} — {item['name']} ==="]
    block = _since_lines(result["since"], show_entity=False)
    if block:
        lines += ["", *block, ""]
    if item.get("hypothesis"):
        lines.append(f"HYPOTHESIS: {item['hypothesis']}")
    if item.get("focus"):
        lines.append(f"FOCUS:      {item['focus']}")
    if item.get("context"):
        lines.append(f"CONTEXT:    {item['context']}")
    if item.get("hypothesis") or item.get("focus") or item.get("context"):
        lines.append("")
    open_rows = _open_rows(item)
    if open_rows:
        lines.append("OPEN CONDITIONS (the approval does not cover these yet):")
        lines += [f"  #{c['id']}  {c['text']}" for c in open_rows]
        lines.append("")

    if result.get("rules_text"):
        lines += ["--- GLOBAL RULES (from system.md) ---", result["rules_text"], "-" * 38, ""]

    review = "yes" if item.get("needs_review") else "no"
    lines.append(f"Status: {item['status']}  |  Needs review: {review}")
    for field, label in (("description", "Description"), ("rationale", "Rationale")):
        if item.get(field):
            lines.append(f"{label}: {item[field]}")
    if item.get("selected_file"):
        lines.append(f"Selected: {item['selected_file']}")
    if item.get("used_in"):
        lines.append(f"Used in: {', '.join(s['name'] for s in item['used_in'])}")
    if item.get("components"):
        lines.append(f"Components: {', '.join(c['name'] for c in item['components'])}")
    lines.append(f"Created: {item['created_at']}  |  Updated: {item['updated_at']}")

    coverage = _coverage_line(item.get("lanes")) if entity_type == "screen" else None
    if coverage:
        lines.append(coverage)

    variants = item.get("variants", [])
    if entity_type == "flow":
        lines += ["", "FLOW:", *_flow_graph_lines(item)]
    elif variants:
        lines += ["", f"VARIANTS ({len(variants)}):"]
        for v in variants:
            marker = _selected_marker(v, item.get("selected_file"))
            label_str = f"  [{v['label']}]" if v.get("label") else ""
            verdict_str = f"  — {_verdict_text(v['verdict'])}" if v.get("verdict") else ""
            lines.append(f"  {marker} #{v['id']} {v['file']}{label_str}{verdict_str}")
            if v.get("rationale"):
                lines.append(f"        Rationale: {v['rationale']}")
    else:
        lines += ["", "VARIANTS (0):", "  (none)"]

    if entity_type == "component":
        lines += ["", "Rule: components are late extractions — register only when the same UI is confirmed in 2+ approved/finalised screens."]

    lines += _notes_lines(result.get("notes", []))

    lines += ["", "WHAT WE'VE TRIED:"]
    deltas = result["deltas"]
    if deltas:
        for d in reversed(deltas):
            lines.append(f"  #{d['id']}  {_delta_summary(d)}")
            if d["type"] in BOARD_DELTA_TYPES:
                continue
            if d.get("reason"):
                lines.append(f"        Reason:  {d['reason']}")
            lines.append(f"        Outcome: {d.get('outcome_type') or 'not recorded'}")
    else:
        lines.append("  (none)")

    open_questions = [d for d in deltas if not d.get("outcome_type") and d["type"] not in BOARD_DELTA_TYPES]
    if open_questions:
        lines += ["", "OPEN QUESTIONS (no outcome recorded):"]
        for d in open_questions:
            lines.append(f"  #{d['id']}  {d['type']}  {d.get('target') or ''}")

    lines += ["", "--- GENERATE AGAINST THIS ---",
              "Constraints above are not suggestions. Generate from evidence, not from scratch.",
              "State which patterns constrain this iteration before proposing anything.",
              "------------------------------"]
    return lines


def _format_element_detail(result: dict) -> list[str]:
    el = result["item"]
    lines = [f"#{el['id']} {el['key']}  [{el['origin']}]"]
    if el.get("parent_id"):
        lines.append(f"  Forked from: #{el['parent_id']} — {el.get('fork_reason') or ''}")
    lines.append(f"  Approve count: {el['approve_count']}")
    lines.append("  Params (current vs preferred):")
    for row in result["diff"]:
        marker = " ⚠ drift" if row["drifted"] else ""
        pref = f"{row['preferred']} ({row['scope']})" if row["preferred"] else "(none)"
        lines.append(f"    {row['param']:<16} current={row['current']!s:<12} preferred={pref}{marker}")
    if result.get("usage"):
        lines.append("  Used in:")
        for u in result["usage"]:
            lines.append(f"    {u['host_type']} #{u['host_id']}  {u['file']}")
    return lines


def _format_entity_set(result: dict) -> list[str]:
    out = [result["text"]]
    open_text = _open_conditions(result["item"]) if result["status_changed"] else None
    if open_text:
        out.append(f"  Open conditions: {open_text}")
    return out


def _format_lines(result: dict) -> list[str]:
    return result["lines"]


def _format_inspect(result: dict) -> list[str]:
    data = result["data"]
    out = []
    for row in data["rows"]:
        box = row["box"]
        label = row["key"] or row["path"]
        styles = "; ".join(f"{name}: {value}" for name, value in row["styles"].items())
        out.append(f"{label}  {box['w']:g}x{box['h']:g} at {box['x']:g},{box['y']:g}  {styles}")
    checks_seen = []
    for issue in data["issues"]:
        if issue["check"] not in checks_seen:
            checks_seen.append(issue["check"])
    for check in checks_seen:
        out.append(f"{check}:")
        for issue in data["issues"]:
            if issue["check"] == check:
                where = f"{issue['path']} [{issue['key']}]" if issue["key"] else issue["path"]
                out.append(f"  {where}  {issue['message']}")
    for selector in data["unmatched"]:
        out.append(f"unmatched selector: {selector}")
    if data["truncated"]:
        out.append("note: element cap hit; later elements were not measured")
    return out + result["lines"]


_FORMATTERS = {
    "inspect": _format_inspect,
    "message": _format_message,
    "error": _format_message,
    "flow_graph": _format_flow_graph,
    "tree": _format_tree,
    "context": _format_context,
    "context_global": _format_context_global,
    "element_detail": _format_element_detail,
    "lines": _format_lines,
    "entity_set": _format_entity_set,
}
