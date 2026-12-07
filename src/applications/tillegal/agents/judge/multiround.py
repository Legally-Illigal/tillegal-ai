"""Accumulative Judge projection, retaining original rounds instead of a fake SearchState."""

from copy import deepcopy

from src.applications.tillegal.agents.evidence.accumulator import (
    SCHEMA_VERSION,
    AccumulationError,
    AccumulationLimits,
    EvidenceAggregate,
    validate_aggregate,
)
from src.applications.tillegal.agents.judge.adapter import AdaptedJudgeInput, NativeJudgeResult, adapt_search
from src.applications.tillegal.agents.judge.schemas import validate_input
from src.applications.tillegal.agents.judge.support import canonical_json


def adapt_rounds(aggregate: EvidenceAggregate | dict, *, limits: AccumulationLimits | None = None,
                 for_packing: bool = False) -> AdaptedJudgeInput:
    limits = limits or AccumulationLimits()
    aggregate = validate_aggregate(aggregate, limits=limits)
    if any(
        r.native_state["completeness"] != "COMPLETE" or r.native_state["status"] != "COMPLETED"
        for r in aggregate.search_rounds
    ):
        raise AccumulationError("MULTI_ROUND_INCOMPLETE")
    projected, warnings, history, texts = {}, [], [], []
    executed = 0
    base = None
    for round_ in aggregate.search_rounds:
        single = adapt_search(
            round_.native_state,
            request_id=aggregate.request_id,
            options=aggregate.options,
            search_rounds_completed=round_.round_index + 1,
            query_history=[],
            query_text_history=[],
        )
        base = base or deepcopy(single.judge_input)
        projected.update({e["evidence_id"]: deepcopy(e) for e in single.judge_input["evidence"]})
        for warning in round_.native_state["warnings"]:
            warnings.append(f"ROUND:{round_.round_id}:{warning}")
        executed += round_.native_state["executed_searches"]
        history.extend(r["request_id"] for r in round_.native_state["responses"])
        texts.extend(r["query"] for r in round_.native_state["requests"])
    evidence_map = {
        eid: {"native": deepcopy(entry.native), "occurrences": [o.model_dump(mode="json") for o in entry.occurrences]}
        for eid, entry in aggregate.evidence_store.items()
    }
    if aggregate.diagnostics:
        warnings.append("EVIDENCE_IDENTITY_CONFLICT")
    base.update(
        evidence=[projected[eid] for eid in evidence_map],
        search_rounds_completed=len(aggregate.search_rounds),
        query_history=list(dict.fromkeys(history)),
        query_text_history=list(dict.fromkeys(texts)),
    )
    base["context"]["limitations"].append("MULTI_ROUND_QUERY_ASSOCIATIONS_ARE_NOT_SEMANTIC_SUPPORT")
    base["context"]["native_search"] = {
        "links": [
            {
                "evidence_id": eid,
                "query": o["query"],
                "subquery_index": o["subquery_index"],
                "issue_ids": o["issue_ids"],
            }
            for eid, e in evidence_map.items()
            for o in e["occurrences"]
        ],
        "representation": "retrieval_chunk_content",
        "completeness": "COMPLETE",
        "warnings": list(dict.fromkeys(warnings)),
        "executed_searches": executed,
        "skipped_subqueries": [],
    }
    # Packing defers only the projection byte check; archive/schema limits stay intact.
    if not for_packing and len(canonical_json(base)) > limits.max_judge_input_bytes:
        raise AccumulationError("MULTI_ROUND_JUDGE_INPUT_LIMIT")
    try:
        value = validate_input(base)
    except ValueError:
        raise AccumulationError("MULTI_ROUND_JUDGE_SCHEMA_LIMIT") from None
    return AdaptedJudgeInput(
        value,
        deepcopy(aggregate.issue_map),
        evidence_map,
        {"schema_version": SCHEMA_VERSION, "aggregate": aggregate.model_dump(mode="json")},
    )


def evaluate_rounds(aggregate, *, judge, limits=None) -> NativeJudgeResult:
    """Explicit independent call; fail-closed adaptation happens before provider I/O."""
    adapted = adapt_rounds(aggregate, limits=limits)
    telemetry = {}
    result = judge.evaluate(deepcopy(adapted.judge_input), telemetry=telemetry)
    return NativeJudgeResult(adapted, result, telemetry)
