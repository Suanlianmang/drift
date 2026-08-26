"""
analysis/promote.py — rule promotion candidate detection (P8, D2).

Group deltas by normalized (target, to_val); >=3 occurrences across >=2
distinct entities is a promotion candidate. Detect automatically, accept
explicitly (the caller turns a candidate into a `rules` row on request —
this module never writes anything).
"""

from drift.analysis.normalize import normalize_target, normalize_value

_MIN_OCCURRENCES = 3
_MIN_ENTITIES = 2


def find_promotion_candidates(deltas: list[dict]) -> list[dict]:
    """Group deltas by normalized (target, to_val); return promotion candidates.

    deltas: list of delta dicts as returned by db/deltas.py (must include
    entity_type, entity_id, target, to_val).
    Returns [{"target", "to_val", "count", "entities": [(type,id), ...]}, ...]
    sorted by count descending, restricted to groups meeting both thresholds.
    """
    assert isinstance(deltas, list), f"deltas must be a list: {type(deltas)!r}"

    groups: dict[tuple[str, str], dict] = {}
    for delta in deltas:
        target = delta.get("target")
        to_val = delta.get("to_val")
        if not target or not to_val:
            continue
        key = (normalize_target(target), normalize_value(to_val))
        group = groups.setdefault(
            key, {"target": target, "to_val": to_val, "entities": set(), "occurrences": 0}
        )
        group["entities"].add((delta["entity_type"], delta["entity_id"]))
        group["occurrences"] += 1

    candidates = []
    for group in groups.values():
        if group["occurrences"] >= _MIN_OCCURRENCES and len(group["entities"]) >= _MIN_ENTITIES:
            candidates.append({
                "target": group["target"],
                "to_val": group["to_val"],
                "count": group["occurrences"],
                "entities": sorted(group["entities"]),
            })

    candidates.sort(key=lambda c: c["count"], reverse=True)
    return candidates
