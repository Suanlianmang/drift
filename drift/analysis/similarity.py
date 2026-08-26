"""
analysis/similarity.py — shingle Jaccard + difflib over cached signatures.

O(n^2) over the cached shingle sets from file_signatures — never re-parses
HTML. Pure: takes plain data structures, returns plain data structures.
"""

import difflib


def jaccard(a: set[str], b: set[str]) -> float:
    """Jaccard similarity of two shingle sets, in [0, 1]. Empty/empty is 0."""
    assert isinstance(a, set) and isinstance(b, set), "a and b must be sets"
    if not a and not b:
        return 0.0
    union = a | b
    if not union:
        return 0.0
    return len(a & b) / len(union)


def near_duplicates(signatures: list[dict], threshold: float = 0.6) -> list[dict]:
    """Find near-duplicate file pairs by shingle Jaccard over cached shingles.

    signatures: [{"file": str, "shingles": list[str]}, ...] (already loaded
    from file_signatures — no re-parsing here).
    Returns [{"file_a", "file_b", "score"}, ...] sorted by score descending.
    """
    assert isinstance(signatures, list), f"signatures must be a list: {type(signatures)!r}"
    assert 0.0 <= threshold <= 1.0, f"threshold must be in [0,1]: {threshold}"

    prepared = [(s["file"], set(s["shingles"])) for s in signatures]
    pairs: list[dict] = []

    for i in range(len(prepared)):
        file_a, shingles_a = prepared[i]
        for j in range(i + 1, len(prepared)):
            file_b, shingles_b = prepared[j]
            score = jaccard(shingles_a, shingles_b)
            if score >= threshold:
                pairs.append({"file_a": file_a, "file_b": file_b, "score": round(score, 3)})

    pairs.sort(key=lambda p: p["score"], reverse=True)
    return pairs


def text_ratio(text_a: str, text_b: str) -> float:
    """difflib-based similarity ratio in [0, 1], used as a secondary check."""
    assert isinstance(text_a, str) and isinstance(text_b, str), "inputs must be str"
    return difflib.SequenceMatcher(None, text_a, text_b).ratio()
