"""Pure, versioned accumulation of native search rounds; no retrieval or model I/O."""

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, StrictInt, StrictStr, TypeAdapter

from src.applications.tillegal.agents.contract_v2 import SearchEnvelopeV2
from src.applications.tillegal.agents.judge.adapter import _id
from src.applications.tillegal.agents.judge.support import canonical_json
from src.applications.tillegal.agents.query.agent import QueryPlan
from src.applications.tillegal.agents.search.agent import SearchOptions, SearchState, _finish

SCHEMA_VERSION = "multi-round-v1"
QUERY_LOCAL = {"rank", "raw_score", "score_kind", "retrieval_method"}


class AccumulationError(ValueError):
    """Content-free error with a stable caller-facing code."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


@dataclass(frozen=True)
class AccumulationLimits:
    # max_archive_bytes measures the RAW rounds dump (round contents repeat
    # across rounds; the deduped store is much smaller). 2MB was hit by real
    # multi-round runs (MULTI_ROUND_ARCHIVE_LIMIT at recovery accumulate);
    # 4MB keeps headroom. SummaryLimits.max_request_bytes must stay ABOVE
    # this: the summary carrier embeds the whole archive.
    max_archive_bytes: int = 4000000
    max_rounds: int = 16
    max_evidence: int = 128
    max_occurrences: int = 512
    # Measures the input payload alone; JudgeLimits.max_input_bytes measures the
    # FULL judge messages and must stay above this plus prompt overhead
    # (~13-17KB: system + answerability + incremental/correction instructions).
    # 128000 + 17KB ≈ 145KB < 160000. Oversized projections are pruned to
    # cited+fresh evidence in adapt_rounds before this limit rejects the run.
    max_judge_input_bytes: int = 128000

    def __post_init__(self):
        bounds = [
            (self.max_archive_bytes, 1024, 8000000),
            (self.max_rounds, 1, 16),
            (self.max_evidence, 1, 128),
            (self.max_occurrences, 1, 512),
            (self.max_judge_input_bytes, 1024, 256000),
        ]
        if any(type(value) is not int or not low <= value <= high for value, low, high in bounds):
            raise AccumulationError("MULTI_ROUND_INVALID_LIMITS")


class ArchiveModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class SearchRound(ArchiveModel):
    round_id: StrictStr = Field(min_length=1, max_length=128, pattern=r"\S")
    round_index: StrictInt = Field(ge=0, le=15)
    request_id: StrictStr = Field(min_length=1, max_length=256, pattern=r"\S")
    options: SearchOptions
    native_state: dict


class StoreOccurrence(ArchiveModel):
    round_id: StrictStr
    round_index: StrictInt
    group_index: StrictInt
    occurrence_index: StrictInt
    subquery_index: StrictInt
    response_index: StrictInt
    query: StrictStr
    request_id: StrictStr  # Native RetrievalResponse ID; parent request is on SearchRound.
    rank: StrictInt
    raw_score: float
    score_kind: Literal["BM25", "COSINE_SIMILARITY", "RRF", "EXACT_MATCH", "DOCUMENT_IDENTITY"]
    retrieval_method: Literal["bm25", "dense", "hybrid"]
    issue_indices: tuple[StrictInt, ...]
    issue_ids: tuple[StrictStr, ...]


class StoreEvidence(ArchiveModel):
    evidence_id: StrictStr
    native: dict
    payload_content_sha256: StrictStr
    occurrences: tuple[StoreOccurrence, ...]


class EvidenceConflict(ArchiveModel):
    code: Literal["EVIDENCE_IDENTITY_CONFLICT"] = "EVIDENCE_IDENTITY_CONFLICT"
    retrieval_chunk_id: StrictStr
    evidence_ids: tuple[StrictStr, ...]


class EvidenceAggregate(ArchiveModel):
    schema_version: Literal["multi-round-v1"] = SCHEMA_VERSION
    request_id: StrictStr = Field(min_length=1, max_length=256, pattern=r"\S")
    canonical_plan: QueryPlan
    options: SearchOptions
    search_rounds: tuple[SearchRound, ...] = Field(min_length=1, max_length=16)
    issue_map: dict[str, dict]
    evidence_store: dict[str, StoreEvidence]
    diagnostics: tuple[EvidenceConflict, ...]


def _native(state):
    """Rehydrate response subtypes before any model dump to preserve extensions."""
    restored = SearchEnvelopeV2.restore_subtypes(state)
    parsed = TypeAdapter(SearchState).validate_python(restored)
    native = TypeAdapter(SearchState).dump_python(parsed, mode="json", serialize_as_any=True)
    return parsed, native


def make_search_round(
    state: SearchState | dict, *, round_id: str, round_index: int, request_id: str, options: SearchOptions | dict
) -> SearchRound:
    """Detach a native result for audit. Semantic consistency is checked by accumulate_rounds."""
    try:
        _, native = _native(deepcopy(state))
        return SearchRound(
            round_id=round_id, round_index=round_index, request_id=request_id, options=options, native_state=native
        )
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        raise AccumulationError("MULTI_ROUND_INVALID_ROUND") from None


def _validated_round(round_, plan, options, request_id):
    if round_.request_id != request_id or round_.options != options:
        raise AccumulationError("MULTI_ROUND_CONTEXT_MISMATCH")
    parsed, actual = _native(round_.native_state)
    current = QueryPlan.model_validate(parsed["plan"])
    mutable = {"subqueries", "search_objectives"}
    if current.model_dump(exclude=mutable) != plan.model_dump(exclude=mutable):
        raise AccumulationError("MULTI_ROUND_CONTEXT_MISMATCH")
    requests, responses = parsed["requests"], parsed["responses"]
    if len(requests) != len(responses) or len(requests) > len(current.subqueries):
        raise ValueError("Request/response count")
    if any(r.status == "FAILED" for r in responses[:-1]):
        raise ValueError("Search continued after failure")
    if not current.clarification and (
        not responses or (responses[-1].status != "FAILED" and len(responses) != len(current.subqueries))
    ):
        raise ValueError("Incomplete successful search")
    if parsed["executed_searches"] != len({r.query for r in requests}):
        raise ValueError("Executed search counter differs")
    for index, (request, response) in enumerate(zip(requests, responses, strict=True)):
        if request.query != current.subqueries[index].text or response.query != request.query:
            raise ValueError("Query mismatch")
        if any(getattr(request, k) != v or getattr(response, k) != v for k, v in options.model_dump().items()):
            raise AccumulationError("MULTI_ROUND_CONTEXT_MISMATCH")
    rebuilt = _finish(
        parsed["plan"],
        requests,
        responses,
        total=len(current.subqueries),
        calls=parsed["executed_searches"],
        clarification=bool(current.clarification),
    )
    _, expected = _native(rebuilt)
    if canonical_json(actual) != canonical_json(expected):
        raise ValueError("Native aggregation differs")
    return parsed


def accumulate_rounds(
    search_rounds,
    *,
    request_id: str,
    canonical_plan: QueryPlan | dict,
    options: SearchOptions | dict,
    limits: AccumulationLimits | None = None,
) -> EvidenceAggregate:
    """Rebuild a store from ordered rounds. Duplicate IDs/indices are rejected.

    Incomplete rounds remain in the archive/store for audit; adapt_rounds rejects
    the entire aggregate before any Judge call if any round is incomplete.
    """
    limits = limits or AccumulationLimits()
    try:
        raw = [r.model_dump(mode="json") if isinstance(r, SearchRound) else deepcopy(r) for r in search_rounds]
        if len(raw) > limits.max_rounds or len(canonical_json(raw)) > limits.max_archive_bytes:
            raise AccumulationError("MULTI_ROUND_ARCHIVE_LIMIT")
        rounds = tuple(SearchRound.model_validate(r) for r in raw)
        plan = QueryPlan.model_validate(deepcopy(canonical_plan))
        options = SearchOptions.model_validate(options)
        if not rounds or not plan.issues or plan.clarification:
            raise ValueError("Canonical plan/rounds required")
        if [r.round_index for r in rounds] != list(range(len(rounds))):
            raise AccumulationError("MULTI_ROUND_ORDER_INVALID")
        if len({r.round_id for r in rounds}) != len(rounds):
            raise AccumulationError("MULTI_ROUND_DUPLICATE_ROUND")
        issue_map = {
            _id(request_id, "I", [i, text]): {"issue_index": i, "text": text} for i, text in enumerate(plan.issues)
        }
        issue_ids = list(issue_map)
        records, chunk_ids = {}, {}
        count = 0
        for round_ in rounds:
            parsed = _validated_round(round_, plan, options, request_id)
            for group_index, group in enumerate(parsed["evidence"]):
                native = group.evidence.model_dump(mode="json", exclude=QUERY_LOCAL)
                eid = _id(request_id, "E", native)  # exactly the one-pass identity formula
                record = records.setdefault(
                    eid,
                    {
                        "evidence_id": eid,
                        "native": native,
                        "payload_content_sha256": sha256(native["content"].encode("utf-8")).hexdigest(),
                        "occurrences": [],
                    },
                )
                chunk_ids.setdefault(native["retrieval_chunk_id"], set()).add(eid)
                for occurrence_index, item in enumerate(group.occurrences):
                    if any(i < 0 or i >= len(issue_ids) for i in item.issue_indices):
                        raise ValueError("Issue association")
                    response = parsed["responses"][item.response_index]
                    record["occurrences"].append(
                        StoreOccurrence(
                            **item.model_dump(),
                            round_id=round_.round_id,
                            round_index=round_.round_index,
                            group_index=group_index,
                            occurrence_index=occurrence_index,
                            retrieval_method=response.mode,
                            issue_ids=tuple(issue_ids[i] for i in item.issue_indices),
                        )
                    )
                    count += 1
        if len(records) > limits.max_evidence or count > limits.max_occurrences:
            raise AccumulationError("MULTI_ROUND_STORE_LIMIT")
        aggregate = EvidenceAggregate(
            request_id=request_id,
            canonical_plan=plan,
            options=options,
            search_rounds=rounds,
            issue_map=issue_map,
            evidence_store={k: StoreEvidence(**records[k]) for k in sorted(records)},
            diagnostics=tuple(
                EvidenceConflict(retrieval_chunk_id=cid, evidence_ids=tuple(sorted(ids)))
                for cid, ids in sorted(chunk_ids.items())
                if len(ids) > 1
            ),
        )
        if len(canonical_json(aggregate.model_dump(mode="json"))) > limits.max_archive_bytes:
            raise AccumulationError("MULTI_ROUND_ARCHIVE_LIMIT")
        return aggregate
    except AccumulationError:
        raise
    except (ValueError, TypeError, KeyError, IndexError, AttributeError, RecursionError, OverflowError):
        raise AccumulationError("MULTI_ROUND_INVALID_ROUND") from None


def validate_aggregate(value: EvidenceAggregate | dict, *, limits=None) -> EvidenceAggregate:
    """Do not trust serialized store/maps. Recompute everything from native rounds."""
    try:
        raw = value.model_dump(mode="json") if isinstance(value, EvidenceAggregate) else deepcopy(value)
        if len(canonical_json(raw)) > (limits or AccumulationLimits()).max_archive_bytes:
            raise AccumulationError("MULTI_ROUND_ARCHIVE_LIMIT")
        parsed = EvidenceAggregate.model_validate(raw)
        rebuilt = accumulate_rounds(
            parsed.search_rounds,
            request_id=parsed.request_id,
            canonical_plan=parsed.canonical_plan,
            options=parsed.options,
            limits=limits,
        )
        if canonical_json(rebuilt.model_dump(mode="json")) != canonical_json(raw):
            raise AccumulationError("MULTI_ROUND_STORE_MISMATCH")
        return rebuilt
    except AccumulationError:
        raise
    except (ValueError, TypeError, KeyError, AttributeError, RecursionError, OverflowError):
        raise AccumulationError("MULTI_ROUND_STORE_MISMATCH") from None


def append_round(aggregate: EvidenceAggregate | dict, round_: SearchRound, *, limits=None) -> EvidenceAggregate:
    """Reject duplicate ingestion rather than silently doubling occurrences."""
    old = validate_aggregate(aggregate, limits=limits)
    return accumulate_rounds(
        [*old.search_rounds, round_],
        request_id=old.request_id,
        canonical_plan=old.canonical_plan,
        options=old.options,
        limits=limits,
    )
