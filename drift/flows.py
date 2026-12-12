"""
flows.py — a flow as the board and play mode see it: its graph (db/flows.py)
checked against the design files.

For every screen type, an arrow from step A to step B is wired when the file
A shows for that type links /screen/<B's screen> (component includes
resolved); False when it does not; None when A has no file for the type.
Links in a step's file that no arrow out of that step covers are strays:
to a screen in the flow ("no arrow") or outside it ("off flow").
"""

from pathlib import Path

from drift import paths
from drift.analysis.screen_links import screen_links
from drift.db import entities as entities_db
from drift.db import screen_types as screen_types_db
from drift.server.inline import resolve_components


def _links_reader(design_dir: Path):
    cache: dict[str, set[int]] = {}

    def links(file: str | None) -> set[int] | None:
        if file is None:
            return None
        if file not in cache:
            path = design_dir / file
            try:
                html = resolve_components(path.read_text(encoding="utf-8"), design_dir)
            except (OSError, UnicodeDecodeError):
                html = ""
            cache[file] = screen_links(html)
        return cache[file]

    return links


def checked(flow: dict, design_dir: Path | None = None, db_path=None) -> dict:
    """The flow entity plus "lanes" (every screen type, smallest first), each edge's "wired" {type_id: bool|None}
    and "strays" [{step_id, type_id, screen_id, name, in_flow}]."""
    assert "steps" in flow and "edges" in flow, "flow must carry its graph"
    links = _links_reader(design_dir or paths.DESIGN_DIR)
    lanes = sorted(screen_types_db.list_types(db_path), key=lambda t: (t["width"], t["height"], t["id"]))  # as the screens board
    steps = {s["id"]: s for s in flow["steps"]}
    in_flow = {s["screen_id"] for s in flow["steps"]}
    names = {s["id"]: s["name"] for s in entities_db.list_entities("screen", db_path)}

    edges = []
    for e in flow["edges"]:
        a, b = steps[e["from_step"]], steps[e["to_step"]]
        wired = {}
        for lane in lanes:
            found = links(a["files"].get(str(lane["id"])))
            wired[str(lane["id"])] = None if found is None else b["screen_id"] in found
        edges.append({**e, "wired": wired})

    strays = []
    for s in flow["steps"]:
        covered = {steps[e["to_step"]]["screen_id"] for e in flow["edges"] if e["from_step"] == s["id"]}
        for lane in lanes:
            for screen_id in sorted((links(s["files"].get(str(lane["id"]))) or set()) - covered):
                strays.append({"step_id": s["id"], "type_id": lane["id"], "screen_id": screen_id,
                               "name": names.get(screen_id), "in_flow": screen_id in in_flow})
    lanes_out = [{"type_id": t["id"], "name": t["name"], "width": t["width"], "height": t["height"]} for t in lanes]
    return {**flow, "edges": edges, "strays": strays, "lanes": lanes_out}
