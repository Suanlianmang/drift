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

from rich.console import Console
from rich.text import Text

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
    """A flow's steps (in order, with ids), its arrows (with wiring per screen type when checked)
    and the stray links in its files."""
    steps = {s["id"]: s for s in item.get("steps", [])}
    if not steps:
        return [f"{indent}Steps: (none) — add with `drift flows add-step --id {item['id']} --screen N`"]
    lanes = {str(t["type_id"]): t["name"] for t in item.get("lanes", [])}
    out = [f"{indent}Steps:"]
    for n, s in enumerate(item["steps"], start=1):
        out.append(f"{indent}  {n:>2}. step #{s['id']}  {s['name']} (screen #{s['screen_id']})")
    out.append(f"{indent}Arrows:" if item.get("edges") else f"{indent}Arrows: (none)")
    for e in item.get("edges", []):
        a, b = steps[e["from_step"]], steps[e["to_step"]]
        label = f'  "{e["label"]}"' if e.get("label") else ""
        wiring = ""
        if "wired" in e:
            marks = {True: "wired", False: "NOT WIRED", None: "no file"}
            wiring = "   " + ", ".join(f"{lanes.get(t, t)}: {marks[w]}" for t, w in e["wired"].items())
        out.append(f"{indent}  #{a['id']} {a['name']} → #{b['id']} {b['name']}{label}{wiring}")
    strays = item.get("strays", [])
    if strays:
        out.append(f"{indent}Links with no arrow:")
        for x in strays:
            a = steps[x["step_id"]]
            where = "in flow, no arrow" if x["in_flow"] else "off flow"
            out.append(f"{indent}  #{a['id']} {a['name']} ({lanes.get(str(x['type_id']), x['type_id'])}) → "
                       f"screen #{x['screen_id']} {x['name'] or '(missing)'}  {where}")
    return out


def _format_flow_graph(result: dict) -> list[str]:
    return [result["text"], *_flow_graph_lines(result["item"])]


def _format_entity_summary(item: dict, entity_type: str) -> list[str]:
    lines = []
    parent_note = f" (child of #{item['parent_id']})" if item.get("parent_id") else ""
    lines.append(f"  #{item['id']} [{entity_type}] {item['name']} ({item['status']}){parent_note}")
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


def _format_entity_list(result: dict) -> list[str]:
    entity_type = result["entity_type"]
    items = result["items"]
    lines = [f"=== {entity_type.upper()}S ({len(items)}) ==="]
    for item in items:
        lines += _format_entity_summary(item, entity_type)
    return lines


def _format_entity_detail(result: dict) -> list[str]:
    item = result["item"]
    entity_type = result["entity_type"]
    lines = [f"#{item['id']} [{entity_type}] {item['name']}"]
    lines.append(f"  Status:      {item['status']}")
    if item.get("parent_id"):
        lines.append(f"  Parent:      #{item['parent_id']}")
    if item.get("children"):
        lines.append(f"  Children:    {', '.join(f'#{c}' for c in item['children'])}")
    for field, label in (("description", "Description"), ("usage", "Usage"), ("selected_file", "Selected"),
                          ("rationale", "Rationale"), ("hypothesis", "Hypothesis"), ("focus", "Focus")):
        if item.get(field):
            lines.append(f"  {label + ':':<13}{item[field]}")
    if item.get("needs_review"):
        lines.append("  Needs review: yes")
    if item.get("used_in"):
        lines.append(f"  Used in:     {', '.join(s['name'] for s in item['used_in'])}")
    lines.append(f"  Created:     {item['created_at']}")
    lines.append(f"  Updated:     {item['updated_at']}")
    if entity_type == "flow":
        lines += _flow_graph_lines(item)

    variants = item.get("variants", [])
    if variants:
        lines.append(f"  Variants ({len(variants)}):")
        for v in variants:
            marker = _selected_marker(v, item.get("selected_file"))
            label = f" [{v['label']}]" if v.get("label") else ""
            lines.append(f"      {marker} #{v['id']} {v['file']}{label}")
            if v.get("ui_description"):
                lines.append(f"          {v['ui_description']}")
            if v.get("notes"):
                lines.append(f"          Notes: {v['notes']}")
            if v.get("rationale"):
                lines.append(f"          Rationale: {v['rationale']}")
            if v.get("flag"):
                reason = f" — {v['flag_reason']}" if v.get("flag_reason") else ""
                lines.append(f"          Flag: {v['flag']}{reason}")
    elif entity_type != "flow":
        lines.append("  Variants: (none)")
    return lines


def _render_screen_line(screen: dict, indent: int, full: bool) -> list[str]:
    prefix, sub = "  " * indent, "  " * (indent + 1)
    variants = screen.get("variants", [])
    n_flagged = sum(1 for v in variants if v.get("flag"))
    file_str = f"  ● {screen['selected_file']}" if screen.get("selected_file") else ""
    var_str = f"  ({len(variants)} variant{'s' if len(variants) != 1 else ''}{f', {n_flagged} flagged' if n_flagged else ''})" if variants else ""
    lines = [f"{prefix}#{screen['id']}  [{screen['status']}]  {screen['name']}{file_str}{var_str}"]
    if screen.get("hypothesis"):
        lines.append(f"{sub}Hypothesis: {screen['hypothesis']}")
    if screen.get("needs_review"):
        lines.append(f"{sub}needs-review")
    if full:
        lines += _full_lines(screen, sub)
    return lines


def _change_line(d: dict) -> str:
    date_str = (d.get("created_at") or "")[:10]
    change = f"{d.get('from_val') or ''!r} → {d.get('to_val') or ''!r}" if (d.get("from_val") or d.get("to_val")) else ""
    target = f"{d.get('target') or ''}: {change}" if change else (d.get("target") or "")
    head = "  ".join(x for x in (date_str, d["type"], target) if x)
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


def _render_screen_tree(roots: list[dict], by_parent: dict, full: bool, total_screens: int) -> list[str]:
    """Depth-first render via an explicit stack, not recursion — bounded by
    total_screens so a parent-id cycle in the data (shouldn't happen once
    db/entities.py's set_screen_parent rejects them, but old/corrupted data
    might still have one) degrades to "stop early", never a stack overflow
    or a silent empty subtree."""
    lines: list[str] = []
    stack = [(screen, 1) for screen in reversed(roots)]
    steps = 0
    max_steps = total_screens + 1
    while stack and steps < max_steps:
        screen, indent = stack.pop()
        lines += _render_screen_line(screen, indent, full)
        children = by_parent.get(screen["id"], [])
        stack.extend((child, indent + 1) for child in reversed(children))
        steps += 1
    assert steps <= max_steps, "screen tree render exceeded entity count — cycle in parent_id data?"
    return lines


def _format_tree(result: dict) -> list[str]:
    lines = ["=== PROJECT TREE ==="]
    full = result["full"]

    screens = result["screens"]
    by_parent: dict = {}
    for s in screens:
        if s.get("parent_id"):
            by_parent.setdefault(s["parent_id"], []).append(s)
    roots = [s for s in screens if not s.get("parent_id")]

    lines.append("")
    lines.append(f"SCREENS ({len(screens)})")
    if screens:
        lines += _render_screen_tree(roots, by_parent, full, len(screens))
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


def _format_context(result: dict) -> list[str]:
    item, entity_type = result["item"], result["entity_type"]
    lines = [f"=== CONTEXT: {entity_type.capitalize()} #{item['id']} — {item['name']} ==="]
    if item.get("hypothesis"):
        lines.append(f"HYPOTHESIS: {item['hypothesis']}")
    if item.get("focus"):
        lines.append(f"FOCUS:      {item['focus']}")
    if item.get("hypothesis") or item.get("focus"):
        lines.append("")

    if result.get("rules_text"):
        lines += ["--- GLOBAL RULES (from system.md) ---", result["rules_text"], "-" * 38, ""]

    review = "yes" if item.get("needs_review") else "no"
    lines.append(f"Status: {item['status']}  |  Needs review: {review}")
    if item.get("selected_file"):
        lines.append(f"Selected: {item['selected_file']}")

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
            flag_str = f"  — {v['flag']}: {v.get('flag_reason') or ''}" if v.get("flag") else ""
            lines.append(f"  {marker} {v['file']}{label_str}{flag_str}")
    else:
        lines += ["", "VARIANTS (0):", "  (none)"]

    if entity_type == "component":
        lines += ["", "Rule: components are late extractions — register only when the same UI is confirmed in 2+ approved/finalised screens."]

    lines += ["", "WHAT WE'VE TRIED:"]
    deltas = result["deltas"]
    if deltas:
        for d in reversed(deltas):
            date_str = (d.get("created_at") or "")[:10]
            change_str = f"{d.get('from_val') or ''!r} → {d.get('to_val') or ''!r}" if (d.get("from_val") or d.get("to_val")) else ""
            target_str = f"{d.get('target') or ''}: {change_str}" if change_str else (d.get("target") or "")
            lines.append(f"  #{d['id']}  {date_str}  {d['type']}  {target_str}")
            if d.get("reason"):
                lines.append(f"        Reason:  {d['reason']}")
            lines.append(f"        Outcome: {d.get('outcome_type') or 'not recorded'}")
    else:
        lines.append("  (none)")

    open_questions = [d for d in deltas if not d.get("outcome_type")]
    if open_questions:
        lines += ["", "OPEN QUESTIONS (no outcome recorded):"]
        for d in open_questions:
            lines.append(f"  #{d['id']}  {d['type']}  {d.get('target') or ''}")

    lines += ["", "--- GENERATE AGAINST THIS ---",
              "Constraints above are not suggestions. Generate from evidence, not from scratch.",
              "State which patterns constrain this iteration before proposing anything.",
              "------------------------------"]
    return lines


def _format_elements_list(result: dict) -> list[str]:
    lines = [f"=== ELEMENTS ({len(result['items'])}) ==="]
    for el in result["items"]:
        params = ", ".join(f"{k}={v}" for k, v in el["params"].items()) or "(no params)"
        lines.append(f"  #{el['id']} {el['key']}  [{el['origin']}]  {params}")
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


def _format_lines(result: dict) -> list[str]:
    return result["lines"]


_FORMATTERS = {
    "message": _format_message,
    "error": _format_message,
    "entity_list": _format_entity_list,
    "entity_detail": _format_entity_detail,
    "flow_graph": _format_flow_graph,
    "tree": _format_tree,
    "context": _format_context,
    "elements_list": _format_elements_list,
    "element_detail": _format_element_detail,
    "lines": _format_lines,
}
