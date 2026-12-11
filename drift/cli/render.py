"""
cli/render.py — the ONLY place CLI output is printed.

Every command function returns a result dict: {"kind": ..., "data": ...,
plus kind-specific fields used only for human formatting}. render() prints
JSON (from "data") or a human-formatted rendering, depending on json_mode.
"""

import json


def render(result: dict, json_mode: bool, out) -> None:
    assert "kind" in result, f"result missing 'kind': {result!r}"
    assert "data" in result, f"result missing 'data': {result!r}"

    if json_mode:
        print(json.dumps(result["data"]), file=out)
        return

    if result.get("upgrade_line"):
        print(result["upgrade_line"], file=out)

    formatter = _FORMATTERS.get(result["kind"], _format_message)
    for line in formatter(result):
        print(line, file=out)


def _format_message(result: dict) -> list[str]:
    return [result.get("text", "")]


def _selected_marker(variant: dict, selected_file: str | None) -> str:
    return "●" if variant["file"] == selected_file else " "


def _format_variant_line(variant: dict, selected_file: str | None, indent: str = "      ") -> str:
    marker = _selected_marker(variant, selected_file)
    label = f" — {variant['label']}" if variant.get("label") else ""
    return f"{indent}{marker} {variant['file']}{label}"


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
        screens = item.get("screens", [])
        if screens:
            lines.append(f"      Screens: {', '.join(s['name'] for s in screens)}")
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
    if item.get("screens"):
        lines.append(f"  Screens:     {', '.join(s['name'] for s in item['screens'])}")
    lines.append(f"  Created:     {item['created_at']}")
    lines.append(f"  Updated:     {item['updated_at']}")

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
    else:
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
    if full and screen.get("rationale"):
        lines.append(f"{sub}Rationale: {screen['rationale']}")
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
    else:
        lines.append("  (none)")

    lines.append("")
    lines.append(f"FLOWS ({len(result['flows'])})")
    if result["flows"]:
        for f in result["flows"]:
            lines += [f"  {l}" for l in _format_entity_summary(f, "flow")]
    else:
        lines.append("  (none)")
    return lines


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

    variants = item.get("variants", [])
    lines += ["", f"VARIANTS ({len(variants)}):"]
    if variants:
        for v in variants:
            marker = _selected_marker(v, item.get("selected_file"))
            label_str = f"  [{v['label']}]" if v.get("label") else ""
            flag_str = f"  — {v['flag']}: {v.get('flag_reason') or ''}" if v.get("flag") else ""
            lines.append(f"  {marker} {v['file']}{label_str}{flag_str}")
    else:
        lines.append("  (none)")

    if entity_type == "component":
        lines += ["", "Rule: components are late extractions — register only when the same UI is confirmed in 2+ approved/finalised screens."]

    lines += ["", "RECENT CHANGES (last 5):"]
    deltas = result["deltas"]
    if deltas:
        for d in deltas:
            date_str = (d.get("created_at") or "")[:10]
            change_str = f"{d.get('from_val') or ''!r} → {d.get('to_val') or ''!r}" if (d.get("from_val") or d.get("to_val")) else ""
            target_str = f"{d.get('target') or ''}: {change_str}" if change_str else (d.get("target") or "")
            lines.append(f"  {date_str}  {d['type']}   {target_str}")
            if d.get("reason"):
                lines.append(f"              Reason:  {d['reason']}")
            lines.append(f"              Outcome: {d.get('outcome_type') or 'not recorded'}")
    else:
        lines.append("  (none)")

    lines += ["", "--- GENERATE AGAINST THIS ---",
              "Constraints above are not suggestions. Generate from evidence, not from scratch.",
              "State which patterns constrain this iteration before proposing anything.",
              "------------------------------"]
    return lines


def _format_start(result: dict) -> list[str]:
    lines = ["=== SESSION START ===", "", "NEEDS REVIEW"]
    if result["needs_review"]:
        for entity_type, item in result["needs_review"]:
            suffix = f" — {item['hypothesis']}" if item.get("hypothesis") else ""
            lines.append(f"  {entity_type:<10} #{item['id']}  {item['name']}{suffix}")
    else:
        lines.append("  (none)")

    lines += ["", "ACTIVE HYPOTHESES"]
    if result["hypotheses"]:
        for entity_type, item in result["hypotheses"]:
            lines.append(f"  {entity_type:<10} #{item['id']}  {item['name']}  — \"{item['hypothesis']}\"")
    else:
        lines.append("  (none)")

    lines += ["", "OPEN (no variants yet)"]
    if result["open_items"]:
        for entity_type, item in result["open_items"]:
            lines.append(f"  {entity_type:<10} #{item['id']}  {item['name']}")
    else:
        lines.append("  (none)")

    for title, key in (("RECENT REJECTIONS (last 7 days)", "rejections"), ("RECENT APPROVALS (last 7 days)", "approvals")):
        lines += ["", title]
        if result[key]:
            for d in result[key]:
                date_str = (d.get("created_at") or "")[:10]
                reason = d.get("reason") or d.get("target") or ""
                verb = "rejected" if key == "rejections" else "accepted"
                lines.append(f"  {date_str}  {d['entity_type']} #{d['entity_id']}  \"{reason}\" → {verb}")
        else:
            lines.append("  (none)")

    lines += ["", "---", "Run `drift context --type <type> --id <id>` before iterating on any item.",
              "State constraints. State the test. Then generate."]
    return lines


def _format_explain(result: dict) -> list[str]:
    item, entity_type = result["item"], result["entity_type"]
    lines = [f"=== EXPLAIN: {entity_type.capitalize()} #{item['id']} — {item['name']} ==="]
    lines.append(f"Status:     {item['status']}")
    lines.append(f"Selected:   {item.get('selected_file') or '(none)'}")
    lines.append(f"Hypothesis: {item.get('hypothesis') or '(not set)'}")
    lines.append(f"Focus:      {item.get('focus') or '(not set)'}")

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
            lines.append(f"        Outcome: {d.get('outcome_type') or '(none)'}")
    else:
        lines.append("  (none)")

    lines += ["", "VARIANTS:"]
    variants = item.get("variants", [])
    if variants:
        for v in variants:
            marker = _selected_marker(v, item.get("selected_file"))
            label_str = f" [{v['label']}]" if v.get("label") else ""
            rat = f"  rationale: {v['rationale']}" if v.get("rationale") else ""
            flag = f"  [needs-revision: {v.get('flag_reason') or ''}]" if v.get("flag") else ""
            lines.append(f"  {marker} {v['file']}{label_str}{rat}{flag}")
    else:
        lines.append("  (none)")

    open_questions = [d for d in deltas if not d.get("outcome_type")]
    lines += ["", "OPEN QUESTIONS:"]
    if open_questions:
        for d in open_questions:
            lines.append(f"  #{d['id']}  {d['type']}  {d.get('target') or ''} — no outcome recorded")
    else:
        lines.append("  (none)")
    return lines


def _format_elements_list(result: dict) -> list[str]:
    lines = [f"=== ELEMENTS ({len(result['items'])}) ==="]
    for el in result["items"]:
        params = ", ".join(f"{k}={v}" for k, v in el["params"].items()) or "(no params)"
        lines.append(f"  #{el['id']} {el['key']}  [{el['status']}/{el['origin']}]  {params}")
    return lines


def _format_element_detail(result: dict) -> list[str]:
    el = result["item"]
    lines = [f"#{el['id']} {el['key']}  [{el['status']}/{el['origin']}]"]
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


def _format_colors_combos(result: dict) -> list[str]:
    lines = [f"=== COLOR COMBOS ({len(result['combos'])}) ==="]
    for combo in result["combos"]:
        hexes = " ".join(c["hex"] for c in combo["colors"])
        lines.append(f"  #{combo['id']} {combo['name']}  {hexes}")
    return lines


def _format_checklist(result: dict) -> list[str]:
    lines = [f"=== CHECKLIST: {result['entity_type']} #{result['entity_id']} ==="]
    for item in result["items"]:
        marker = {"done": "✓", "na": "-", "pending": " "}[item["status"]]
        lines.append(f"  [{marker}] {item['item']}")
    return lines


def _format_lines(result: dict) -> list[str]:
    return result["lines"]


_FORMATTERS = {
    "message": _format_message,
    "error": _format_message,
    "entity_list": _format_entity_list,
    "entity_detail": _format_entity_detail,
    "tree": _format_tree,
    "context": _format_context,
    "start": _format_start,
    "explain": _format_explain,
    "elements_list": _format_elements_list,
    "element_detail": _format_element_detail,
    "colors_combos": _format_colors_combos,
    "checklist": _format_checklist,
    "lines": _format_lines,
}
