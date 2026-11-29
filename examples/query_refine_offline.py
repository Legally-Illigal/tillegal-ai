"""Synthetic fixture demo: python -B -m examples.query_refine_offline. No I/O services."""

import asyncio
import json
from datetime import UTC, date, datetime
from uuid import UUID

from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult, adapt_search
from src.applications.tillegal.agents.judge.agent import JudgeAgent
from src.applications.tillegal.agents.query.agent import understand
from src.applications.tillegal.agents.query.refine import QueryRefiner
from src.applications.tillegal.agents.search.agent import SearchOptions, _finish
from src.applications.tillegal.retrieval.contracts import RetrievalRequest, RetrievalResponse

QUESTION = "Tôi muốn nghỉ việc theo hợp đồng lao động 2 năm"


def fixture_context():
    """Build a valid native carrier from SYNTHETIC no-match responses, not real searches."""
    plan = understand(QUESTION)
    options = SearchOptions(
        mode="bm25",
        top_k=3,
        as_of_date=date(2026, 11, 29),
        allowed_usage_policies=("EXPERIMENTAL_ONLY",),
    )
    requests = [RetrievalRequest(query=q["text"], **options.model_dump()) for q in plan["subqueries"]]
    responses = [
        RetrievalResponse(
            **r.model_dump(),
            request_id=UUID(int=i + 1),
            query_used=r.query,
            selected_index_name="synthetic-offline",
            index=None,
            status="NO_MATCH",
            retrieved_at=datetime(2026, 11, 29, tzinfo=UTC),
        )
        for i, r in enumerate(requests)
    ]
    state = _finish(plan, requests, responses, total=len(requests), calls=len(requests))
    history = [r.query for r in requests]
    adapted = adapt_search(
        state,
        request_id="synthetic-refine-example",
        options=options,
        search_rounds_completed=1,
        query_history=[str(r.request_id) for r in responses],
        query_text_history=history,
    )
    # Empty evidence fast path: Judge does not invoke this deliberately absent provider.
    result = JudgeAgent(None).evaluate(adapted.judge_input)
    return plan, NativeJudgeResult(adapted, result, {}), options.as_of_date, history


async def main():
    plan, carrier, day, history = fixture_context()

    async def fixture_complete(*, model, system, user, schema):
        payload = json.loads(user)
        return json.dumps(
            {
                "reason_code": "GAP_SEARCH",
                "candidates": [
                    {
                        "text": "ngoại lệ nghĩa vụ báo trước khi người lao động nghỉ việc",
                        "purpose": "question_part",
                        "issue_ids": [payload["incomplete_issues"][0]["issue_id"]],
                    }
                ],
            },
            ensure_ascii=False,
        )

    result = await QueryRefiner(fixture_complete, model="fixture/refine").refine(QUESTION, plan, carrier, day, history)
    print(json.dumps(result.model_dump(mode="json"), indent=2, ensure_ascii=True))


if __name__ == "__main__":
    asyncio.run(main())
