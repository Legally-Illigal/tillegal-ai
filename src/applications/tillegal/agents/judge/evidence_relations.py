"""Observed structural links only; no semantic or legal relationship inference."""

from .context_pack import selection_units


def relations(base):
    # Reuse the existing source/snapshot/version/structure policy used by Verify.
    from ..verify.context_pack import relation

    ids = sorted(base.evidence_map)
    edges = []
    for i, left in enumerate(ids):
        for right in ids[i + 1 :]:
            kind, reason = relation(base.evidence_map[left]["native"], base.evidence_map[right]["native"])
            if kind == "ELIGIBLE_EXPANSION":
                edges.append({"evidence_ids": [left, right], "reason": reason})
    return edges


def grouped_units(base, edges):
    """Keep known context components together first; conflicts remain atomic."""
    units = selection_units(base)
    parent = list(range(len(units)))
    owners = {eid: i for i, unit in enumerate(units) for eid in unit}

    def root(i):
        while parent[i] != i:
            i = parent[i]
        return i

    for edge in edges:
        left, right = (root(owners[e]) for e in edge["evidence_ids"])
        parent[max(left, right)] = min(left, right)
    components = {}
    for i, unit in enumerate(units):
        components.setdefault(root(i), []).append(unit)
    return [u for component in components.values() for u in component], list(components.values())


def overlap_candidates(primary, units, edges):
    known = set(primary)
    neighbours = {e for edge in edges if known.intersection(edge["evidence_ids"]) for e in edge["evidence_ids"]}
    return [unit for unit in units if set(unit) & (neighbours - known)]
