"""Text retrieval contracts. Scores and source claims retain their original meaning."""

from datetime import date, datetime
from enum import StrEnum
from hashlib import sha256
from typing import ClassVar, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, field_validator, model_validator

from src.applications.tillegal.retrieval.errors import RetrievalErrorDetail


class RetrievalMode(StrEnum):
    BM25 = "bm25"
    DENSE = "dense"
    HYBRID = "hybrid"


class ContractModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class RetrievalRequest(ContractModel):
    """Explicit search filters; no implicit date or usage-policy defaults."""

    query: StrictStr = Field(min_length=1, max_length=10_000)
    mode: RetrievalMode
    top_k: StrictInt = Field(default=10, ge=1, le=50)
    as_of_date: date
    allowed_usage_policies: tuple[StrictStr, ...] = Field(min_length=1)
    purpose: Literal["current_advice", "document_lookup"] = Field(
        default="current_advice", exclude_if=lambda value: value == "current_advice"
    )

    @field_validator("query")
    @classmethod
    def nonblank_query(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("query must not be blank")
        return value

    @field_validator("allowed_usage_policies")
    @classmethod
    def policies(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(not value.strip() for value in values):
            raise ValueError("policies must not be blank")
        return tuple(dict.fromkeys(value.strip() for value in values))


class IndexIdentity(ContractModel):
    """Observed index metadata, not an immutable corpus snapshot."""

    id: UUID
    index_name: str = Field(min_length=1)
    index_version: str = Field(min_length=1)
    status: str
    updated_at: datetime
    algorithm: str | None = None
    tokenizer: str | None = None


class RetrievalWarning(ContractModel):
    code: str
    message: str
    retrieval_chunk_id: UUID | None = None


EXACT_LOOKUP_INDEX = "structured-provision-v1"
DOCUMENT_LOOKUP_INDEX = "document-identity-v1"


class DocumentBinding(ContractModel):
    source_document_id: UUID
    document_number: StrictStr
    document_type: StrictStr
    authority: StrictStr | None
    observed_at: datetime
    database_snapshot: StrictStr
    total_chunks: StrictInt = Field(ge=1)
    included_chunks: StrictInt = Field(ge=1)
    provenance: Literal["stored_document_identity_and_chunk_hash_v1"] = "stored_document_identity_and_chunk_hash_v1"
    legal_validity: Literal["UNVERIFIED"] = "UNVERIFIED"

    @model_validator(mode="after")
    def valid_binding(self) -> Self:
        if self.included_chunks > self.total_chunks or self.observed_at.utcoffset() is None:
            raise ValueError("Invalid document content scope or observation time")
        return self


class ExactBinding(ContractModel):
    """Resolved locator bound to one source structure in the reader's snapshot."""

    source_document_id: UUID
    document_structure_id: UUID
    document_number: StrictStr = Field(pattern=r"^\d+/(?:19|20)\d{2}/[^\s/]+$")
    document_type: StrictStr = Field(min_length=1)
    authority: StrictStr | None
    provision_node_id: StrictStr = Field(min_length=1)
    article: StrictStr = Field(pattern=r"^\d+[a-zđ]?$")
    clause: StrictStr | None = Field(default=None, pattern=r"^\d+[a-zđ]?$")
    point: StrictStr | None = Field(default=None, pattern=r"^(?:\d+[a-zđ]?|[a-zđ])$")
    provenance: Literal["stored_block_content_v1"] = "stored_block_content_v1"

    @model_validator(mode="after")
    def validate_locator(self) -> Self:
        for value in (self.document_type, self.provision_node_id, self.authority):
            if value is not None and not value.strip():
                raise ValueError("blank exact lookup identity")
        if not self.source_document_id.int or not self.document_structure_id.int:
            raise ValueError("missing exact lookup source identity")
        if self.point is not None and self.clause is None:
            raise ValueError("point requires a clause")
        return self


class UnifiedEvidence(ContractModel):
    """Stored chunk text, which may include breadcrumbs; never a verified raw quote."""

    retrieval_chunk_id: UUID
    source_document_id: UUID
    document_structure_id: UUID
    chunk_key: str = Field(min_length=1)
    content: str = Field(min_length=1)
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    hash_check: Literal["MATCHED_STORED", "PAYLOAD_ONLY"]
    content_representation: Literal["retrieval_chunk_content"] = "retrieval_chunk_content"
    rank: StrictInt = Field(ge=1)
    raw_score: float
    score_kind: Literal["BM25", "COSINE_SIMILARITY", "RRF", "EXACT_MATCH", "DOCUMENT_IDENTITY"]
    retrieval_method: RetrievalMode
    node_id: str | None
    block_id: str | None
    chunk_type: str = Field(min_length=1)
    start_offset: int | None = Field(ge=0)
    end_offset: int | None = Field(ge=0)
    chunk_metadata: dict[str, object]
    source_id: str | None
    source_record_id: str | None
    source_snapshot_id: str | None
    title: str = Field(min_length=1)
    source_url: str | None
    language: str | None
    issued_on: date | None
    effective_from: date | None
    effective_to: date | None
    effect_status_reported: str | None
    usage_policy: str = Field(min_length=1)
    source_metadata: dict[str, object]
    exact_binding: ExactBinding | None = Field(default=None, exclude_if=lambda value: value is None)
    document_binding: DocumentBinding | None = Field(default=None, exclude_if=lambda value: value is None)
    evidence_role: Literal["CURRENT_ADVICE_CANDIDATE", "DOCUMENT_DESCRIPTION_ONLY", "RELATED_DOCUMENT_CANDIDATE"] = (
        Field(default="CURRENT_ADVICE_CANDIDATE", exclude_if=lambda value: value == "CURRENT_ADVICE_CANDIDATE")
    )

    @model_validator(mode="after")
    def validate_semantics(self) -> Self:
        expected = {RetrievalMode.BM25: "BM25", RetrievalMode.DENSE: "COSINE_SIMILARITY", RetrievalMode.HYBRID: "RRF"}[
            self.retrieval_method
        ]
        if self.score_kind == "DOCUMENT_IDENTITY":
            if (
                self.document_binding is None
                or self.document_binding.source_document_id != self.source_document_id
                or self.exact_binding is not None
                or self.raw_score != 1.0
                or self.hash_check != "MATCHED_STORED"
                or sha256(self.content.encode("utf-8")).hexdigest() != self.content_sha256
            ):
                raise ValueError("Document lookup requires bound identity and stored chunk hash")
        elif self.document_binding is not None:
            raise ValueError("Document binding requires document identity strategy")
        elif self.score_kind == "EXACT_MATCH":
            binding = self.exact_binding
            if (
                binding is None
                or binding.source_document_id != self.source_document_id
                or binding.document_structure_id != self.document_structure_id
                or not self.retrieval_chunk_id.int
                or not (self.node_id or "").strip()
                or not (self.block_id or "").strip()
                or self.raw_score != 1.0
                or self.hash_check != "MATCHED_STORED"
                or sha256(self.content.encode("utf-8")).hexdigest() != self.content_sha256
            ):
                raise ValueError("exact evidence requires verified stored content, source and locator")
        elif self.score_kind != expected or self.exact_binding is not None:
            raise ValueError("score kind must match retrieval method")
        if not self.content.strip() or not self.title.strip() or not self.usage_policy.strip():
            raise ValueError("content, title and usage policy must not be blank")
        if self.start_offset is not None and self.end_offset is not None and self.end_offset < self.start_offset:
            raise ValueError("invalid offset range")
        return self


class RetrievalResponse(ContractModel):
    _structured: ClassVar[bool] = False
    _document: ClassVar[bool] = False
    schema_version: Literal["1"] = "1"
    request_id: UUID
    query: str
    query_used: str
    mode: RetrievalMode
    top_k: StrictInt = Field(ge=1, le=50)
    as_of_date: date
    allowed_usage_policies: tuple[str, ...]
    purpose: Literal["current_advice", "document_lookup"] = Field(
        default="current_advice", exclude_if=lambda value: value == "current_advice"
    )
    selected_index_name: str
    index: IndexIdentity | None
    status: Literal["OK", "NO_MATCH", "FAILED"]
    evidence: tuple[UnifiedEvidence, ...] = ()
    expanded_evidence: tuple[UnifiedEvidence, ...] = Field(default=(), exclude_if=lambda value: not value)
    warnings: tuple[RetrievalWarning, ...] = ()
    error: RetrievalErrorDetail | None = None
    retrieved_at: datetime
    consistency: Literal["BEST_EFFORT"] = "BEST_EFFORT"

    @model_validator(mode="after")
    def validate_outcome(self) -> Self:
        if self._structured != (self.selected_index_name == EXACT_LOOKUP_INDEX):
            raise ValueError("structured lookup requires its response type and index marker")
        if any((item.score_kind == "EXACT_MATCH") != self._structured for item in self.evidence):
            raise ValueError("structured and ranked response evidence cannot be interchanged")
        if self._document != (self.selected_index_name == DOCUMENT_LOOKUP_INDEX):
            raise ValueError("Document lookup requires its response type and marker")
        if any((item.score_kind == "DOCUMENT_IDENTITY") != self._document for item in self.evidence):
            raise ValueError("Document and ranked evidence cannot be interchanged")
        if self.status == "OK" and (not self.evidence or self.error is not None):
            raise ValueError("OK requires evidence and no error")
        if self.status == "NO_MATCH" and (self.evidence or self.error is not None):
            raise ValueError("NO_MATCH requires empty evidence and no error")
        if self.status == "FAILED" and (self.evidence or self.error is None):
            raise ValueError("FAILED requires empty evidence and an error")
        if len(self.evidence) > self.top_k:
            raise ValueError("evidence exceeds requested top_k")
        ids = [item.retrieval_chunk_id for item in self.evidence]
        if len(set(ids)) != len(ids):
            raise ValueError("duplicate evidence identities")
        for rank, item in enumerate(self.evidence, 1):
            if item.rank != rank or item.retrieval_method != self.mode:
                raise ValueError("evidence rank/method mismatch")
        if self.expanded_evidence:
            if self.status != "OK":
                raise ValueError("expanded_evidence is only allowed on OK responses")
            expanded_ids = [item.retrieval_chunk_id for item in self.expanded_evidence]
            if len(set(expanded_ids)) != len(expanded_ids) or set(expanded_ids) & set(ids):
                raise ValueError("duplicate expanded_evidence identities")
            for item in self.expanded_evidence:
                if item.retrieval_method != self.mode:
                    raise ValueError("expanded_evidence method mismatch")
        if self.retrieved_at.utcoffset() is None:
            raise ValueError("retrieved_at requires a timezone")
        return self


class DocumentLookupResponse(RetrievalResponse):
    _document: ClassVar[bool] = True
    strategy: Literal["document_identity_v1"] = "document_identity_v1"
    selected_index_name: Literal["document-identity-v1"] = DOCUMENT_LOOKUP_INDEX
    purpose: Literal["document_lookup"] = "document_lookup"
    index: None = None
    document_binding: DocumentBinding | None = None

    @model_validator(mode="after")
    def bound_content(self) -> Self:
        if (self.status == "OK") != (self.document_binding is not None):
            raise ValueError("Document lookup success requires identity binding")
        if self.document_binding and self.document_binding.included_chunks != len(self.evidence):
            raise ValueError("Document content scope differs")
        if any(
            e.document_binding != self.document_binding or e.usage_policy not in self.allowed_usage_policies
            for e in self.evidence
        ):
            raise ValueError("Document content binding or policy differs")
        return self


class ExactLookupResponse(RetrievalResponse):
    """The index marker names the structured resolver, never a ranked index."""

    _structured: ClassVar[bool] = True
    strategy: Literal["structured_exact_v1"]
    selected_index_name: Literal["structured-provision-v1"]
    index: None
    exact_binding: ExactBinding | None = None

    @model_validator(mode="after")
    def validate_binding(self) -> Self:
        if self.status == "NO_MATCH" or (self.status == "OK") != (self.exact_binding is not None):
            raise ValueError("structured lookup requires either a bound success or explicit failure")
        for item in self.evidence:
            if item.exact_binding != self.exact_binding:
                raise ValueError("structured response and evidence binding differ")
            if (
                item.usage_policy not in self.allowed_usage_policies
                or (item.effective_from is not None and item.effective_from > self.as_of_date)
                or (item.effective_to is not None and item.effective_to <= self.as_of_date)
            ):
                raise ValueError("structured evidence violates eligibility")
        return self
