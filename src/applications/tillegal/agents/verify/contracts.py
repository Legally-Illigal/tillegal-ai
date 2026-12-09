"""Small immutable contracts shared by Verify components."""

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Outcome = Literal["PASS", "FAIL", "UNKNOWN", "NOT_APPLICABLE", "NOT_EVALUATED", "ERROR"]
Status = Literal["VERIFIED", "INVALID", "UNVERIFIED", "UNAVAILABLE", "INSUFFICIENT_EVIDENCE"]
Label = Literal["SUPPORTED", "PARTIALLY_SUPPORTED", "CONTRADICTED", "NOT_SUPPORTED", "INSUFFICIENT_CONTEXT"]
DIMENSIONS = (
    "payload_integrity",
    "source_identity",
    "citation_location",
    "source_authority",
    "evidence_completeness",
    "temporal_validity",
    "legal_version",
    "applicability",
    "execution",
)


class VerifyError(ValueError):
    """Content-free error, safe to expose at the boundary."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, allow_inf_nan=False)


class Check(StrictModel):
    outcome: Outcome = "UNKNOWN"
    reason_codes: tuple[str, ...] = ()
    proof_ids: tuple[str, ...] = ()


class ContextBlock(StrictModel):
    claim_id: str | None = None
    context_id: str
    evidence_id: str
    original_citation_ids: tuple[str, ...]
    source_document_id: str | None
    structure_id: str | None = None
    node_id: str | None = None
    block_id: str | None = None
    chunk_id: str | None = None
    text: str
    sha256: str
    origin: Literal["cited", "expanded", "alternative"] = "cited"
    representation: Literal["retrieval_chunk_content", "parsed_block", "canonical_provision"]
    completeness: Check = Check(reason_codes=("LEGAL_CONTEXT_CLOSURE_UNPROVEN",))
    truncated: bool = False
    snapshot_id: str | None = None
    source_metadata_json: str = "{}"
    chunk_metadata_json: str = "{}"


class QuoteSpan(StrictModel):
    context_id: str
    evidence_id: str
    quote: str = Field(min_length=1, max_length=12000)
    start: int | None = None
    end: int | None = None
    resolution: Literal["RESOLVED", "NOT_FOUND", "AMBIGUOUS", "WRONG_CONTEXT"] = "NOT_FOUND"
    context_sha256: str | None = None


class SlotAnalysis(StrictModel):
    subject_authority: Literal["MATCH", "MISMATCH", "MISSING_IN_CONTEXT", "NOT_APPLICABLE"]
    numeric_temporal: Literal["MATCH", "MISMATCH", "MISSING_IN_CONTEXT", "NOT_APPLICABLE"]
    negation_modality: Literal["MATCH", "MISMATCH", "MISSING_IN_CONTEXT", "NOT_APPLICABLE"]
    conditions_exceptions: Literal["COMPLETE", "OMITTED_IN_CLAIM", "MISSING_IN_CONTEXT", "NOT_APPLICABLE"]
    context_closure: Literal["SELF_CONTAINED", "UNRESOLVED_CROSS_REF", "TRUNCATED_EXCERPT"]


class SemanticAssessment(StrictModel):
    label: Label
    explanation: str = Field(min_length=1, max_length=2000)
    quotes: tuple[QuoteSpan, ...]
    missing_conditions: tuple[str, ...] = ()
    slot_analysis: SlotAnalysis | None = None


@dataclass(frozen=True)
class VerifyLimits:
    max_claims: int = 10
    max_citations: int = 4
    max_context_chars: int = 12000
    max_calls: int = 10
    draft_timeout_seconds: float = 180

    def __post_init__(self):
        if not (
            1 <= self.max_claims <= 64
            and 1 <= self.max_citations <= 4
            and 128 <= self.max_context_chars <= 12000
            and 0 <= self.max_calls <= 10
            and 0 < self.draft_timeout_seconds <= 600
        ):
            raise VerifyError("VERIFY_INVALID_LIMITS")


class ClaimReport(StrictModel):
    claim_id: str
    original_text: str
    original_citation_ids: tuple[str, ...]
    pairs: dict[str, dict]
    joint: SemanticAssessment | None = None
    joint_derived_from_citation_id: str | None = None
    content_supported: bool | None = None
    dimensions: dict[str, Check]
    verification_status: Status
    execution: dict
    errors: tuple[dict, ...] = ()


class VerificationReport(StrictModel):
    schema_version: Literal["verify-v1"] = "verify-v1"
    binding: dict
    run_status: Literal["COMPLETE", "PARTIAL", "ERROR", "SKIPPED"]
    overall_status: Status | None
    claim_reports: tuple[ClaimReport, ...] = ()
    context_manifest: tuple[ContextBlock, ...] = ()
    errors: tuple[dict, ...] = ()
    execution: dict
    coverage: Literal["STRUCTURED_CLAIMS"] = "STRUCTURED_CLAIMS"
    whole_response_verified: Literal[False] = False
    unreviewed_text_paths: tuple[str, ...] = ("limitations", "citations[*].title", "issue_reports[*].issue_text")
