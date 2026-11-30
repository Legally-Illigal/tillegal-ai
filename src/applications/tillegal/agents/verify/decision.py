"""Deterministic strict policy. No model score can compensate for an unknown legal gate."""

from .contracts import DIMENSIONS, Check, SemanticAssessment

INVALID_GATES = ("source_identity", "citation_location", "legal_version", "temporal_validity")


def decide(
    dimensions: dict[str, Check],
    semantic: SemanticAssessment | None,
    *,
    confirmed_invalid=False,
    execution_error=False,
    source_unavailable=False,
    attribution_uncertain=False,
) -> str:
    if confirmed_invalid or any(dimensions[k].outcome == "FAIL" for k in INVALID_GATES):
        return "INVALID"
    # A contradiction in a cut excerpt is not a confirmed substantive legal defect.
    if semantic and semantic.label == "CONTRADICTED" and dimensions["evidence_completeness"].outcome == "PASS":
        return "INVALID"
    if execution_error or dimensions["execution"].outcome in {"ERROR", "NOT_EVALUATED"}:
        return "UNVERIFIED"
    if source_unavailable:
        return "UNAVAILABLE"
    if dimensions["evidence_completeness"].outcome == "FAIL" or (
        semantic and semantic.label in {"PARTIALLY_SUPPORTED", "INSUFFICIENT_CONTEXT"}
    ):
        return "INSUFFICIENT_EVIDENCE"
    if semantic and semantic.label == "CONTRADICTED":
        return "UNVERIFIED"  # supplied-scope contradiction, legal context still unproven
    if attribution_uncertain:
        return "UNVERIFIED"
    if any(
        dimensions[k].outcome != "PASS" and not (k == "applicability" and dimensions[k].outcome == "NOT_APPLICABLE")
        for k in DIMENSIONS
    ):
        return "UNVERIFIED"
    return "VERIFIED" if semantic and semantic.label == "SUPPORTED" else "UNVERIFIED"


def aggregate(statuses: list[str]) -> str | None:
    if not statuses:
        return None
    for status in ("INVALID", "UNAVAILABLE", "INSUFFICIENT_EVIDENCE", "UNVERIFIED"):
        if status in statuses:
            return status
    return "VERIFIED"


def combine_dimensions(pairs: dict[str, dict]) -> dict[str, Check]:
    result = {}
    rank = {"FAIL": 0, "ERROR": 1, "NOT_EVALUATED": 2, "UNKNOWN": 3, "PASS": 4, "NOT_APPLICABLE": 5}
    for key in DIMENSIONS:
        values = [p["dimensions"][key] for p in pairs.values()]
        result[key] = min(values, key=lambda v: rank[v.outcome]) if values else Check()
    return result


def content_supported(assessment: SemanticAssessment | None) -> bool | None:
    if assessment is None or assessment.label == "INSUFFICIENT_CONTEXT":
        return None
    return assessment.label == "SUPPORTED"
