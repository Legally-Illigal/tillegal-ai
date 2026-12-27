"""Parallel orchestration of retrieval branches with safe BM25 fallback when Dense is unavailable."""

import asyncio
import logging
from collections.abc import Awaitable, Callable

from pydantic import ValidationError

from src.applications.tillegal.retrieval.contracts import (
    IndexIdentity,
    RetrievalMode,
    RetrievalRequest,
    RetrievalResponse,
    RetrievalWarning,
)
from src.applications.tillegal.retrieval.errors import ErrorCategory, RetrievalErrorDetail, RetrievalServiceError
from src.applications.tillegal.retrieval.hybrid_models import (
    BranchObservation,
    FusionMetadata,
    HybridConfig,
    HybridRetrievalResponse,
)
from src.applications.tillegal.retrieval.ports import IndexReader
from src.applications.tillegal.retrieval.rank_fusion import FusionResult, reciprocal_rank_fusion
from src.core.clock import utc_now
from src.core.identifiers import new_id
from src.framework.observability.events import log_event
from src.integrations.database.repositories.rpc import DatabaseRepositoryError

# Operational Dense unavailability codes eligible for graceful BM25 fallback.
# Integrity / policy / database / malformed-embedding errors still fail closed.
DENSE_FALLBACK_ERROR_CODES = frozenset(
    {
        "MODE_NOT_CONFIGURED",
        "MODEL_NOT_PROVISIONED",
        "MODEL_LOAD_FAILED",
        "MODEL_BUSY",
    }
)


def _invalid_context() -> RetrievalServiceError:
    """Reject backend responses that belong to a different query/filter/index context."""
    return RetrievalServiceError(
        RetrievalErrorDetail(
            category=ErrorCategory.INCONSISTENT_EVIDENCE,
            code="BRANCH_CONTEXT_MISMATCH",
            stage="validation",
            message="A backend returned a different retrieval context.",
        )
    )


def _validate_context(response: RetrievalResponse, expected: RetrievalRequest, index_name: str) -> None:
    """Require exact request semantics and a READY observation for valid branch outcomes."""
    for field in RetrievalRequest.model_fields:
        if getattr(response, field) != getattr(expected, field):
            raise _invalid_context()
    if response.query_used != expected.query.strip() or response.selected_index_name != index_name:
        raise _invalid_context()
    if response.status != "FAILED" and (
        response.index is None or response.index.status != "READY" or response.index.index_name != index_name
    ):
        raise _invalid_context()


async def _check_closing_index(reader: IndexReader, observed: IndexIdentity) -> None:
    """Extend index observations across the complete Hybrid attempt, without any writes.

    Existing branches already compare complete internal index metadata. This extra
    read detects later identity/version/status/updated_at changes between branches;
    neither check creates a transaction snapshot or an immutable corpus identity.
    """
    row = await reader.get_index(observed.index_name)
    try:
        current = IndexIdentity.model_validate(
            {key: value for key, value in (row or {}).items() if key in IndexIdentity.model_fields}
        )
    except ValidationError as error:
        raise RetrievalServiceError(
            RetrievalErrorDetail(
                category=ErrorCategory.INDEX_UNAVAILABLE,
                code="INDEX_CHANGED_DURING_HYBRID",
                stage="index_postflight",
                message="An index disappeared or changed during Hybrid retrieval.",
            )
        ) from error
    if current != observed:
        raise RetrievalServiceError(
            RetrievalErrorDetail(
                category=ErrorCategory.INDEX_UNAVAILABLE,
                code="INDEX_CHANGED_DURING_HYBRID",
                stage="index_postflight",
                message="An index changed after its branch completed.",
            )
        )


async def search_hybrid(
    request: RetrievalRequest,
    *,
    run_branch: Callable[[RetrievalRequest], Awaitable[RetrievalResponse]],
    sparse_indexes: IndexReader,
    dense_indexes: IndexReader | None,
    sparse_index_name: str,
    dense_index_name: str,
    dense_configured: bool,
    config: HybridConfig,
    timeout_seconds: float,
) -> HybridRetrievalResponse:
    """Run BM25 and Dense branches in parallel; fall back cleanly to BM25 when Dense is unavailable."""
    if request.mode != RetrievalMode.HYBRID:
        raise ValueError("Hybrid orchestration requires a hybrid request")
    branches: list[BranchObservation] = []
    responses: list[RetrievalResponse] = []
    fused = FusionResult((), ())
    error: RetrievalErrorDetail | None = None
    fallback_reason: str | None = None
    stage = "configuration"
    failure_policy = "FALLBACK_BM25" if config.fallback_to_bm25 else "STRICT"
    try:
        bm25_request = RetrievalRequest.model_validate(
            {
                **request.model_dump(),
                "mode": RetrievalMode.BM25,
                "top_k": config.bm25_candidates,
            }
        )
        async with asyncio.timeout(timeout_seconds):
            if not dense_configured or dense_indexes is None:
                if not config.fallback_to_bm25:
                    raise RetrievalServiceError(
                        RetrievalErrorDetail(
                            category=ErrorCategory.CONFIGURATION_ERROR,
                            code="MODE_NOT_CONFIGURED",
                            stage=stage,
                            message="Hybrid requires both existing branches and a local Dense query encoder.",
                        )
                    )
                fallback_reason = "DENSE_NOT_CONFIGURED"
                log_event(
                    "hybrid_dense_fallback_to_bm25",
                    component="retrieval.hybrid",
                    level=logging.WARNING,
                    reason=fallback_reason,
                )
                stage = "bm25"
                bm25_response = await run_branch(bm25_request)
                _validate_context(bm25_response, bm25_request, sparse_index_name)
                branches.append(
                    BranchObservation(
                        backend="bm25",
                        status=bm25_response.status,
                        requested_candidates=config.bm25_candidates,
                        returned_candidates=len(bm25_response.evidence),
                        index=bm25_response.index,
                        error=bm25_response.error,
                    )
                )
                responses.append(bm25_response)
                if bm25_response.error is not None:
                    raise RetrievalServiceError(
                        bm25_response.error.model_copy(update={"stage": f"bm25.{bm25_response.error.stage}"})
                    )
                stage = "index_postflight"
                if bm25_response.index is None:
                    raise _invalid_context()
                await _check_closing_index(sparse_indexes, bm25_response.index)
                stage = "fusion"
                fused = reciprocal_rank_fusion(
                    bm25_response.evidence, (), k=config.rrf_k, top_k=request.top_k
                )
            else:
                dense_request = RetrievalRequest.model_validate(
                    {
                        **request.model_dump(),
                        "mode": RetrievalMode.DENSE,
                        "top_k": config.dense_candidates,
                    }
                )
                stage = "parallel"
                bm25_response, dense_response = await asyncio.gather(
                    run_branch(bm25_request),
                    run_branch(dense_request),
                )
                stage = "bm25"
                _validate_context(bm25_response, bm25_request, sparse_index_name)
                branches.append(
                    BranchObservation(
                        backend="bm25",
                        status=bm25_response.status,
                        requested_candidates=config.bm25_candidates,
                        returned_candidates=len(bm25_response.evidence),
                        index=bm25_response.index,
                        error=bm25_response.error,
                    )
                )
                responses.append(bm25_response)
                if bm25_response.error is not None:
                    raise RetrievalServiceError(
                        bm25_response.error.model_copy(update={"stage": f"bm25.{bm25_response.error.stage}"})
                    )

                stage = "dense"
                _validate_context(dense_response, dense_request, dense_index_name)
                branches.append(
                    BranchObservation(
                        backend="dense",
                        status=dense_response.status,
                        requested_candidates=config.dense_candidates,
                        returned_candidates=len(dense_response.evidence),
                        index=dense_response.index,
                        error=dense_response.error,
                    )
                )
                responses.append(dense_response)
                if dense_response.error is not None:
                    if config.fallback_to_bm25 and dense_response.error.code in DENSE_FALLBACK_ERROR_CODES:
                        fallback_reason = dense_response.error.code
                        log_event(
                            "hybrid_dense_fallback_to_bm25",
                            component="retrieval.hybrid",
                            level=logging.WARNING,
                            reason=fallback_reason,
                        )
                        stage = "index_postflight"
                        if bm25_response.index is None:
                            raise _invalid_context()
                        await _check_closing_index(sparse_indexes, bm25_response.index)
                        stage = "fusion"
                        fused = reciprocal_rank_fusion(
                            bm25_response.evidence, (), k=config.rrf_k, top_k=request.top_k
                        )
                    else:
                        raise RetrievalServiceError(
                            dense_response.error.model_copy(update={"stage": f"dense.{dense_response.error.stage}"})
                        )
                else:
                    stage = "index_postflight"
                    if bm25_response.index is None or dense_response.index is None:
                        raise _invalid_context()
                    await asyncio.gather(
                        _check_closing_index(sparse_indexes, bm25_response.index),
                        _check_closing_index(dense_indexes, dense_response.index),
                    )
                    stage = "fusion"
                    fused = reciprocal_rank_fusion(
                        bm25_response.evidence, dense_response.evidence, k=config.rrf_k, top_k=request.top_k
                    )
    except RetrievalServiceError as failure:
        error = failure.detail
    except TimeoutError:
        error = RetrievalErrorDetail(
            category=ErrorCategory.TIMEOUT,
            code="HYBRID_TIMEOUT",
            stage=stage,
            message="Hybrid retrieval exceeded its total deadline.",
            retryable=True,
        )
    except DatabaseRepositoryError:
        error = RetrievalErrorDetail(
            category=ErrorCategory.DATABASE_FAILURE,
            code="DATABASE_READ_FAILED",
            stage=stage,
            message="Hybrid closing index verification failed.",
        )
    warnings = []
    if error is None:
        returned_ids = {item.retrieval_chunk_id for item in fused.evidence}
        for response in responses:
            if response.status == "FAILED":
                continue
            for warning in response.warnings:
                if warning.retrieval_chunk_id is not None and warning.retrieval_chunk_id not in returned_ids:
                    continue
                if warning not in warnings:
                    warnings.append(warning)
        if fallback_reason is not None:
            warnings.append(
                RetrievalWarning(
                    code="HYBRID_FALLBACK_TO_BM25",
                    message=f"Dense retrieval unavailable ({fallback_reason}); fell back to BM25 results.",
                )
            )
    return HybridRetrievalResponse(
        **request.model_dump(),
        request_id=new_id(),
        query_used=request.query.strip(),
        selected_index_name="hybrid",
        index=None,
        status="FAILED" if error else "OK" if fused.evidence else "NO_MATCH",
        evidence=() if error else fused.evidence,
        warnings=tuple(warnings),
        error=error,
        retrieved_at=utc_now(),
        fusion=FusionMetadata(
            failure_policy=failure_policy,
            execution="PARALLEL",
            fallback_reason=fallback_reason if error is None else None,
            config=config,
            branches=tuple(branches),
            ranking=() if error else fused.ranking,
        ),
    )
