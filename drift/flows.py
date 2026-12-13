"""
flows.py — a flow as the board and play mode see it: its graph (db/flows.py)
read against the design files.

The arrows are the page links. For every step and screen type, each
/screen/<id> link in the file the step shows for that type (component
includes resolved) is an arrow, when <id> is a screen in the flow. A link to
screen B goes to B's nearest later step after the from-step, else B's
earliest step. A link to the step's own screen is never an arrow. Links
to screens outside the flow are "off flow".
"""

from pathlib import Path

from drift import paths
from drift.analysis.screen_links import ScreenLink, screen_links
from drift.db import entities as entities_db
from drift.db import screen_types as screen_types_db
from drift.server.inline import resolve_components


def _links_reader(design_dir: Path):
    cache: dict[str, list[ScreenLink]] = {}

    def links(file: str | None) -> list[ScreenLink]:
        if file is None:
            return []
        if file not in cache:
            try:
                html = resolve_components((design_dir / file).read_text(encoding="utf-8"), design_dir, {})
            except (OSError, UnicodeDecodeError):
                html = ""
            cache[file] = screen_links(html)
        return cache[file]

    return links


def _target_step(steps: list[dict], from_index: int, screen_id: int) -> int:
    """Index of the step a link to screen_id (another screen than the from-step's) goes to."""
    candidates = [i for i, s in enumerate(steps) if s["screen_id"] == screen_id]
    assert candidates, "the screen must be in the flow"
    assert steps[from_index]["screen_id"] != screen_id, "a link to the own screen has no target"
    later = [i for i in candidates if i > from_index]
    return later[0] if later else candidates[0]


def _arrow_label(link: ScreenLink) -> str | None:
    if link.label is None:
        return None
    return f"{link.label} ×{link.count}" if link.count > 1 else link.label


def checked(flow: dict, design_dir: Path | None = None, db_path=None) -> dict:
    """The flow entity plus "lanes" (every screen type, smallest first), "edges" (the arrows, per lane:
    {id, type_id, from_step, to_step, label}) and "off_flow" (links to screens outside the flow:
    {step_id, type_id, screen_id, name})."""
    assert "steps" in flow, "flow must carry its graph"
    links = _links_reader(design_dir or paths.DESIGN_DIR)
    lanes = sorted(screen_types_db.list_types(db_path), key=lambda t: (t["width"], t["height"], t["id"]))  # as the screens board
    steps = flow["steps"]
    in_flow = {s["screen_id"] for s in steps}
    names = {s["id"]: s["name"] for s in entities_db.list_entities("screen", db_path)}

    edges, off_flow = [], []
    for i, step in enumerate(steps):
        for lane in lanes:
            for link in links(step["files"].get(str(lane["id"]))):
                if link.screen_id == step["screen_id"]:
                    continue
                if link.screen_id not in in_flow:
                    off_flow.append({"step_id": step["id"], "type_id": lane["id"], "screen_id": link.screen_id,
                                     "name": names.get(link.screen_id)})
                    continue
                to_step = steps[_target_step(steps, i, link.screen_id)]["id"]
                edges.append({"id": f"{lane['id']}-{step['id']}-{to_step}", "type_id": lane["id"],
                              "from_step": step["id"], "to_step": to_step, "label": _arrow_label(link)})
    lanes_out = [{"type_id": t["id"], "name": t["name"], "width": t["width"], "height": t["height"]} for t in lanes]
    return {**flow, "edges": edges, "off_flow": off_flow, "lanes": lanes_out}
