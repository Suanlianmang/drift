"""
swap.py — validate `?use=FILE` / `--use FILE` and build the include swap map.

Reads the DB and design files only; renders nothing.
"""

from pathlib import Path

from drift.db import entities as entities_db
from drift.db import variants as variants_db
from drift.server.inline import included_files, resolve_within


def _component_for_file(file: str) -> int:
    ids = variants_db.component_ids_for_file(file)
    if len(ids) == 0:
        raise ValueError(f"'{file}' is not a component variant")
    if len(ids) > 1:
        raise ValueError(f"'{file}' is a variant of more than one component")
    return ids[0]


def _sibling_files(component_id: int) -> list[str]:
    component = entities_db.get_entity("component", component_id)
    assert component is not None, f"component {component_id} missing"
    return [v["file"] for v in component.get("variants", [])]


def expand_uses(use_files: list[str], host_file: str, design_dir: Path) -> dict[str, str]:
    """{sibling variant file: use_file} for every use_file; ValueError on invalid input."""
    if not use_files:
        return {}

    for use_file in use_files:
        if not use_file or not use_file.strip():
            raise ValueError(f"{use_file!r} is not a component variant")
    unique_files = list(dict.fromkeys(use_files))

    component_by_file: dict[str, int] = {}
    file_by_component: dict[int, str] = {}
    for use_file in unique_files:
        component_id = _component_for_file(use_file)
        if component_id in file_by_component:
            raise ValueError(f"'{file_by_component[component_id]}' and '{use_file}' "
                             "are variants of the same component")
        file_by_component[component_id] = use_file
        component_by_file[use_file] = component_id

    host_path = resolve_within(design_dir, host_file)
    host_html = host_path.read_text(encoding="utf-8") if host_path is not None and host_path.is_file() else ""
    included = included_files(host_html, design_dir)

    swaps: dict[str, str] = {}
    for use_file, component_id in component_by_file.items():
        siblings = _sibling_files(component_id)
        if not any(f in included for f in siblings):
            name = entities_db.get_entity("component", component_id)["name"]
            raise ValueError(f"'{host_file}' does not include component '{name}'")
        for sibling in siblings:
            if sibling != use_file:
                swaps[sibling] = use_file
    return swaps
