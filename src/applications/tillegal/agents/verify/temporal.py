"""Pure metadata comparison and explicit, request-bound temporal evidence boundary.

Resolvers must be injected trusted application dependencies, never reconstructed
from report fields. No network, database, model or implicit proof registry.
"""

from copy import deepcopy
from datetime import UTC, date, datetime
from typing import Literal, Protocol

from pydantic import Field, model_validator

from .binding import digest
from .contracts import Check, StrictModel, VerifyError


class TemporalTarget(StrictModel):
    request_id: str
    draft_sha256: str
    carrier_sha256: str
    as_of_date: date
    claim_id: str
    citation_id: str
    evidence_id: str
    document_id: str
    chunk_id: str
    content_sha256: str
    snapshot_id: str | None


class TemporalProof(StrictModel):
    proof_id: str = Field(min_length=1, max_length=200)
    target: TemporalTarget
    issuer: str = Field(min_length=1, max_length=200)
    source_reference: str = Field(min_length=1, max_length=2000)
    evidence_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    observed_at: datetime
    expires_at: datetime
    effective_from: date
    effective_to: date | None
    confirmed_through: date
    scope: Literal["EXACT_CITED_PASSAGE"]
    timeline_complete: Literal[True]

    @model_validator(mode="after")
    def coherent(self):
        if self.observed_at.tzinfo is None or self.expires_at.tzinfo is None:
            raise ValueError("TEMPORAL_PROOF_NAIVE_TIME")
        if self.expires_at <= self.observed_at:
            raise ValueError("TEMPORAL_PROOF_TIME_RANGE")
        if self.effective_to is not None and self.effective_to < self.effective_from:
            raise ValueError("TEMPORAL_PROOF_DATE_RANGE")
        if self.confirmed_through > self.observed_at.astimezone(UTC).date():
            raise ValueError("TEMPORAL_PROOF_FUTURE_OBSERVATION")
        return self


class TemporalResolver(Protocol):
    def resolve(self, target: TemporalTarget) -> TemporalProof | None:
        """Return authenticated evidence for this exact passage/date/binding.

        Bounded local lookup only. Production implementations must authenticate
        issuer/provenance upstream. A caller/model-provided proof dict is not a resolver.
        """
        ...


class TemporalAssessment(StrictModel):
    target: TemporalTarget
    metadata_comparison: Literal["BEFORE", "WITHIN_REPORTED_INTERVAL", "AFTER", "UNKNOWN", "CONFLICT"]
    metadata: dict
    diagnostics: tuple[str, ...]
    temporal_validity: Check
    proof: TemporalProof | None = None


def compare_metadata(native: dict, as_of_date: date) -> tuple[str, tuple[str, ...]]:
    """Inclusive end date, matching Search. A null bound proves nothing."""

    def parse(value):
        if value is None:
            return None
        return value if type(value) is date else date.fromisoformat(value)

    try:
        start, end = parse(native.get("effective_from")), parse(native.get("effective_to"))
    except (ValueError, TypeError):
        return "CONFLICT", ("INVALID_DATE_METADATA",)
    if start is not None and end is not None and end < start:
        return "CONFLICT", ("INCONSISTENT_DATE_INTERVAL",)
    diagnostics = []
    status = native.get("effect_status_reported")
    if status:
        diagnostics.append("REPORTED_STATUS_NOT_HISTORICAL_TIMELINE")
        # Only explicit machine statuses; do not interpret arbitrary natural language.
        status_date = native.get("source_metadata", {}).get("effect_status_as_of_date")
        if status_date == as_of_date.isoformat() and status in {"IN_FORCE", "NOT_YET_EFFECTIVE", "EXPIRED"}:
            if (
                (status == "IN_FORCE" and end is not None and as_of_date >= end)
                or (status == "NOT_YET_EFFECTIVE" and start is not None and as_of_date >= start)
                or (status == "EXPIRED" and end is not None and as_of_date < end)
            ):
                return "CONFLICT", tuple(diagnostics + ["STATUS_DATE_CONFLICT"])
    if start is None:
        diagnostics.append("EFFECTIVE_FROM_UNKNOWN")
    if end is None:
        diagnostics.append("EFFECTIVE_TO_NOT_CONFIRMED")
    if start is not None and as_of_date < start:
        return "BEFORE", tuple(diagnostics)
    if end is not None and as_of_date >= end:
        return "AFTER", tuple(diagnostics)
    if start is not None and end is not None:
        return "WITHIN_REPORTED_INTERVAL", tuple(diagnostics)
    return "UNKNOWN", tuple(diagnostics)


def assess_temporal(
    target: TemporalTarget, native: dict, *, resolver: TemporalResolver | None = None, now: datetime | None = None
) -> TemporalAssessment:
    now = now or datetime.now(UTC)
    if now.tzinfo is None:
        raise VerifyError("TEMPORAL_CLOCK_NAIVE")
    comparison, diagnostics = compare_metadata(native, target.as_of_date)
    if not target.snapshot_id:
        diagnostics += ("SOURCE_SNAPSHOT_ID_UNKNOWN",)
    metadata_snapshot = native.get("source_metadata", {}).get("source_snapshot_id")
    snapshot_conflict = metadata_snapshot is not None and metadata_snapshot != target.snapshot_id
    if snapshot_conflict:
        diagnostics += ("SOURCE_SNAPSHOT_CONFLICT",)
    proof = resolver.resolve(target) if resolver is not None else None
    outcome, reason = "UNKNOWN", "TEMPORAL_TRUSTED_EVIDENCE_MISSING"
    if proof is not None:
        if not isinstance(proof, TemporalProof):
            raise VerifyError("TEMPORAL_RESOLVER_CONTRACT")
        proof = TemporalProof.model_validate_json(proof.model_dump_json())
        if proof.target != target:
            raise VerifyError("TEMPORAL_PROOF_TARGET_MISMATCH")
        if proof.observed_at > now or proof.expires_at <= now:
            raise VerifyError("TEMPORAL_PROOF_STALE_OR_FUTURE")
        if snapshot_conflict:
            reason = "TEMPORAL_SNAPSHOT_CONFLICT"
        elif comparison == "CONFLICT":
            reason = "TEMPORAL_METADATA_CONFLICT"
        elif not target.snapshot_id:
            reason = "TEMPORAL_SNAPSHOT_UNKNOWN"
        elif proof.confirmed_through < target.as_of_date:
            reason = "TEMPORAL_TIMELINE_NOT_COVERING_DATE"
        else:
            outside = target.as_of_date < proof.effective_from or (
                proof.effective_to is not None and target.as_of_date > proof.effective_to
            )
            outcome = "FAIL" if outside else "PASS"
            reason = (
                "TEMPORAL_AUTHENTICATED_PASSAGE_OUTSIDE_INTERVAL"
                if outside
                else "TEMPORAL_AUTHENTICATED_PASSAGE_IN_INTERVAL"
            )
    metadata = {
        k: deepcopy(native.get(k)) for k in ("issued_on", "effective_from", "effective_to", "effect_status_reported")
    }
    metadata["reported_assessment"] = assess_reported_status(native, target.as_of_date)
    metadata["effect_status_as_of_date"] = native.get("source_metadata", {}).get("effect_status_as_of_date")
    return TemporalAssessment(
        target=target,
        metadata_comparison=comparison,
        metadata=metadata,
        diagnostics=diagnostics,
        temporal_validity=Check(
            outcome=outcome, reason_codes=(reason,), proof_ids=(proof.proof_id,) if proof is not None else ()
        ),
        proof=proof,
    )


def assess_bound(summary: dict, carrier: dict, *, resolver=None, now=None) -> tuple[TemporalAssessment, ...]:
    from .adapter import bind_native, restore_carrier

    bound = bind_native(summary, restore_carrier(carrier))
    binding = bound.binding()
    refs = {c["citation_id"]: c for c in summary["citations"]}
    results = []
    for claim in summary["claims"]:
        for rid in claim["citation_ids"]:
            c = refs[rid]
            native = carrier["adapted"]["evidence_map"][c["evidence_id"]]["native"]
            target = TemporalTarget(
                request_id=summary["request_id"],
                draft_sha256=binding["draft_sha256"],
                carrier_sha256=binding["carrier_sha256"],
                as_of_date=date.fromisoformat(summary["as_of_date"]),
                claim_id=claim["claim_id"],
                citation_id=rid,
                evidence_id=c["evidence_id"],
                document_id=c["document_id"],
                chunk_id=c["chunk_id"],
                content_sha256=c["content_sha256"],
                snapshot_id=native.get("source_snapshot_id"),
            )
            results.append(assess_temporal(target, native, resolver=resolver, now=now))
    return tuple(results)


def temporal_binding(base: dict, assessments: list[dict]) -> dict:
    return {**base, "temporal_policy_version": "1", "temporal_assessments_sha256": digest(assessments, "context")}


def assess_reported_status(native: dict, as_of_date: date, *, observed_on: date | None = None) -> dict:
    """Source metadata only; never an exact-passage legal proof or historical inference."""
    raw = native.get("effect_status_reported")
    if isinstance(raw, dict):
        # Some upstream payloads report a structured status object; read its text field.
        raw = raw.get("status") or raw.get("effect_status") or None
    if raw is not None and not isinstance(raw, str):
        raw = None
    labels = {
        "Còn hiệu lực": "ACTIVE",
        "IN_FORCE": "ACTIVE",
        "Hết hiệu lực toàn bộ": "EXPIRED",
        "EXPIRED": "EXPIRED",
        "Hết hiệu lực một phần": "PARTIALLY_EXPIRED",
        "NOT_YET_EFFECTIVE": "NOT_YET_EFFECTIVE",
    }
    source_status = labels.get(raw, "UNKNOWN")
    comparison, reasons = compare_metadata(native, as_of_date)
    if observed_on is None:
        value = native.get("source_metadata", {}).get("metadata_observed_on")
        try:
            observed_on = date.fromisoformat(value) if value else None
        except (ValueError, TypeError):
            observed_on = None
    status = "UNKNOWN"
    if comparison == "CONFLICT":
        status = "CONFLICT"
    elif observed_on == as_of_date and (
        (source_status == "ACTIVE" and comparison in {"BEFORE", "AFTER"})
        or (source_status == "EXPIRED" and comparison in {"BEFORE", "WITHIN_REPORTED_INTERVAL"})
    ):
        status = "CONFLICT"
    elif comparison == "BEFORE":
        status = "NOT_YET_EFFECTIVE"
    elif comparison == "AFTER":
        status = "EXPIRED"
    elif observed_on == as_of_date:
        status = source_status
        if source_status == "EXPIRED" and comparison == "WITHIN_REPORTED_INTERVAL":
            status = "CONFLICT"
    elif comparison == "WITHIN_REPORTED_INTERVAL":
        status = "WITHIN_REPORTED_INTERVAL"
    return {
        "source_reported_status": source_status,
        "status_at_requested_date": status,
        "observed_on": observed_on.isoformat() if observed_on else None,
        "as_of_date": as_of_date.isoformat(),
        "basis": "REPORTED_METADATA_ONLY",
        "independently_verified": False,
        "reason_codes": list(reasons) + (["NO_HISTORICAL_STATUS_TIMELINE"] if observed_on != as_of_date else []),
    }


def citation_validity(report: dict | None, citation_id: str) -> str:
    """Public validity derives only from authenticated, passage-bound temporal proofs."""
    assessments = [
        a for a in (report or {}).get("temporal_assessments", []) if a["target"]["citation_id"] == citation_id
    ]
    if not assessments or any(not a.get("proof") for a in assessments):
        return "unknown"
    outcomes = {a["temporal_validity"]["outcome"] for a in assessments}
    if outcomes == {"PASS"}:
        return "active"
    if outcomes == {"FAIL"} and all(a["metadata_comparison"] == "AFTER" for a in assessments):
        return "expired"
    return "unknown"


def citation_reported_validity(report: dict | None, citation: dict, as_of_date: date) -> dict:
    """Read code-owned bound temporal metadata, not LLM-generated claim text."""
    matches = [
        a
        for a in (report or {}).get("temporal_assessments", [])
        if a["target"]["citation_id"] == citation["citation_id"]
    ]
    if matches:
        values = [
            a["metadata"].get("reported_assessment") or assess_reported_status(a["metadata"], as_of_date)
            for a in matches
        ]
        if all(v == values[0] for v in values):
            return deepcopy(values[0])
        return {
            **values[0],
            "status_at_requested_date": "CONFLICT",
            "reason_codes": ["CITATION_REPORTED_METADATA_CONFLICT"],
        }
    native = deepcopy(citation)
    attrs = native.get("source_metadata", {}).get("document_attributes", {})
    if not native.get("effect_status_reported") and isinstance(attrs, dict):
        native["effect_status_reported"] = attrs.get("effStatus")
    return assess_reported_status(native, as_of_date)
