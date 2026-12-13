"""
cli/cmd_entities.py — screens / components / flows subcommands.

entity_app() builds the same command surface for each entity type
(add/set/needs-review/delete/...), plus a couple of type-specific commands
(set-parent and set-variant-type on screens; steps and arrows on flows,
which have no variants).
"""

import inspect
from typing import Literal

import typer

from drift.cli.common import command, error, group, lines, message, place_design_file, variant_id_option
from drift import flows as flow_view
from drift.db import entities as entities_db
from drift.db import flows as flows_db
from drift.db import screen_types as screen_types_db
from drift.db import variants as variants_db

Status = Literal["exploring", "approved", "finalised"]

_ID = typer.Option(..., "--id")


def _own_variant(entity_type: str, variant_id: int) -> dict:
    """{"variant": v} when the variant is of this entity type; else an error result."""
    v = variants_db.get_variant(variant_id)
    if v is None:
        text = f"Error: {entity_type.capitalize()} variant {variant_id} not found."
    elif v["entity_type"] != entity_type:
        text = (f"Error: variant {variant_id} is a {v['entity_type']} variant; "
                f"use `drift {v['entity_type']}s <command>`.")
    else:
        return {"variant": v}
    return error(text)


def _resolve_id_or_name(entity_type: str, value: str) -> int:
    try:
        return int(value)
    except ValueError:
        pass
    item = entities_db.get_entity_by_name(entity_type, value)
    if item is None:
        raise ValueError(f"{entity_type.capitalize()} {value!r} not found")
    return item["id"]


def _not_found(entity_type: str, entity_id) -> dict:
    return error(f"{entity_type.capitalize()} {entity_id} not found.")


def entity_app(entity_type: str) -> typer.Typer:
    group_name = f"{entity_type}s"
    app = group(group_name, f"{entity_type.capitalize()} commands")
    title = entity_type.capitalize()

    def update(entity_id: int, suffix: str, **fields) -> dict:
        item = entities_db.update_entity(entity_type, entity_id, **fields)
        if item is None:
            return _not_found(entity_type, entity_id)
        return message(f"{title} #{item['id']} {suffix.format(**item)}", item)

    @command(app, "add", help=f"Create a new {entity_type}")
    def add(
        name: str = typer.Option(..., "--name"),
        description: str | None = typer.Option(None, "--description"),
        file: str | None = typer.Option(None, "--file", hidden=entity_type == "flow", help="First variant file (optional)"),
        screen_type: str | None = typer.Option(
            None, "--screen-type", hidden=entity_type != "screen",
            help="Screen type name of the first variant (needed when the project has more than one)"),
        force: bool = typer.Option(False, "--force", hidden=entity_type != "component",
                                   help="Skip late-extraction guard"),
    ) -> dict:
        if screen_type is not None and entity_type != "screen":
            return error("--screen-type is for screens only.")
        if file and entity_type == "flow":
            return error("Flows have no files: add screens as steps with `drift flows add-step`.")
        if entity_type == "component" and not force:
            finalized = [s for s in entities_db.list_entities("screen") if s["status"] in ("approved", "finalised")]
            if len(finalized) < 2:
                return error("Warning: fewer than 2 approved/finalised screens exist. Components should be "
                             "extracted only when the same UI is confirmed in 2+ screens. Use --force to register anyway.")
        screen_type_id = screen_types_db.resolve(screen_type) if file and entity_type == "screen" else None
        stored, file_lines = None, []
        if file:
            try:
                stored, file_lines = place_design_file(file)
            except ValueError as exc:
                return error(str(exc))
        item = entities_db.create_entity(entity_type, name, description)
        out = [f"Created {entity_type} #{item['id']}: {item['name']}"]
        if stored:
            variant = variants_db.create_variant(entity_type, item["id"], stored, label="v1", screen_type_id=screen_type_id)
            item = variants_db.select_variant(variant["id"])
            out += [f"  {line}" for line in file_lines]
            out += [f"  Added variant #{variant['id']}: {stored}", f"  Selected: {stored}"]
            from drift.cli.cmd_quality import run_scan
            run_scan()
        return lines(out, item)

    @command(app, "set", help=f"Update a {entity_type}: any of --status/--rationale/--description/--name"
                              + ("" if entity_type == "flow" else "/--hypothesis/--focus"))
    def set_fields(
        id: int = _ID,
        status: Status | None = typer.Option(None, "--status"),
        rationale: str | None = typer.Option(None, "--rationale"),
        description: str | None = typer.Option(None, "--description"),
        name: str | None = typer.Option(None, "--name"),
        hypothesis: str | None = typer.Option(None, "--hypothesis", hidden=entity_type == "flow"),
        focus: str | None = typer.Option(None, "--focus", hidden=entity_type == "flow"),
    ) -> dict:
        given = {"status": status, "rationale": rationale, "description": description, "name": name,
                 "hypothesis": hypothesis, "focus": focus}
        fields = {key: value for key, value in given.items() if value is not None}
        if not fields:
            return error("give at least one of --status, --rationale, --description, --name"
                         + ("" if entity_type == "flow" else ", --hypothesis, --focus") + ".")
        if entity_type == "flow" and ("hypothesis" in fields or "focus" in fields):
            return error("flows have no hypothesis or focus.")
        return update(id, "updated: " + ", ".join(fields), **fields)

    @command(app, "needs-review", help="Mark for human review")
    def needs_review(id: int = _ID) -> dict:
        return update(id, "marked for review.", needs_review=1)

    @command(app, "clear-needs-review", help="Clear review flag")
    def clear_needs_review(id: int = _ID) -> dict:
        return update(id, "review cleared.", needs_review=0)

    @command(app, "delete", help="Delete and cascade variants")
    def delete(id: int = _ID) -> dict:
        if not entities_db.delete_entity(entity_type, id):
            return _not_found(entity_type, id)
        return message(f"{title} #{id} deleted.", {"deleted": True})

    if entity_type != "flow":
        @command(app, "select-variant", help="Set variant as selected")
        def select_variant(
            variant_id: int | None = variant_id_option(),
            id: int | None = typer.Option(None, "--id"),
            file: str | None = typer.Option(None, "--file"),
            rationale: str | None = typer.Option(None, "--rationale", help="Override the rationale carried onto the parent"),
        ) -> dict:
            if variant_id is None:
                if id is None or file is None:
                    return error("Provide --variant-id or both --id and --file.")
                entity = entities_db.get_entity(entity_type, id)
                if entity is None:
                    return _not_found(entity_type, id)
                match = next((v for v in entity["variants"] if v["file"] == file), None)
                if match is None:
                    return error(f"No variant with file '{file}' on {entity_type} #{id}.")
                variant_id = match["id"]
            else:
                own = _own_variant(entity_type, variant_id)
                if "variant" not in own:
                    return own
            item = variants_db.select_variant(variant_id)

            # Carry the variant's rationale onto the parent when the parent has
            # none yet; --rationale always overrides; never clobber a non-empty
            # parent rationale silently.
            selected = next((v for v in item["variants"] if v["id"] == variant_id), None)
            if rationale:
                item = entities_db.update_entity(entity_type, item["id"], rationale=rationale)
            elif not item.get("rationale") and selected and selected.get("rationale"):
                item = entities_db.update_entity(entity_type, item["id"], rationale=selected["rationale"])
            return message(f"Selected variant {variant_id} on {entity_type} #{item['id']}: {item['selected_file']}", item)

        def variant_command(name: str, help: str):
            """A command on one of this type's own variants: refuses another type's variant id."""
            def decorate(fn):
                def wrapped(variant_id: int, **kw) -> dict:
                    own = _own_variant(entity_type, variant_id)
                    return own if "variant" not in own else fn(variant_id, **kw)
                wrapped.__signature__ = inspect.signature(fn)
                wrapped.__name__ = fn.__name__
                return command(app, name, help=help)(wrapped)
            return decorate

        @variant_command("set-variant-rationale", "Set rationale on a variant")
        def set_variant_rationale(variant_id: int = variant_id_option(required=True),
                                  rationale: str = typer.Option(..., "--rationale")) -> dict:
            v = variants_db.update_variant(variant_id, rationale=rationale)
            return message(f"{title} variant #{v['id']} rationale updated.", v)

        @variant_command("remove-variant", "Delete a variant")
        def remove_variant(variant_id: int = variant_id_option(required=True)) -> dict:
            variants_db.delete_variant(variant_id)
            return message(f"{title} variant #{variant_id} removed.", {"deleted": True})

    if entity_type == "screen":
        @variant_command("set-variant-type", "Give a screen variant another screen type")
        def set_variant_type(variant_id: int = variant_id_option(required=True),
                             screen_type: str = typer.Option(..., "--screen-type")) -> dict:
            v = variants_db.set_screen_type(variant_id, screen_types_db.resolve(screen_type))
            return message(f"Screen variant #{v['id']} is now {screen_type}.", v)

        @command(app, "set-na", help="Mark a screen as not needing a variant of a screen type")
        def set_na(id: int = _ID, screen_type: str = typer.Option(..., "--screen-type")) -> dict:
            if entities_db.get_entity(entity_type, id) is None:
                return _not_found(entity_type, id)
            result = screen_types_db.set_na(id, screen_type)
            return message(f"Screen #{id} is N/A for {screen_type}.", result)

        @command(app, "clear-na", help="Remove a screen's N/A mark for a screen type")
        def clear_na(id: int = _ID, screen_type: str = typer.Option(..., "--screen-type")) -> dict:
            if entities_db.get_entity(entity_type, id) is None:
                return _not_found(entity_type, id)
            result = screen_types_db.clear_na(id, screen_type)
            return message(f"Screen #{id} is no longer N/A for {screen_type}.", result)

        @command(app, "set-parent", help="Set or clear screen parent")
        def set_parent(id: int = _ID, parent: int | None = typer.Option(None, "--parent")) -> dict:
            item = entities_db.set_screen_parent(id, parent)
            if item is None:
                return _not_found(entity_type, id)
            text = f"Screen #{item['id']} parent cleared." if parent is None else f"Screen #{item['id']} parent → #{parent}"
            return message(text, item)

    elif entity_type == "flow":
        def graph_result(text: str, flow_id: int) -> dict:
            item = flow_view.checked(entities_db.get_entity("flow", flow_id))
            return {"kind": "flow_graph", "text": text, "item": item, "data": item}

        def step_flow(step_id: int) -> int | None:
            for f in entities_db.list_entities("flow"):
                if any(s["id"] == step_id for s in f["steps"]):
                    return f["id"]
            return None

        @command(app, "add-step", help="Put a screen in the flow as a new step (a screen may be in it more than once)")
        def add_step(
            id: str = typer.Option(..., "--id"),
            screen: str = typer.Option(..., "--screen"),
            after: int | None = typer.Option(None, "--after", help="Step id: the new step comes right after it, with an arrow from it"),
            label: str | None = typer.Option(None, "--label", help="Label for the arrow into the new step"),
            no_arrow: bool = typer.Option(False, "--no-arrow", help="Without --after: add no arrow from the last step"),
        ) -> dict:
            flow_id, screen_id = _resolve_id_or_name("flow", id), _resolve_id_or_name("screen", screen)
            made = flows_db.add_step(flow_id, screen_id, after=after, label=label, link=not no_arrow)
            return graph_result(f"Added step #{made['step_id']} (screen #{screen_id}) to flow #{flow_id}.", flow_id)

        @command(app, "rm-step", help="Take a step out of its flow (its arrows go too)")
        def rm_step(step: int = typer.Option(..., "--step")) -> dict:
            flow_id = step_flow(step)
            if flow_id is None:
                return error(f"Step {step} not found.")
            flows_db.remove_step(step)
            return graph_result(f"Removed step #{step} from flow #{flow_id}.", flow_id)

        @command(app, "move-step", help="Move a step to a place in the flow's order (1 = first)")
        def move_step(step: int = typer.Option(..., "--step"), to: int = typer.Option(..., "--to", min=1)) -> dict:
            flow_id = step_flow(step)
            if flow_id is None:
                return error(f"Step {step} not found.")
            flows_db.move_step(step, to - 1)
            return graph_result(f"Moved step #{step} to place {to}.", flow_id)

        @command(app, "arrow", help="Draw an arrow between two steps (re-running it changes the label)")
        def arrow(
            from_step: int = typer.Option(..., "--from", help="Step id"),
            to_step: int = typer.Option(..., "--to", help="Step id"),
            label: str | None = typer.Option(None, "--label"),
        ) -> dict:
            flow_id = step_flow(from_step)
            if flow_id is None:
                return error(f"Step {from_step} not found.")
            flows_db.add_edge(from_step, to_step, label)
            return graph_result(f"Arrow #{from_step} → #{to_step} drawn.", flow_id)

        @command(app, "rm-arrow", help="Remove the arrow between two steps")
        def rm_arrow(from_step: int = typer.Option(..., "--from"), to_step: int = typer.Option(..., "--to")) -> dict:
            edge = flows_db.find_edge(from_step, to_step)
            if edge is None:
                return error(f"No arrow #{from_step} → #{to_step}.")
            flow_id = step_flow(from_step)
            flows_db.remove_edge(edge)
            return graph_result(f"Arrow #{from_step} → #{to_step} removed.", flow_id)

    return app
