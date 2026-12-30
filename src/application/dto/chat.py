"""Versioned public consultation DTOs; content/citation names stay BE-compatible."""

from typing import Literal

from pydantic import AliasChoices, Field, model_validator

from src.applications.tillegal.conversation import Contract

WorkflowStatus = Literal["COMPLETED", "CLARIFICATION_REQUIRED"]
VerifyRunStatus = Literal["NOT_RUN", "COMPLETE", "PARTIAL", "ERROR", "SKIPPED"]
VerifyVerdict = Literal["VERIFIED", "UNVERIFIED", "INVALID", "UNAVAILABLE", "INSUFFICIENT_EVIDENCE"]


class CitationResponse(Contract):
    evidence_scope: dict | None = Field(default=None, alias="evidenceScope", exclude_if=lambda value: value is None)
    id: str = Field(min_length=1)
    index: int = Field(ge=1)
    document_title: str | None = Field(default=None, alias="documentTitle")
    article_reference: str | None = Field(default=None, alias="articleReference")
    source_url: str | None = Field(default=None, alias="sourceUrl")
    cited_text: str | None = Field(default=None, alias="citedText")
    reported_validity: dict | None = Field(
        default=None, alias="reportedValidity", exclude_if=lambda value: value is None
    )
    validity_status: Literal["active", "expired", "amended", "unknown"] = Field(
        default="unknown", alias="validityStatus"
    )


class ConsultationResponse(Contract):
    schema_version: Literal["consultation-v1"] = "consultation-v1"
    content: str
    citations: list[CitationResponse] = Field(default_factory=list)
    request_id: str
    run_id: str
    as_of_date: str
    workflow_status: WorkflowStatus
    history_used: bool
    used_history_turns: list[int]
    verification_status: VerifyRunStatus
    verification_overall_status: VerifyVerdict | None = None
    verification_soft_partial: bool = Field(
        default=False,
        validation_alias=AliasChoices("verificationSoftPartial", "verification_soft_partial"),
        serialization_alias="verificationSoftPartial",
        description=(
            "True when the PARTIAL run status comes only from bounded-scope soft codes "
            "(budget/deadline/scan-cap) and the draft remains usable."
        ),
    )
    stop_reason: str | None = None

    @model_validator(mode="after")
    def consistent_execution(self):
        if self.verification_status == "ERROR" or (
            self.verification_status == "PARTIAL" and not self.verification_soft_partial
        ):
            raise ValueError("Technical Verify failure requires the error envelope")
        if self.verification_status in {"NOT_RUN", "SKIPPED"} and self.verification_overall_status is not None:
            raise ValueError("No legal verdict without completed verification")
        if self.workflow_status == "CLARIFICATION_REQUIRED" and (
            self.citations or self.verification_status != "NOT_RUN"
        ):
            raise ValueError("Clarification must not imply legal workflow execution")
        return self


class PublicError(Contract):
    code: str
    message: str
    retryable: bool


class ConsultationErrorResponse(Contract):
    schema_version: Literal["consultation-error-v1"] = "consultation-error-v1"
    request_id: str
    run_id: str | None = None
    error: PublicError
    partial_result: None = None
