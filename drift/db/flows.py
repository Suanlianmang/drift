"""
db/flows.py — a flow's graph: steps (screens placed in the flow, a screen may
appear more than once) and arrows between steps, each with an optional label.

Steps are ordered by `position` (0..n-1, kept compact): it numbers them and
orders the rows of the board layout. Every write returns the flow's new graph.
"""

import sqlite3

from drift.db import get_db, row_to_dict, screen_types
from drift.db import entities as _entities

ScreenFiles = dict[int, str | None]


def _assert_positive_id(value: int, label: str) -> None:
    assert isinstance(value, int) and not isinstance(value, bool), f"{label} must be int: {value!r}"
    assert value > 0, f"{label} must be positive: {value}"


def _clean_label(label: str | None) -> str | None:
    if label is None:
        return None
    if not isinstance(label, str):
        raise ValueError("label must be a string")
    label = label.strip()
    if len(label) > 60:
        raise ValueError("label must be at most 60 characters")
    return label or None


def _screen_files(conn: sqlite3.Connection, screen_id: int, selected: str | None, type_ids: list[int]) -> ScreenFiles:
    """Per screen type: the file a flow shows for this screen. The chosen variant when it is of that
    type, else that type's first variant, else None."""
    rows = conn.execute("SELECT file, screen_type_id FROM variants WHERE screen_id = ? ORDER BY id", (screen_id,)).fetchall()
    out: ScreenFiles = {}
    for t in type_ids:
        files = [r["file"] for r in rows if r["screen_type_id"] == t]
        out[t] = selected if selected in files else (files[0] if files else None)
    return out


def graph_in(conn: sqlite3.Connection, flow_id: int) -> dict:
    """{"steps": [...], "edges": [...]} for a flow. A step carries its screen's name, status and,
    per screen type id, the file shown (`files`) and whether the screen is N/A for it (`na`)."""
    type_ids = [r["id"] for r in conn.execute("SELECT id FROM screen_types ORDER BY width, height, id")]
    steps = []
    for r in conn.execute(
        "SELECT fs.id, fs.screen_id, fs.position, s.name, s.status, s.selected_file "
        "FROM flow_steps fs JOIN screens s ON s.id = fs.screen_id WHERE fs.flow_id = ? ORDER BY fs.position, fs.id",
        (flow_id,),
    ):
        step = row_to_dict(r)
        step["files"] = {str(k): v for k, v in _screen_files(conn, r["screen_id"], r["selected_file"], type_ids).items()}
        step["na"] = sorted(screen_types.na_type_ids_in(conn, r["screen_id"]))
        steps.append(step)
    edges = [row_to_dict(r) for r in conn.execute(
        "SELECT id, from_step, to_step, label FROM flow_edges WHERE flow_id = ? ORDER BY id", (flow_id,))]
    return {"steps": steps, "edges": edges}


def _compact(conn: sqlite3.Connection, flow_id: int) -> None:
    ids = [r["id"] for r in conn.execute("SELECT id FROM flow_steps WHERE flow_id = ? ORDER BY position, id", (flow_id,))]
    conn.executemany("UPDATE flow_steps SET position = ? WHERE id = ?", [(i, s) for i, s in enumerate(ids)])


def _step_flow(conn: sqlite3.Connection, step_id: int) -> int:
    row = conn.execute("SELECT flow_id FROM flow_steps WHERE id = ?", (step_id,)).fetchone()
    if row is None:
        raise ValueError(f"Step {step_id} not found")
    return row["flow_id"]


def _run(db_path, fn, in_flow: int | None = None) -> dict:
    """Run a graph write. With in_flow, refuse (and roll back) when the step/arrow belongs to another flow."""
    conn = get_db(db_path)
    try:
        flow_id = fn(conn)
        if in_flow is not None and flow_id != in_flow:
            raise ValueError(f"Not in flow {in_flow}")
        _entities.assert_open(conn, "flow", flow_id)  # a finalised flow is locked: roll the change back
        conn.commit()
        return graph_in(conn, flow_id)
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


def get_graph(flow_id: int, db_path=None) -> dict:
    _assert_positive_id(flow_id, "flow_id")
    conn = get_db(db_path)
    try:
        return graph_in(conn, flow_id)
    finally:
        conn.close()


def add_step(flow_id: int, screen_id: int, after: int | None = None, label: str | None = None,
             link: bool = True, db_path=None) -> dict:
    """Place a screen in the flow as a new step. With `after` (a step id) the step goes right after it
    in order and an arrow after → new is drawn; without, it goes last and, when link is set, an arrow
    comes from the step that was last. Returns {"step_id", **graph}."""
    _assert_positive_id(flow_id, "flow_id")
    _assert_positive_id(screen_id, "screen_id")
    label = _clean_label(label)
    made = {}

    def fn(conn):
        if conn.execute("SELECT 1 FROM flows WHERE id = ?", (flow_id,)).fetchone() is None:
            raise ValueError(f"Flow {flow_id} not found")
        if conn.execute("SELECT 1 FROM screens WHERE id = ?", (screen_id,)).fetchone() is None:
            raise ValueError(f"Screen {screen_id} not found")
        if after is not None:
            if _step_flow(conn, after) != flow_id:
                raise ValueError(f"Step {after} is not in flow {flow_id}")
            pos = conn.execute("SELECT position FROM flow_steps WHERE id = ?", (after,)).fetchone()["position"] + 1
            conn.execute("UPDATE flow_steps SET position = position + 1 WHERE flow_id = ? AND position >= ?", (flow_id, pos))
            source = after
        else:
            last = conn.execute("SELECT id, position FROM flow_steps WHERE flow_id = ? ORDER BY position DESC, id DESC LIMIT 1",
                                (flow_id,)).fetchone()
            pos = 0 if last is None else last["position"] + 1
            source = last["id"] if (last is not None and link) else None
        step = conn.execute("INSERT INTO flow_steps (flow_id, screen_id, position) VALUES (?, ?, ?)",
                            (flow_id, screen_id, pos)).lastrowid
        if source is not None:
            conn.execute("INSERT INTO flow_edges (flow_id, from_step, to_step, label) VALUES (?, ?, ?, ?)",
                         (flow_id, source, step, label))
        made["step_id"] = step
        _compact(conn, flow_id)
        return flow_id

    graph = _run(db_path, fn)
    return {"step_id": made["step_id"], **graph}


def remove_step(step_id: int, db_path=None, in_flow: int | None = None) -> dict:
    """Take a step out of its flow (its arrows go with it)."""
    _assert_positive_id(step_id, "step_id")

    def fn(conn):
        flow_id = _step_flow(conn, step_id)
        conn.execute("DELETE FROM flow_steps WHERE id = ?", (step_id,))
        _compact(conn, flow_id)
        return flow_id

    return _run(db_path, fn, in_flow)


def move_step(step_id: int, position: int, db_path=None, in_flow: int | None = None) -> dict:
    """Put a step at `position` (0-based, clamped) in its flow's order."""
    _assert_positive_id(step_id, "step_id")
    if not isinstance(position, int) or isinstance(position, bool):
        raise ValueError("position must be an integer")

    def fn(conn):
        flow_id = _step_flow(conn, step_id)
        ids = [r["id"] for r in conn.execute("SELECT id FROM flow_steps WHERE flow_id = ? ORDER BY position, id", (flow_id,))]
        ids.remove(step_id)
        ids.insert(max(0, min(position, len(ids))), step_id)
        conn.executemany("UPDATE flow_steps SET position = ? WHERE id = ?", [(i, s) for i, s in enumerate(ids)])
        return flow_id

    return _run(db_path, fn, in_flow)


def add_edge(from_step: int, to_step: int, label: str | None = None, db_path=None, in_flow: int | None = None) -> dict:
    """Draw an arrow between two steps of the same flow; an existing arrow just takes the label."""
    _assert_positive_id(from_step, "from_step")
    _assert_positive_id(to_step, "to_step")
    if from_step == to_step:
        raise ValueError("An arrow needs two different steps")
    label = _clean_label(label)

    def fn(conn):
        flow_id = _step_flow(conn, from_step)
        if _step_flow(conn, to_step) != flow_id:
            raise ValueError("Both steps must be in the same flow")
        conn.execute(
            "INSERT INTO flow_edges (flow_id, from_step, to_step, label) VALUES (?, ?, ?, ?) "
            "ON CONFLICT (from_step, to_step) DO UPDATE SET label = excluded.label",
            (flow_id, from_step, to_step, label),
        )
        return flow_id

    return _run(db_path, fn, in_flow)


def _edge_flow(conn: sqlite3.Connection, edge_id: int) -> int:
    row = conn.execute("SELECT flow_id FROM flow_edges WHERE id = ?", (edge_id,)).fetchone()
    if row is None:
        raise ValueError(f"Arrow {edge_id} not found")
    return row["flow_id"]


def set_edge_label(edge_id: int, label: str | None, db_path=None, in_flow: int | None = None) -> dict:
    _assert_positive_id(edge_id, "edge_id")
    label = _clean_label(label)

    def fn(conn):
        flow_id = _edge_flow(conn, edge_id)
        conn.execute("UPDATE flow_edges SET label = ? WHERE id = ?", (label, edge_id))
        return flow_id

    return _run(db_path, fn, in_flow)


def remove_edge(edge_id: int, db_path=None, in_flow: int | None = None) -> dict:
    _assert_positive_id(edge_id, "edge_id")

    def fn(conn):
        flow_id = _edge_flow(conn, edge_id)
        conn.execute("DELETE FROM flow_edges WHERE id = ?", (edge_id,))
        return flow_id

    return _run(db_path, fn, in_flow)


def find_edge(from_step: int, to_step: int, db_path=None) -> int | None:
    conn = get_db(db_path)
    try:
        row = conn.execute("SELECT id FROM flow_edges WHERE from_step = ? AND to_step = ?", (from_step, to_step)).fetchone()
        return None if row is None else row["id"]
    finally:
        conn.close()
