"""Execute a QueryPlan against the application RetrievalService."""

import asyncio
import re
import unicodedata
from collections.abc import Sequence
from datetime import date
from typing import Literal, TypedDict
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, field_validator

from src.application.services.retrieval_service import RetrievalService
from src.applications.tillegal.agents.query.agent import QueryPlan
from src.applications.tillegal.agents.query.context import parse_context
from src.applications.tillegal.agents.query.document import document_question, number_key, text_key
from src.applications.tillegal.agents.query.exact import exact_target, normalized
from src.applications.tillegal.agents.search.schemas import AggregatedEvidence, EvidenceOccurrence
from src.applications.tillegal.agents.search.temporal_evidence import advice_evidence
from src.applications.tillegal.retrieval.contracts import (
    DocumentLookupResponse,
    ExactLookupResponse,
    RetrievalMode,
    RetrievalRequest,
    RetrievalResponse,
    UnifiedEvidence,
)
from src.applications.tillegal.retrieval.errors import RetrievalErrorDetail, RetrievalServiceError
from src.core.clock import utc_now


class SearchOptions(BaseModel):
    """Trusted execution context, explicitly supplied by the application."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    mode: RetrievalMode
    top_k: StrictInt = Field(ge=1, le=50)
    as_of_date: date
    allowed_usage_policies: tuple[StrictStr, ...] = Field(min_length=1)

    @field_validator("allowed_usage_policies")
    @classmethod
    def nonblank_policies(cls, values: tuple[str, ...]) -> tuple[str, ...]:
        if any(not value.strip() for value in values):
            raise ValueError("Policies must not be blank")
        return tuple(dict.fromkeys(value.strip() for value in values))


class SearchState(TypedDict):
    plan: dict
    requests: tuple[RetrievalRequest, ...]
    responses: tuple[ExactLookupResponse | DocumentLookupResponse | RetrievalResponse, ...]
    status: Literal["CLARIFICATION_REQUIRED", "COMPLETED", "FAILED"]
    completeness: Literal["NOT_STARTED", "COMPLETE", "PARTIAL", "FAILED"]
    evidence: tuple[AggregatedEvidence, ...]
    warnings: tuple[str, ...]
    errors: tuple[RetrievalErrorDetail, ...]
    skipped_subqueries: tuple[int, ...]
    executed_searches: int


def _finish(
    plan: dict,
    requests: Sequence[RetrievalRequest],
    responses: Sequence[RetrievalResponse],
    *,
    total: int,
    calls: int,
    clarification: bool = False,
) -> SearchState:
    """Group only byte-equivalent source payloads, excluding query-local rank/score."""
    parsed = QueryPlan.model_validate(plan)
    objective_links = {item.query_index: tuple(item.issue_indices) for item in parsed.search_objectives}
    grouped: dict[str, tuple[UnifiedEvidence, list[EvidenceOccurrence]]] = {}
    warnings = [warning.code for response in responses for warning in response.warnings]
    identities: dict[str, set[str]] = {}
    explicit_lookup = parsed.intent == "quote_lookup" and any(
        ref.kind == "document" for ref in parse_context(unicodedata.normalize("NFC", parsed.original))[0]
    )
    for response_index, response in enumerate(responses):
        if (
            requests[response_index].purpose == "document_lookup"
            and response.status == "OK"
            and not isinstance(response, DocumentLookupResponse)
        ):
            raise ValueError("Document lookup cannot be replaced by ranked topic evidence")
        if isinstance(response, DocumentLookupResponse) and response.status == "OK":
            parsed_document = document_question(parsed.original)
            binding = response.document_binding
            if (
                parsed_document is None
                or binding is None
                or (
                    parsed.subqueries[response_index].purpose != "document_lookup"
                    or requests[response_index].purpose != "document_lookup"
                    or number_key(binding.document_number) != number_key(parsed_document[0].number)
                    or text_key(binding.document_type) != parsed_document[0].document_type
                    or (
                        parsed_document[0].authority is not None
                        and text_key(binding.authority) != parsed_document[0].authority
                    )
                )
            ):
                raise ValueError("Document evidence does not bind the original document objective")
        if explicit_lookup and response.status == "OK" and not isinstance(response, ExactLookupResponse):
            raise ValueError("explicit lookup requires a structured response")
        if isinstance(response, ExactLookupResponse) and response.status == "OK":
            target = exact_target(parsed.original)
            binding = response.exact_binding
            if (
                parsed.intent != "quote_lookup"
                or target is None
                or binding is None
                or not objective_links.get(response_index)
                or normalized(binding.document_number) != normalized(target.number)
                or normalized(binding.document_type) != target.document_type
                or (target.authority is not None and normalized(binding.authority) != target.authority)
                or (binding.article, binding.clause, binding.point) != (target.article, target.clause, target.point)
            ):
                raise ValueError("structured evidence does not bind the original query objective")
        if response.status == "NO_MATCH":
            warnings.append(f"NO_MATCH:{response_index}")
        # Retain the raw ranked response for audit. Filter the usable projection
        # on every handoff/reconstruction without renumbering original ranks.
        eligible, excluded = (
            advice_evidence(requests[response_index], response)
            if parsed.intent != "quote_lookup"
            else (response.evidence, ())
        )
        warnings.extend(warning.code for warning in excluded)
        for item in eligible:
            # Includes snapshot, effective dates, source metadata and content hash.
            # Conflicting versions/payloads remain separate and get a warning.
            key = item.model_dump_json(exclude={"rank", "raw_score", "score_kind", "retrieval_method"})
            identity = str(item.retrieval_chunk_id)
            if identity in identities and key not in identities[identity]:
                warnings.append("EVIDENCE_IDENTITY_CONFLICT")
            identities.setdefault(identity, set()).add(key)
            if key not in grouped:
                grouped[key] = (item, [])
            grouped[key][1].append(
                EvidenceOccurrence(
                    subquery_index=response_index,
                    response_index=response_index,
                    query=requests[response_index].query,
                    request_id=str(response.request_id),
                    rank=item.rank,
                    raw_score=item.raw_score,
                    score_kind=item.score_kind,
                    issue_indices=objective_links.get(response_index, ()),
                )
            )
    if parsed.intent == "quote_lookup" and grouped:
        # A mention inside chunk text does not establish the source's identity.
        # This is a literal metadata warning, not a legal sufficiency judgment.
        references = parsed.citations or parse_context(unicodedata.normalize("NFC", parsed.original).strip())[0]
        required = [item.text for item in references if item.kind == "document"]
        titles = " ".join(item.title for response in responses for item in response.evidence).casefold()
        if any(reference.casefold() not in titles for reference in required):
            warnings.append("EXACT_LOOKUP_SOURCE_IDENTITY_UNCONFIRMED")
    failed = any(response.status == "FAILED" for response in responses)
    skipped = tuple(range(len(responses), total))
    if failed:
        warnings.append("SEARCH_INCOMPLETE")
    if plan.get("temporal_scope"):
        warnings.append("TEMPORAL_SCOPE_REQUIRES_CALLER_DATE_REVIEW")
    return SearchState(
        plan=plan,
        requests=tuple(requests),
        responses=tuple(responses),
        status="CLARIFICATION_REQUIRED" if clarification else "FAILED" if failed else "COMPLETED",
        completeness="NOT_STARTED"
        if clarification
        else (
            "PARTIAL" if failed and any(r.status != "FAILED" for r in responses) else "FAILED" if failed else "COMPLETE"
        ),
        evidence=tuple(
            AggregatedEvidence(evidence=item, occurrences=tuple(occurrences)) for item, occurrences in grouped.values()
        ),
        warnings=tuple(dict.fromkeys(warnings)),
        errors=tuple(response.error for response in responses if response.error is not None),
        skipped_subqueries=skipped,
        executed_searches=calls,
    )


async def search(
    plan: dict,
    retrieval: RetrievalService,
    options: SearchOptions,
    *,
    timeout_seconds: float = 45,
) -> SearchState:
    """Retain fail-fast handoff compatibility; expose all partial evidence and gaps.

    Classified errors are outcomes. Unexpected programming errors and cancellation
    propagate to the caller. There is no backend fallback or ranking change.
    """
    parsed = QueryPlan.model_validate(plan)
    options = SearchOptions.model_validate(options)
    if not 0 < timeout_seconds < float("inf"):
        raise ValueError("finite positive per-query timeout required")
    if parsed.clarification:
        return _finish(plan, (), (), total=len(parsed.subqueries), calls=0, clarification=True)
    requests: list[RetrievalRequest] = []
    responses: list[RetrievalResponse] = []
    cached: dict[str, RetrievalResponse] = {}
    calls = 0
    for subquery in parsed.subqueries:
        request = RetrievalRequest(
            query=subquery.text,
            **options.model_dump(),
            purpose="document_lookup" if subquery.purpose == "document_lookup" else "current_advice",
        )
        requests.append(request)
        # Exact text only: do not change quoted text or case-sensitive lookup intent.
        if request.query in cached:
            response = cached[request.query]
        else:
            calls += 1
            try:
                async with asyncio.timeout(timeout_seconds):
                    if subquery.purpose == "document_lookup":
                        target = document_question(parsed.original)
                        if target is None or not target[1]:
                            raise ValueError("Document lookup requires an explicit original target and goal")
                        response = await retrieval.search_document(request, target[0])
                    elif parsed.intent == "quote_lookup" and any(
                        ref.kind == "document"
                        for ref in parse_context(unicodedata.normalize("NFC", parsed.original))[0]
                    ):
                        response = await retrieval.search_exact(request, exact_target(parsed.original))
                    else:
                        response = await retrieval.search(request)
                        if subquery.purpose == "related_document":
                            response = response.model_copy(
                                update={
                                    "evidence": tuple(
                                        e.model_copy(
                                            update={
                                                "evidence_role": "RELATED_DOCUMENT_CANDIDATE",
                                                "source_metadata": {
                                                    **e.source_metadata,
                                                    "evidence_objective": {
                                                        "role": "RELATED_DOCUMENT_CANDIDATE",
                                                        "legal_validity": "UNVERIFIED",
                                                        "query": request.query,
                                                        "relation_proven": False,
                                                    },
                                                },
                                            }
                                        )
                                        for e in response.evidence
                                    )
                                }
                            )
            except (TimeoutError, RetrievalServiceError) as failure:
                detail = (
                    failure.detail
                    if isinstance(failure, RetrievalServiceError)
                    else RetrievalErrorDetail(
                        category="TIMEOUT",
                        code="SEARCH_QUERY_TIMEOUT",
                        stage="search",
                        message="Search query exceeded its deadline.",
                        retryable=True,
                    )
                )
                response = RetrievalResponse(
                    **request.model_dump(),
                    request_id=uuid4(),
                    query_used=request.query.strip(),
                    selected_index_name="unavailable",
                    index=None,
                    status="FAILED",
                    error=detail,
                    retrieved_at=utc_now(),
                )
            # Current advice excludes explicitly reported fully expired evidence;
            # historical quotations/status questions retain the original evidence.
            if (
                parsed.intent != "quote_lookup"
                and request.purpose != "document_lookup"
                and options.as_of_date == utc_now().date()
                and not re.search(r"hiệu lực", parsed.original, re.I)
            ):
                kept = tuple(
                    e for e in response.evidence if e.effect_status_reported not in {"Hết hiệu lực toàn bộ", "EXPIRED"}
                )
                kept_expanded = tuple(
                    e
                    for e in getattr(response, "expanded_evidence", ())
                    if e.effect_status_reported not in {"Hết hiệu lực toàn bộ", "EXPIRED"}
                )
                if len(kept) != len(response.evidence) or len(kept_expanded) != len(
                    getattr(response, "expanded_evidence", ())
                ):
                    from src.applications.tillegal.retrieval.contracts import RetrievalWarning

                    response = response.model_copy(
                        update={
                            "evidence": kept,
                            "expanded_evidence": kept_expanded if kept else (),
                            "status": "OK" if kept else "NO_MATCH",
                            "warnings": (
                                *response.warnings,
                                RetrievalWarning(
                                    code="REPORTED_EXPIRED_EXCLUDED_CURRENT_ADVICE",
                                    message="Source reports full expiry; historical expiry date remains unknown.",
                                ),
                            ),
                        }
                    )
            cached[request.query] = response
        responses.append(response)
        if response.status == "FAILED":
            break
    return _finish(plan, requests, responses, total=len(parsed.subqueries), calls=calls)
