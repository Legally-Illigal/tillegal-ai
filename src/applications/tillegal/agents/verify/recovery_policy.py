"""Pure reason-code policy; no model, Search or proof upgrades."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class RecoveryAction(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    action: Literal["REVISE_DRAFT", "SEARCH_MORE", "RETRY_VERIFY", "STOP"]
    reason: str
    claim_ids: list[str] = Field(default_factory=list)
    citation_ids: list[str] = Field(default_factory=list)
    missing_information: list[str] = Field(default_factory=list)


TRANSIENT = frozenset({"GEMINI_RATE_LIMITED", "GEMINI_SERVICE_UNAVAILABLE", "GEMINI_HTTP_429", "GEMINI_HTTP_503"})


def propose_recovery(report):
    """Priority: source-unavailable stop, nonretryable faults, transient retry,
    concrete missing context, substantive revision, otherwise unsupported/complete.
    Unknown temporal/authority/version gates alone never cause generic Search.
    Caller validates binding before this policy and enforces all budgets.
    """
    if report.get("schema_version") == "verify-temporal-v1":
        if any(a["temporal_validity"]["outcome"] == "FAIL" for a in report["temporal_assessments"]):
            return RecoveryAction(action="STOP", reason="TEMPORAL_INVALID_AT_AS_OF_DATE")
        report = report["base_report"]
    errors = {e["code"] for e in report["errors"]}
    unavailable = [
        c
        for c in report["claim_reports"]
        if c["verification_status"] == "UNAVAILABLE"
        or any(e["code"] == "VERIFY_SOURCE_UNAVAILABLE" for e in c["errors"])
    ]
    # Never spend a retry/search/revision on an explicitly unavailable source,
    # even when another claim also reports a transient provider error.
    if "VERIFY_SOURCE_UNAVAILABLE" in errors or unavailable:
        return RecoveryAction(
            action="STOP",
            reason="SOURCE_UNAVAILABLE_NO_REPLACEMENT",
            claim_ids=[c["claim_id"] for c in unavailable],
            citation_ids=list(dict.fromkeys(r for c in unavailable for r in c["original_citation_ids"])),
        )
    if errors:
        root_errors = errors - {"VERIFY_SKIPPED_AFTER_CONSECUTIVE_ERRORS"}
        if root_errors and root_errors <= TRANSIENT:
            return RecoveryAction(action="RETRY_VERIFY", reason="TRANSIENT_PROVIDER_ERROR")
        return RecoveryAction(action="STOP", reason="NON_RETRYABLE_VERIFY_ERROR")
    if report.get("schema_version") == "verify-expanded-v1":
        expanded = {x["claim_id"]: x for x in report["expanded_claim_reports"]}
        # Separate scope: stop the context search once extra context supports the
        # claim. Attribution remains unresolved; do not rewrite citations here.
        active = [c for c in report["claim_reports"] if c["content_supported"] is not True]
        if active and all(expanded[c["claim_id"]]["content_supported"] is True for c in active):
            return RecoveryAction(
                action="STOP",
                reason="EXPANDED_SUPPORT_CITATION_ATTRIBUTION_UNRESOLVED",
                claim_ids=[c["claim_id"] for c in active],
            )
        # Use actual expanded gaps when assessed; retain citation-only results intact.
        from copy import deepcopy

        report = deepcopy(report)
        for claim in report["claim_reports"]:
            entry = expanded[claim["claim_id"]]
            if entry["status"] == "COMPLETE":
                claim["pairs"] = {rid: {"semantic": item} for rid, item in entry["pairs"].items()}
                claim["joint"] = entry["joint"]

    revisions, searches, missing = [], [], []
    missing_user_facts = False
    for claim in report["claim_reports"]:
        joint = claim.get("joint")
        # Multi-citation claim whose joint assessment already supports the claim:
        # do not trigger REVISE_DRAFT or SEARCH_MORE because individual pairs are partial.
        if joint is not None and joint.get("label") == "SUPPORTED":
            continue
        semantics = [p.get("semantic") for p in claim["pairs"].values()]
        if joint is not None:
            semantics.append(joint)
        semantics = [s for s in semantics if s]
        gaps = [g for s in semantics for g in s.get("missing_conditions", []) if g.strip()]
        if (
            gaps
            and claim["dimensions"]["applicability"]["outcome"] == "UNKNOWN"
            and ("USER_FACTS_NOT_INDEPENDENTLY_VERIFIED" in claim["dimensions"]["applicability"]["reason_codes"])
        ):
            missing_user_facts = True
            continue
        if gaps and any(s["label"] in {"PARTIALLY_SUPPORTED", "INSUFFICIENT_CONTEXT"} for s in semantics):
            searches.append(claim["claim_id"])
            missing.extend(gaps)
        elif any(s["label"] in {"CONTRADICTED", "NOT_SUPPORTED", "PARTIALLY_SUPPORTED"} for s in semantics):
            revisions.append(claim["claim_id"])
    if searches:
        return RecoveryAction(
            action="SEARCH_MORE",
            reason="SEARCHABLE_CONTEXT_GAP",
            claim_ids=searches,
            missing_information=list(dict.fromkeys(missing)),
        )
    if revisions:
        return RecoveryAction(action="REVISE_DRAFT", reason="DRAFT_CONTENT_NOT_SUPPORTED", claim_ids=revisions)
    return RecoveryAction(
        action="STOP",
        reason="USER_FACTS_OR_APPLICABILITY_UNKNOWN" if missing_user_facts else "NO_SUPPORTED_RECOVERY_ACTION",
    )
