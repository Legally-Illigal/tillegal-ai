"""Two synthetic rounds, one accumulated Judge call and one Summary fixture. No live I/O."""

import json
from datetime import UTC, date, datetime
from hashlib import sha256
from uuid import UUID

from src.applications.tillegal.agents.evidence.accumulator import accumulate_rounds, make_search_round
from src.applications.tillegal.agents.judge.agent import FixtureJudgeProvider, JudgeAgent
from src.applications.tillegal.agents.judge.multiround import adapt_rounds, evaluate_rounds
from src.applications.tillegal.agents.query.agent import QueryPlan, understand
from src.applications.tillegal.agents.response.adapter import adapt_judge
from src.applications.tillegal.agents.response.agent import FixtureSummaryProvider, SummaryAgent
from src.applications.tillegal.agents.search.agent import SearchOptions, _finish
from src.applications.tillegal.retrieval.contracts import RetrievalRequest, RetrievalResponse, UnifiedEvidence

REQUEST_ID = "synthetic-multiround-example"


def source(number, *, rank=1, score=1.0):
    content = f"Đoạn nguồn tổng hợp {number}; chỉ minh họa mapping, không phải quy định pháp luật."
    return UnifiedEvidence(
        retrieval_chunk_id=UUID(int=number),
        source_document_id=UUID(int=100 + number),
        document_structure_id=UUID(int=200 + number),
        chunk_key=f"synthetic-{number}",
        content=content,
        content_sha256=sha256(content.encode()).hexdigest(),
        hash_check="PAYLOAD_ONLY",
        rank=rank,
        raw_score=score,
        score_kind="BM25",
        retrieval_method="bm25",
        node_id=None,
        block_id=None,
        chunk_type="synthetic",
        start_offset=None,
        end_offset=None,
        chunk_metadata={},
        source_id=None,
        source_record_id=None,
        source_snapshot_id=None,
        title=f"Nguồn fixture {number}",
        source_url=f"https://example.invalid/fixture/{number}",
        language="vi",
        issued_on=None,
        effective_from=None,
        effective_to=None,
        effect_status_reported=None,
        usage_policy="EXPERIMENTAL_ONLY",
        source_metadata={},
    )


def native_state(plan, options, evidence, *, response_number=1):
    """Construct one native round without executing a service or fake dedup implementation."""
    requests = [RetrievalRequest(query=q["text"], **options.model_dump()) for q in plan["subqueries"]]
    responses = [
        RetrievalResponse(
            **r.model_dump(),
            request_id=UUID(int=response_number + i),
            query_used=r.query,
            selected_index_name="synthetic",
            index=None,
            status="OK" if evidence else "NO_MATCH",
            evidence=tuple(evidence),
            retrieved_at=datetime(2026, 11, 29, tzinfo=UTC),
        )
        for i, r in enumerate(requests)
    ]
    return _finish(plan, requests, responses, total=len(requests), calls=len({r.query for r in requests}))


def fixture_rounds(*, request_id=REQUEST_ID, empty=False):
    plan = understand("Tôi muốn nghỉ việc theo hợp đồng lao động 2 năm")
    plan["subqueries"] = [{"text": "quy tắc chung khi nghỉ việc", "purpose": "question_part"}]
    plan["search_objectives"] = [{"query_index": 0, "issue_indices": [0, 1]}]
    plan = QueryPlan.model_validate(plan).model_dump()
    options = SearchOptions(
        mode="bm25", top_k=3, as_of_date=date(2026, 11, 29), allowed_usage_policies=("EXPERIMENTAL_ONLY",)
    )
    second = QueryPlan.model_validate(
        {
            **plan,
            "subqueries": [{"text": "ngoại lệ và điều kiện còn thiếu", "purpose": "question_part"}],
        }
    ).model_dump()
    states = [
        native_state(plan, options, [] if empty else [source(1)]),
        native_state(second, options, [] if empty else [source(2), source(1, rank=2, score=0.5)], response_number=10),
    ]
    rounds = [
        make_search_round(s, round_id=f"round-{i + 1}", round_index=i, request_id=request_id, options=options)
        for i, s in enumerate(states)
    ]
    return plan, options, rounds


def fixture_judge_output(adapted):
    ids = list(adapted.evidence_map)
    return {
        "status": "SUFFICIENT",
        "issue_checks": [{"issue_id": iid, "coverage": "full", "evidence_ids": ids} for iid in adapted.issue_map],
        "missing_items": [],
        "next_queries": [],
        "usable_evidence_ids": ids,
        "explanation": "Fixture replay, không đánh giá pháp lý.",
        "error_code": None,
    }


def fixture_summary_output(adapted):
    return {
        "units": [
            {
                "text": f"Ý minh họa từ nguồn fixture thứ {i + 1}.",
                "issue_ids": list(adapted.issue_map),
                "evidence_ids": [eid],
                "statement_type": "source_statement",
            }
            for i, eid in enumerate(adapted.evidence_map)
        ],
        "limitations": [],
        "abstain": False,
    }


def main():
    plan, options, rounds = fixture_rounds()
    aggregate = accumulate_rounds(rounds, request_id=REQUEST_ID, canonical_plan=plan, options=options)
    adapted = adapt_rounds(aggregate)
    carrier = evaluate_rounds(aggregate, judge=JudgeAgent(FixtureJudgeProvider(fixture_judge_output(adapted))))
    summary = SummaryAgent(FixtureSummaryProvider(fixture_summary_output(adapted))).summarize(adapt_judge(carrier))
    print(
        json.dumps(
            {
                "schema_version": aggregate.schema_version,
                "rounds": len(aggregate.search_rounds),
                "evidence_count": len(aggregate.evidence_store),
                "occurrence_counts": {eid: len(e.occurrences) for eid, e in aggregate.evidence_store.items()},
                "judge_status": carrier.judge_result["status"],
                "summary_status": summary["status"],
                "draft_version": summary["draft_version"],
                "citation_evidence_ids": [c["evidence_id"] for c in summary["citations"]],
            },
            indent=2,
            ensure_ascii=True,
        )
    )


if __name__ == "__main__":
    main()
