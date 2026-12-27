"""Read-only retrieval use case with explicit readiness and consistency guards."""

import asyncio
import contextvars
import hashlib
from collections.abc import Callable
from datetime import date, datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StrictStr, TypeAdapter, ValidationError, model_validator

from src.application.services.document_lookup import DocumentLookupError, select_document
from src.application.services.exact_lookup import ExactLookupError
from src.application.services.hybrid_retrieval import search_hybrid
from src.application.services.reranking import search_reranked
from src.applications.tillegal.retrieval.context_expansion import (
    ContextExpansionConfig,
    expand_retrieval_context,
)
from src.applications.tillegal.retrieval.contracts import (
    EXACT_LOOKUP_INDEX,
    DocumentBinding,
    DocumentLookupResponse,
    ExactBinding,
    ExactLookupResponse,
    IndexIdentity,
    RetrievalMode,
    RetrievalRequest,
    RetrievalResponse,
    RetrievalWarning,
    UnifiedEvidence,
)
from src.applications.tillegal.retrieval.document_models import (
    RetrievedEvidence,
    SparseSearchHit,
    SparseSearchRequest,
    VectorSearchRequest,
)
from src.applications.tillegal.retrieval.errors import (
    ErrorCategory,
    RetrievalErrorDetail,
    RetrievalServiceError,
)
from src.applications.tillegal.retrieval.hybrid_models import HybridConfig, HybridRetrievalResponse
from src.applications.tillegal.retrieval.ports import (
    ChunkReader,
    IndexReader,
    PairScorer,
    QueryEmbedder,
    SourceReader,
    SparseRetriever,
)
from src.applications.tillegal.retrieval.reranking_models import RerankConfig
from src.applications.tillegal.retrieval.retriever import LegalRetriever, RetrievalError
from src.applications.tillegal.retrieval.vector_validation import validate_query_vector
from src.core.clock import utc_now
from src.core.identifiers import new_id
from src.integrations.database.repositories.rpc import DatabaseRepositoryError

DEFAULT_SPARSE_INDEX = "vbpl-bm25-unicode-v1"
DEFAULT_DENSE_INDEX = "vbpl-multilingual-e5-small-v1"
_HITS = TypeAdapter(tuple[SparseSearchHit, ...])
_DENSE_HITS = TypeAdapter(tuple[RetrievedEvidence, ...])
_IN_HYBRID_BRANCH: contextvars.ContextVar[bool] = contextvars.ContextVar("_IN_HYBRID_BRANCH", default=False)


class _ChunkRow(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: UUID
    source_document_id: UUID
    document_structure_id: UUID
    chunk_key: StrictStr = Field(min_length=1)
    content: StrictStr = Field(min_length=1)
    content_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    node_id: str | None = None
    block_id: str | None = None
    chunk_type: StrictStr = Field(min_length=1)
    start_offset: int | None = None
    end_offset: int | None = None
    metadata: dict[str, object]


class _SourceRow(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: UUID
    title: StrictStr = Field(min_length=1)
    usage_policy: StrictStr = Field(min_length=1)
    raw_metadata: dict[str, object]
    source_id: str | None = None
    source_record_id: str | None = None
    source_snapshot_id: str | None = None
    source_url: str | None = None
    language: str | None = None
    issued_on: date | None = None
    effective_from: date | None = None
    effective_to: date | None = None
    effect_status_reported: str | None = None


class _SparseIndex(BaseModel):
    """Validate the metadata used for search and compare it across RPC reads."""

    model_config = ConfigDict(extra="ignore", frozen=True, allow_inf_nan=False)

    id: UUID
    index_name: str
    index_version: str
    status: str
    updated_at: datetime
    algorithm: str
    tokenizer: str
    language_config: str
    k1: float = Field(gt=0)
    b: float = Field(ge=0, le=1)
    document_count: int = Field(ge=0)
    total_token_count: int = Field(ge=0)
    average_document_length: float = Field(ge=0)
    metadata: dict[str, object]

    @model_validator(mode="after")
    def aware_timestamp(self) -> Self:
        if self.updated_at.utcoffset() is None:
            raise ValueError("index timestamp must include a timezone")
        return self

    def identity(self) -> IndexIdentity:
        return IndexIdentity.model_validate(self.model_dump(include=set(IndexIdentity.model_fields)))


class _DenseIndex(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True, allow_inf_nan=False)

    id: UUID
    index_name: str
    index_version: str
    status: str
    updated_at: datetime
    provider: str
    model_name: str
    embedding_dimension: int
    distance_metric: str
    metadata: dict[str, object]

    def identity(self) -> IndexIdentity:
        # Preserve the public response schema; model config remains an internal check.
        return IndexIdentity.model_validate(self.model_dump(include=set(IndexIdentity.model_fields)))


def _failure(category: ErrorCategory, code: str, stage: str, message: str) -> RetrievalServiceError:
    return RetrievalServiceError(
        RetrievalErrorDetail(
            category=category,
            code=code,
            stage=stage,
            message=message,
        )
    )


class RetrievalService:
    """Coordinate read-only ports. No retries or cross-mode fallback.

    Pre/post metadata checks detect observed index changes, not a database snapshot.
    The existing repository exception is translated without exposing its message.
    """

    def __init__(
        self,
        sparse_retriever: SparseRetriever,
        chunks: ChunkReader,
        sources: SourceReader,
        indexes: IndexReader,
        tokenizer: Callable[[str], tuple[str, ...]],
        *,
        sparse_index_name: str = DEFAULT_SPARSE_INDEX,
        timeout_seconds: float = 30,
        dense_retriever: LegalRetriever | None = None,
        query_embedder: QueryEmbedder | None = None,
        dense_indexes: IndexReader | None = None,
        dense_index_name: str = DEFAULT_DENSE_INDEX,
        hybrid_config: HybridConfig | None = None,
        rerank_config: RerankConfig | None = None,
        pair_scorer: PairScorer | None = None,
        exact_lookup=None,
        candidate_prefilter_cap=False,
        document_lookup=None,
        context_expansion_config: ContextExpansionConfig | None = None,
    ) -> None:
        if not sparse_index_name.strip() or not 0 < timeout_seconds < float("inf"):
            raise ValueError("index name and finite positive timeout are required")
        self._sparse = sparse_retriever
        self._chunks = chunks
        self._sources = sources
        self._indexes = indexes
        self._tokenizer = tokenizer
        self._index_name = sparse_index_name.strip()
        self._timeout = timeout_seconds
        self._dense = dense_retriever
        self._query_embedder = query_embedder
        self._dense_indexes = dense_indexes
        self._dense_index_name = dense_index_name
        self._hybrid_config = hybrid_config or HybridConfig()
        self._rerank_config = rerank_config or RerankConfig()
        self._pair_scorer = pair_scorer
        self._exact_lookup = exact_lookup
        self._candidate_prefilter_cap = candidate_prefilter_cap
        self._document_lookup = document_lookup
        self._context_expansion_config = context_expansion_config or ContextExpansionConfig()

    async def warmup(self) -> dict[str, bool]:
        """Pre-warm configured local embedding/reranker models off the request path."""
        status: dict[str, bool] = {}
        embedder_warmup = getattr(self._query_embedder, "warmup", None)
        if callable(embedder_warmup):
            status["query_embedder"] = bool(await embedder_warmup())
        scorer_warmup = getattr(self._pair_scorer, "warmup", None)
        if callable(scorer_warmup):
            status["pair_scorer"] = bool(await scorer_warmup())
        return status

    def _effective_timeout(self) -> float:
        """Allow extra headroom on the first cold local-model load to prevent lock-busy cascades."""
        if (
            self._timeout >= 5.0
            and self._query_embedder is not None
            and getattr(self._query_embedder, "is_loaded", True) is False
        ):
            return max(self._timeout, 90.0)
        return self._timeout

    async def search_document(self, request: RetrievalRequest, target) -> DocumentLookupResponse:
        request = RetrievalRequest.model_validate(request)
        if request.purpose != "document_lookup":
            raise ValueError("Document identity lookup requires an explicit request purpose")
        base = {**request.model_dump(), "request_id": new_id(), "query_used": request.query, "retrieved_at": utc_now()}
        try:
            if self._document_lookup is None:
                raise DocumentLookupError("DOCUMENT_LOOKUP_REPOSITORY_UNAVAILABLE")
            async with asyncio.timeout(self._timeout):
                resolved = await self._document_lookup.resolve(target, request)
                if resolved is None:
                    raise DocumentLookupError("DOCUMENT_LOOKUP_NOT_FOUND")
                raw_source, rows, observation = resolved
                if select_document([raw_source], target, request.allowed_usage_policies) is None:
                    raise DocumentLookupError("DOCUMENT_LOOKUP_IDENTITY_MISMATCH")
                source = _SourceRow.model_validate(raw_source)
                binding = DocumentBinding(
                    source_document_id=source.id,
                    document_number=raw_source["document_number"],
                    document_type=raw_source["document_type"],
                    authority=raw_source["issuing_authority"],
                    included_chunks=len(rows),
                    **observation,
                )
                evidence = tuple(
                    self._build_evidence(
                        _ChunkRow.model_validate(row),
                        source,
                        rank,
                        1.0,
                        "DOCUMENT_IDENTITY",
                        request.mode,
                        document_binding=binding,
                    )
                    for rank, row in enumerate(rows, 1)
                )
            warnings = [
                *self._evidence_warnings(evidence),
                RetrievalWarning(
                    code="DOCUMENT_METADATA_NOT_LEGAL_VALIDITY_PROOF",
                    message="Stored identity/content only; reported dates and status are not independently verified.",
                ),
            ]
            if binding.included_chunks < binding.total_chunks:
                warnings.append(
                    RetrievalWarning(
                        code="DOCUMENT_CONTENT_PARTIAL",
                        message="Only the first stored chunks are included; this is not complete document coverage.",
                    )
                )
            return DocumentLookupResponse(
                **base, status="OK", evidence=evidence, document_binding=binding, warnings=tuple(warnings)
            )
        except (
            DocumentLookupError,
            DatabaseRepositoryError,
            TimeoutError,
            RetrievalServiceError,
            ValidationError,
        ) as exc:
            code = (
                str(exc)
                if isinstance(exc, DocumentLookupError)
                else "DOCUMENT_LOOKUP_TIMEOUT"
                if isinstance(exc, TimeoutError)
                else exc.detail.code
                if isinstance(exc, RetrievalServiceError)
                else "DOCUMENT_LOOKUP_CONTRACT_INVALID"
                if isinstance(exc, ValidationError)
                else "DOCUMENT_LOOKUP_READ_FAILED"
            )
            return DocumentLookupResponse(
                **base,
                status="FAILED",
                error=RetrievalErrorDetail(
                    category="TIMEOUT" if isinstance(exc, TimeoutError) else "INCONSISTENT_EVIDENCE",
                    code=code,
                    stage="document_lookup",
                    message="Không tìm thấy nguồn đúng định danh hoặc chưa đọc được nội dung nguồn.",
                ),
            )

    async def search_exact(self, request: RetrievalRequest, target) -> ExactLookupResponse:
        """Resolve only the original explicit locator. A gap remains a failed lookup."""
        request_id = new_id()
        try:
            if target is None:
                raise ExactLookupError("EXACT_LOOKUP_TARGET_UNRESOLVED")
            if self._exact_lookup is None:
                raise ExactLookupError("EXACT_LOOKUP_REPOSITORY_UNAVAILABLE")
            async with asyncio.timeout(self._timeout):
                raw_source, rows, binding_data = await self._exact_lookup.resolve(target, request)
                binding = ExactBinding.model_validate(binding_data)
                source = _SourceRow.model_validate(raw_source)
                self._check_eligibility(source, request)
                evidence = tuple(
                    self._build_evidence(
                        _ChunkRow.model_validate(row), source, rank, 1.0, "EXACT_MATCH", request.mode, binding
                    )
                    for rank, row in enumerate(rows, 1)
                )
            return ExactLookupResponse(
                **request.model_dump(),
                request_id=request_id,
                query_used=request.query,
                selected_index_name=EXACT_LOOKUP_INDEX,
                strategy="structured_exact_v1",
                index=None,
                status="OK",
                exact_binding=binding,
                evidence=evidence,
                warnings=self._evidence_warnings(evidence),
                retrieved_at=utc_now(),
            )
        except ExactLookupError as exc:
            return ExactLookupResponse(
                **request.model_dump(),
                request_id=request_id,
                query_used=request.query,
                selected_index_name=EXACT_LOOKUP_INDEX,
                strategy="structured_exact_v1",
                index=None,
                status="FAILED",
                error=RetrievalErrorDetail(
                    category="INCONSISTENT_EVIDENCE",
                    code=str(exc),
                    stage="exact_lookup",
                    message="Exact provision evidence is incomplete or unresolved.",
                ),
                retrieved_at=utc_now(),
            )
        except (DatabaseRepositoryError, TimeoutError, RetrievalServiceError, ValidationError) as exc:
            code = "EXACT_LOOKUP_READ_FAILED"
            if isinstance(exc, RetrievalServiceError):
                code = exc.detail.code
            return ExactLookupResponse(
                **request.model_dump(),
                request_id=request_id,
                query_used=request.query,
                selected_index_name=EXACT_LOOKUP_INDEX,
                strategy="structured_exact_v1",
                index=None,
                status="FAILED",
                error=RetrievalErrorDetail(
                    category="DATABASE_FAILURE"
                    if isinstance(exc, DatabaseRepositoryError)
                    else "TIMEOUT"
                    if isinstance(exc, TimeoutError)
                    else "INCONSISTENT_EVIDENCE",
                    code=code,
                    stage="exact_lookup",
                    message="Exact provision lookup could not finish.",
                ),
                retrieved_at=utc_now(),
            )

    async def search(self, request: RetrievalRequest) -> RetrievalResponse | HybridRetrievalResponse:
        """Return a classified outcome; malformed requests never invoke dependencies."""
        response = await self._search_core(request)
        if not _IN_HYBRID_BRANCH.get() and response.status == "OK" and self._context_expansion_config.enabled:
            expanded = await expand_retrieval_context(response, self._chunks, self._context_expansion_config)
            if expanded:
                response = response.model_copy(update={"expanded_evidence": expanded})
        return response

    async def _search_core(self, request: RetrievalRequest) -> RetrievalResponse | HybridRetrievalResponse:
        request = RetrievalRequest.model_validate(request)
        if request.purpose != "current_advice":
            raise ValueError("Use search_document with an explicit original document target")
        effective_timeout = self._effective_timeout()
        if request.mode == RetrievalMode.HYBRID:

            async def run_branch(sub_request: RetrievalRequest) -> RetrievalResponse:
                token = _IN_HYBRID_BRANCH.set(True)
                try:
                    return await self.search(sub_request)
                finally:
                    _IN_HYBRID_BRANCH.reset(token)

            async def run_hybrid(branch_request: RetrievalRequest) -> HybridRetrievalResponse:
                return await search_hybrid(
                    branch_request,
                    run_branch=run_branch,
                    sparse_indexes=self._indexes,
                    dense_indexes=self._dense_indexes,
                    sparse_index_name=self._index_name,
                    dense_index_name=self._dense_index_name,
                    dense_configured=self._dense is not None and self._query_embedder is not None,
                    config=self._hybrid_config,
                    timeout_seconds=effective_timeout,
                )

            if self._rerank_config.enabled:
                return await search_reranked(
                    request,
                    run_hybrid=run_hybrid,
                    scorer=self._pair_scorer,
                    config=self._rerank_config,
                    sparse_indexes=self._indexes,
                    dense_indexes=self._dense_indexes,
                    hybrid_config=self._hybrid_config,
                )
            return await run_hybrid(request)
        request_id = new_id()
        index: _SparseIndex | _DenseIndex | None = None
        evidence: tuple[UnifiedEvidence, ...] = ()
        error: RetrievalErrorDetail | None = None
        stage = "validation"
        try:
            if request.mode == RetrievalMode.DENSE and (
                self._dense is None or self._query_embedder is None or self._dense_indexes is None
            ):
                raise _failure(
                    ErrorCategory.CONFIGURATION_ERROR,
                    "MODE_NOT_CONFIGURED",
                    stage,
                    "Dense retrieval requires a local query encoder and read adapters.",
                )
            async with asyncio.timeout(effective_timeout):
                if request.mode == RetrievalMode.BM25:
                    stage = "preprocessing"
                    terms = self._prepare_sparse_terms(request.query.strip())
                    stage = "index_preflight"
                    index = await self._read_and_validate_index()
                    stage = "search"
                    hits = await self._search_sparse(request, terms)
                    stage = "hydration"
                    evidence = await self._hydrate_sparse_hits(hits, request)
                    stage = "index_postflight"
                    await self._check_index_unchanged(index)
                else:
                    stage = "index_preflight"
                    index = await self._read_dense_index()
                    stage = "encoding"
                    vector = await self._query_embedder.encode_query(request.query.strip())
                    try:
                        vector = validate_query_vector(vector)
                    except (TypeError, ValueError) as failure:
                        raise _failure(
                            ErrorCategory.MODEL_UNAVAILABLE,
                            "INVALID_EMBEDDING",
                            stage,
                            "Query encoder returned an invalid normalized vector.",
                        ) from failure
                    stage = "search"
                    dense_hits = await self._dense.search(
                        VectorSearchRequest(
                            dense_index_name=self._dense_index_name,
                            query_embedding=vector,
                            top_k=request.top_k,
                            as_of_date=request.as_of_date,
                            allowed_usage_policies=request.allowed_usage_policies,
                        )
                    )
                    stage = "hydration"
                    evidence = await self._map_dense_evidence(dense_hits, request, index)
                    stage = "index_postflight"
                    await self._check_dense_index_unchanged(index)
        except RetrievalServiceError as failure:
            error = failure.detail
        except TimeoutError:
            error = RetrievalErrorDetail(
                category=ErrorCategory.TIMEOUT,
                code="RETRIEVAL_TIMEOUT",
                stage=stage,
                message="Retrieval exceeded its deadline.",
                retryable=True,
            )
        except (DatabaseRepositoryError, RetrievalError) as failure:
            details = getattr(failure, "diagnostic", {})
            invalid_response = isinstance(failure.__cause__, ValidationError)
            error = RetrievalErrorDetail(
                category=ErrorCategory.INCONSISTENT_EVIDENCE if invalid_response else ErrorCategory.DATABASE_FAILURE,
                code="INVALID_REPOSITORY_RESPONSE"
                if invalid_response
                else "DATABASE_" + details["category"]
                if details.get("category")
                else "DATABASE_READ_FAILED",
                stage=stage,
                message="Repository returned invalid data." if invalid_response else "Database read failed.",
                retryable=bool(details.get("transient_hint")),
            )
        return RetrievalResponse(
            **request.model_dump(),
            request_id=request_id,
            query_used=request.query.strip(),
            selected_index_name=self._index_name if request.mode == RetrievalMode.BM25 else self._dense_index_name,
            index=index.identity() if index is not None else None,
            status="FAILED" if error else "OK" if evidence else "NO_MATCH",
            evidence=() if error else evidence,
            warnings=()
            if error
            else (
                *self._evidence_warnings(evidence),
                *(
                    (
                        RetrievalWarning(
                            code="BM25_PREFILTER_CANDIDATE_CAP",
                            message=(
                                "Shared RPC caps scored candidates before eligibility filtering; "
                                "exhaustive eligible recall is not guaranteed."
                            ),
                        ),
                    )
                    if self._candidate_prefilter_cap and request.mode == RetrievalMode.BM25
                    else ()
                ),
            ),
            error=error,
            retrieved_at=utc_now(),
        )

    def _prepare_sparse_terms(self, query: str) -> tuple[str, ...]:
        """Use the injected indexing tokenizer, without introducing a second tokenizer."""
        terms = tuple(dict.fromkeys(self._tokenizer(query)))
        if not terms:
            raise _failure(
                ErrorCategory.INVALID_REQUEST,
                "EMPTY_TERMS",
                "preprocessing",
                "Query does not contain searchable tokens.",
            )
        return terms

    async def _search_sparse(self, request: RetrievalRequest, terms: tuple[str, ...]) -> tuple[SparseSearchHit, ...]:
        """Pass explicit filters to the existing sparse port, preserving rank and score."""
        raw_hits = await self._sparse.search(
            SparseSearchRequest(
                sparse_index_name=self._index_name,
                terms=terms,
                top_k=request.top_k,
                as_of_date=request.as_of_date,
                allowed_usage_policies=request.allowed_usage_policies,
            )
        )
        try:
            hits = _HITS.validate_python(raw_hits)
        except ValidationError as error:
            raise _failure(
                ErrorCategory.INCONSISTENT_EVIDENCE, "INVALID_HITS", "search", "Sparse search returned invalid hits."
            ) from error
        if len(hits) > request.top_k or any(a.score < b.score for a, b in zip(hits, hits[1:])):
            raise _failure(
                ErrorCategory.INCONSISTENT_EVIDENCE,
                "INVALID_RANKING",
                "search",
                "Sparse search returned an invalid ranking.",
            )
        return hits

    async def _hydrate_sparse_hits(
        self,
        hits: tuple[SparseSearchHit, ...],
        request: RetrievalRequest,
    ) -> tuple[UnifiedEvidence, ...]:
        """Batch chunks, memoize sources per request, then reconstruct original hit order."""
        if not hits:
            return ()
        ids = tuple(hit.retrieval_chunk_id for hit in hits)
        if len(set(ids)) != len(ids):
            raise _failure(
                ErrorCategory.INCONSISTENT_EVIDENCE,
                "DUPLICATE_HITS",
                "hydration",
                "Sparse search returned duplicate chunk identities.",
            )
        rows = await self._chunks.get_by_ids(ids)
        try:
            chunks = tuple(_ChunkRow.model_validate(row) for row in rows)
        except ValidationError as error:
            raise _failure(
                ErrorCategory.INCONSISTENT_EVIDENCE, "INVALID_CHUNK", "hydration", "Stored chunk data is invalid."
            ) from error
        by_id = {chunk.id: chunk for chunk in chunks}
        if len(by_id) != len(chunks) or set(by_id) != set(ids):
            raise _failure(
                ErrorCategory.INCONSISTENT_EVIDENCE,
                "CHUNK_IDENTITY_MISMATCH",
                "hydration",
                "Hydration returned missing, duplicate or unexpected chunks.",
            )
        sources: dict[UUID, _SourceRow] = {}
        evidence = []
        for rank, hit in enumerate(hits, 1):
            chunk = by_id[hit.retrieval_chunk_id]
            source_id = chunk.source_document_id
            if source_id not in sources:
                raw = await self._sources.get(source_id)
                if raw is None:
                    raise _failure(
                        ErrorCategory.INCONSISTENT_EVIDENCE,
                        "SOURCE_MISSING",
                        "hydration",
                        "A retrieved chunk has no source document.",
                    )
                try:
                    source = _SourceRow.model_validate(raw)
                except ValidationError as error:
                    raise _failure(
                        ErrorCategory.INCONSISTENT_EVIDENCE,
                        "INVALID_SOURCE",
                        "hydration",
                        "Source document metadata is invalid.",
                    ) from error
                if source.id != source_id:
                    raise _failure(
                        ErrorCategory.INCONSISTENT_EVIDENCE,
                        "SOURCE_IDENTITY_MISMATCH",
                        "hydration",
                        "Source document identity does not match its chunk.",
                    )
                self._check_eligibility(source, request)
                sources[source_id] = source
            evidence.append(self._make_evidence(chunk, sources[source_id], hit, rank))
        return tuple(evidence)

    @staticmethod
    def _check_eligibility(source: _SourceRow, request: RetrievalRequest) -> None:
        """Reapply the SQL's inclusive filters to the source observed during hydration."""
        if (
            source.effective_from is not None
            and source.effective_to is not None
            and source.effective_to < source.effective_from
        ):
            raise _failure(
                ErrorCategory.INCONSISTENT_EVIDENCE,
                "INVALID_EFFECTIVE_DATES",
                "hydration",
                "Source document dates are inconsistent.",
            )
        if (
            source.usage_policy not in request.allowed_usage_policies
            or (source.effective_from is not None and source.effective_from > request.as_of_date)
            or (source.effective_to is not None and source.effective_to <= request.as_of_date)
        ):
            raise _failure(
                ErrorCategory.INCONSISTENT_EVIDENCE,
                "ELIGIBILITY_CHANGED",
                "hydration",
                "Hydrated source no longer satisfies the requested filters.",
            )

    @staticmethod
    def _make_evidence(chunk: _ChunkRow, source: _SourceRow, hit: SparseSearchHit, rank: int) -> UnifiedEvidence:
        return RetrievalService._build_evidence(chunk, source, rank, hit.score, "BM25", RetrievalMode.BM25)

    @staticmethod
    def _build_evidence(chunk, source, rank, score, score_kind, mode, exact_binding=None, document_binding=None):
        """Check ownership and the stored content digest."""
        if chunk.source_document_id != source.id:
            raise _failure(
                ErrorCategory.INCONSISTENT_EVIDENCE,
                "SOURCE_ID_MISMATCH",
                "hydration",
                "Chunk and source identities differ.",
            )
        digest = hashlib.sha256(chunk.content.encode("utf-8")).hexdigest()
        if digest != chunk.content_sha256:
            raise _failure(
                ErrorCategory.INCONSISTENT_EVIDENCE,
                "CONTENT_HASH_MISMATCH",
                "hydration",
                "Stored chunk content does not match its SHA-256.",
            )
        try:
            return UnifiedEvidence(
                **chunk.model_dump(exclude={"id", "metadata"}),
                **source.model_dump(exclude={"id", "raw_metadata"}),
                retrieval_chunk_id=chunk.id,
                chunk_metadata=chunk.metadata,
                source_metadata={
                    **source.raw_metadata,
                    **(
                        {
                            "document_lookup_scope": {
                                **document_binding.model_dump(mode="json"),
                                "role": "DOCUMENT_DESCRIPTION_ONLY",
                                "selection": "source_scoped_lexical_v1",
                                "omissions": "Unselected passages and later legal lineage are not verified",
                            }
                        }
                        if document_binding
                        else {}
                    ),
                },
                hash_check="MATCHED_STORED",
                rank=rank,
                raw_score=score,
                score_kind=score_kind,
                exact_binding=exact_binding,
                document_binding=document_binding,
                evidence_role="DOCUMENT_DESCRIPTION_ONLY" if document_binding else "CURRENT_ADVICE_CANDIDATE",
                retrieval_method=mode,
            )
        except ValidationError as error:
            raise _failure(
                ErrorCategory.INCONSISTENT_EVIDENCE,
                "INVALID_EVIDENCE",
                "hydration",
                "Retrieved evidence violates its content or metadata contract.",
            ) from error

    @staticmethod
    def _evidence_warnings(evidence: tuple[UnifiedEvidence, ...]) -> tuple[RetrievalWarning, ...]:
        """Report missing optional locators/dates without synthesizing replacement values."""
        warnings = []
        for item in evidence:
            if not item.source_url:
                warnings.append(
                    RetrievalWarning(
                        code="SOURCE_URL_MISSING",
                        message="Source URL is unavailable.",
                        retrieval_chunk_id=item.retrieval_chunk_id,
                    )
                )
            if item.effective_from is None or item.effective_to is None:
                warnings.append(
                    RetrievalWarning(
                        code="TEMPORAL_METADATA_INCOMPLETE",
                        message="Effective dates are partly unspecified; legal applicability has not been evaluated.",
                        retrieval_chunk_id=item.retrieval_chunk_id,
                    )
                )
        return tuple(warnings)

    async def _read_and_validate_index(self) -> _SparseIndex:
        row = await self._indexes.get_index(self._index_name)
        if row is None:
            raise _failure(
                ErrorCategory.INDEX_UNAVAILABLE,
                "INDEX_NOT_FOUND",
                "index_preflight",
                "Configured sparse index does not exist.",
            )
        try:
            index = _SparseIndex.model_validate(row)
        except ValidationError as error:
            raise _failure(
                ErrorCategory.CONFIGURATION_ERROR,
                "INVALID_INDEX_METADATA",
                "index_preflight",
                "Sparse index metadata is invalid.",
            ) from error
        if index.index_name != self._index_name or (
            index.algorithm,
            index.tokenizer,
            index.index_version,
            index.language_config,
        ) != ("BM25", "unicode-nfc-lower-v1", "v1", "simple"):
            raise _failure(
                ErrorCategory.CONFIGURATION_ERROR,
                "INDEX_INCOMPATIBLE",
                "index_preflight",
                "Sparse index configuration is incompatible with this tokenizer.",
            )
        if index.status != "READY":
            raise _failure(
                ErrorCategory.INDEX_UNAVAILABLE, "INDEX_NOT_READY", "index_preflight", "Sparse index is not READY."
            )
        if index.document_count == 0 or index.average_document_length <= 0:
            raise _failure(
                ErrorCategory.INDEX_UNAVAILABLE,
                "INDEX_EMPTY",
                "index_preflight",
                "Sparse index has no searchable corpus statistics.",
            )
        return index

    async def _check_index_unchanged(self, before: _SparseIndex) -> None:
        """Read again without refreshing or writing index state."""
        row = await self._indexes.get_index(self._index_name)
        try:
            after = _SparseIndex.model_validate(row)
        except ValidationError as error:
            raise _failure(
                ErrorCategory.INDEX_UNAVAILABLE,
                "INDEX_CHANGED_DURING_SEARCH",
                "index_postflight",
                "Sparse index disappeared or changed during retrieval.",
            ) from error
        if after != before:
            raise _failure(
                ErrorCategory.INDEX_UNAVAILABLE,
                "INDEX_CHANGED_DURING_SEARCH",
                "index_postflight",
                "Sparse index changed during retrieval; retry the complete request.",
            )

    async def _read_dense_index(self) -> _DenseIndex:
        row = await self._dense_indexes.get_index(self._dense_index_name)
        if row is None:
            raise _failure(
                ErrorCategory.INDEX_UNAVAILABLE,
                "INDEX_NOT_FOUND",
                "index_preflight",
                "Configured dense index does not exist.",
            )
        try:
            index = _DenseIndex.model_validate(row)
            if index.updated_at.utcoffset() is None:
                raise ValueError("missing index timezone")
        except (ValidationError, ValueError) as error:
            raise _failure(
                ErrorCategory.CONFIGURATION_ERROR,
                "INVALID_INDEX_METADATA",
                "index_preflight",
                "Dense index metadata is invalid.",
            ) from error
        if (
            (
                index.index_name,
                index.index_version,
                index.provider,
                index.model_name,
                index.embedding_dimension,
                index.distance_metric,
            )
            != (self._dense_index_name, "v1", "sentence-transformers", "intfloat/multilingual-e5-small", 384, "cosine")
            or index.metadata.get("normalized") is not True
            or (index.metadata.get("passage_prefix"), index.metadata.get("query_prefix")) != ("passage: ", "query: ")
        ):
            raise _failure(
                ErrorCategory.CONFIGURATION_ERROR,
                "INDEX_INCOMPATIBLE",
                "index_preflight",
                "Dense index does not match the E5 query-encoding contract.",
            )
        if index.status != "READY":
            raise _failure(
                ErrorCategory.INDEX_UNAVAILABLE, "INDEX_NOT_READY", "index_preflight", "Dense index is not READY."
            )
        return index

    async def _check_dense_index_unchanged(self, before: _DenseIndex) -> None:
        row = await self._dense_indexes.get_index(self._dense_index_name)
        try:
            after = _DenseIndex.model_validate(row)
        except ValidationError as error:
            raise _failure(
                ErrorCategory.INDEX_UNAVAILABLE,
                "INDEX_CHANGED_DURING_SEARCH",
                "index_postflight",
                "Dense index disappeared or changed during retrieval.",
            ) from error
        if before != after:
            raise _failure(
                ErrorCategory.INDEX_UNAVAILABLE,
                "INDEX_CHANGED_DURING_SEARCH",
                "index_postflight",
                "Dense index changed during retrieval; retry the complete request.",
            )

    async def _map_dense_evidence(
        self,
        raw_hits: tuple[RetrievedEvidence, ...],
        request: RetrievalRequest,
        index: _DenseIndex,
    ) -> tuple[UnifiedEvidence, ...]:
        """Preserve RPC ranking and verify content against stored chunks before returning it.

        The existing vector RPC omits content_sha256. One batch chunk read permits
        MATCHED_STORED semantics without modifying SQL or trusting a payload-only digest.
        """
        try:
            hits = _DENSE_HITS.validate_python(raw_hits)
        except ValidationError as error:
            raise _failure(
                ErrorCategory.INCONSISTENT_EVIDENCE,
                "INVALID_DENSE_HITS",
                "hydration",
                "Vector search returned malformed evidence.",
            ) from error
        if not hits:
            return ()
        ids = tuple(hit.retrieval_chunk_id for hit in hits)
        if (
            len(set(ids)) != len(ids)
            or len(hits) > request.top_k
            or any(a.similarity < b.similarity for a, b in zip(hits, hits[1:]))
            or any(abs(hit.similarity) > 1.000001 or hit.dense_index_id != index.id for hit in hits)
        ):
            raise _failure(
                ErrorCategory.INCONSISTENT_EVIDENCE,
                "INVALID_DENSE_RANKING",
                "hydration",
                "Dense ranking, index identity or similarity is invalid.",
            )
        rows = await self._chunks.get_by_ids(ids)
        try:
            chunks = tuple(_ChunkRow.model_validate(row) for row in rows)
        except ValidationError as error:
            raise _failure(
                ErrorCategory.INCONSISTENT_EVIDENCE, "INVALID_CHUNK", "hydration", "Stored chunk data is invalid."
            ) from error
        by_id = {chunk.id: chunk for chunk in chunks}
        if len(by_id) != len(chunks) or set(by_id) != set(ids):
            raise _failure(
                ErrorCategory.INCONSISTENT_EVIDENCE,
                "CHUNK_IDENTITY_MISMATCH",
                "hydration",
                "Dense integrity verification found missing or changed chunks.",
            )
        fields = {
            "source_document_id",
            "document_structure_id",
            "chunk_key",
            "content",
            "node_id",
            "block_id",
            "chunk_type",
            "start_offset",
            "end_offset",
        }
        result = []
        for rank, hit in enumerate(hits, 1):
            chunk = by_id[hit.retrieval_chunk_id]
            if (
                chunk.model_dump(include=fields) != hit.model_dump(include=fields)
                or chunk.metadata != hit.chunk_metadata
            ):
                raise _failure(
                    ErrorCategory.INCONSISTENT_EVIDENCE,
                    "DENSE_CHUNK_CHANGED",
                    "hydration",
                    "Vector evidence differs from the stored chunk observed during verification.",
                )
            digest = hashlib.sha256(hit.content.encode("utf-8")).hexdigest()
            if digest != chunk.content_sha256:
                raise _failure(
                    ErrorCategory.INCONSISTENT_EVIDENCE,
                    "CONTENT_HASH_MISMATCH",
                    "hydration",
                    "Dense evidence content does not match its stored SHA-256.",
                )
            try:
                source = _SourceRow.model_validate(
                    {**hit.model_dump(), "id": hit.source_document_id, "raw_metadata": hit.source_metadata}
                )
                self._check_eligibility(source, request)
                result.append(
                    UnifiedEvidence(
                        **hit.model_dump(exclude={"similarity", "dense_index_id"}),
                        content_sha256=digest,
                        hash_check="MATCHED_STORED",
                        rank=rank,
                        raw_score=hit.similarity,
                        score_kind="COSINE_SIMILARITY",
                        retrieval_method=RetrievalMode.DENSE,
                    )
                )
            except ValidationError as error:
                raise _failure(
                    ErrorCategory.INCONSISTENT_EVIDENCE,
                    "INVALID_EVIDENCE",
                    "hydration",
                    "Dense evidence violates its source or content contract.",
                ) from error
        return tuple(result)
