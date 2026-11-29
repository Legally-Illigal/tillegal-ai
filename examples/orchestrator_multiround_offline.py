"""Exercise the real LangGraph with synthetic providers; no model, database or web calls."""

import asyncio
import json
from copy import deepcopy

from examples.evidence_multiround_offline import fixture_rounds, native_state, source
from src.applications.tillegal.agents.query.refine import QueryRefiner
from src.framework.runtime.execution_context import ExecutionContext
from src.multi_round_bootstrap import create_multi_round_workflow
from src.query_search_bootstrap import QuerySearch


class FixturePlanner:
    def __init__(self, plan):
        self.plan = deepcopy(plan)

    async def understand(self, question):
        assert question == self.plan["original"]
        return deepcopy(self.plan)


class FixtureRetrieval:
    def __init__(self, plan, options, *, same_evidence=False):
        self.plan, self.options, self.same_evidence = plan, options, same_evidence
        self.calls = []

    async def search(self, request):
        self.calls.append(request)
        items = [source(1)]
        if not self.same_evidence and len(self.calls) > 1:
            items.append(source(2, rank=2))
        plan = {
            **self.plan,
            "subqueries": [{"text": request.query, "purpose": "question_part"}],
            "search_objectives": [{"query_index": 0, "issue_indices": [0, 1]}],
        }
        return native_state(plan, self.options, items, response_number=len(self.calls))["responses"][0]


class FixtureJudge:
    mode = "mock"
    model = "fixture/multi-round-judge"

    def __init__(self, sufficient_round=2, *, error_codes=()):
        self.sufficient_round, self.error_codes = sufficient_round, list(error_codes)
        self.inputs = []

    def generate(self, messages):
        from src.applications.tillegal.agents.judge.support import GenerationError

        value = json.loads(messages[-1]["content"])
        self.inputs.append(value)
        if len(self.inputs) <= len(self.error_codes):
            raise GenerationError(self.error_codes[len(self.inputs) - 1])
        full = value["search_rounds_completed"] >= self.sufficient_round
        ids = [e["evidence_id"] for e in value["evidence"]]
        return json.dumps(
            {
                "status": "SUFFICIENT" if full else "INSUFFICIENT",
                "issue_checks": [
                    {"issue_id": i["issue_id"], "coverage": "full" if full else "partial", "evidence_ids": ids}
                    for i in value["query_plan"]["issues"]
                ],
                "usable_evidence_ids": ids,
                "missing_items": [] if full else ["Thiếu phần ngoại lệ của fixture"],
                "next_queries": [],
                "explanation": "Fixture không đánh giá pháp lý.",
                "error_code": None,
            }
        )


class FixtureSummary:
    mode = "mock"
    model = "fixture/multi-round-summary"

    def __init__(self):
        self.inputs = []

    def generate(self, messages):
        value = json.loads(messages[-1]["content"])
        self.inputs.append(value)
        return json.dumps(
            {
                "units": [
                    {
                        "text": f"Ý minh họa từ nguồn fixture {i + 1}.",
                        "issue_ids": [x["issue_id"] for x in value["query_plan"]["issues"]],
                        "evidence_ids": [e["evidence_id"]],
                        "statement_type": "source_statement",
                    }
                    for i, e in enumerate(value["evidence"])
                ],
                "limitations": [],
                "abstain": False,
            }
        )


def fixture_workflow(*, config=None, judge=None, same_evidence=False, audit_sink=None):
    plan, options, _ = fixture_rounds()
    retrieval = FixtureRetrieval(plan, options, same_evidence=same_evidence)
    judge = judge if judge is not None else FixtureJudge()
    summary = FixtureSummary()

    async def complete(**kwargs):
        value = json.loads(kwargs["user"])
        number = len(value["executed_query_history"]) + 1
        return json.dumps(
            {
                "reason_code": "GAP_SEARCH",
                "candidates": [
                    {
                        "text": f"truy vấn fixture tìm ngoại lệ số {number}",
                        "purpose": "question_part",
                        "issue_ids": [i["issue_id"] for i in value["incomplete_issues"]],
                    }
                ],
            }
        )

    refiner = QueryRefiner(complete, model="fixture/refine")
    workflow = create_multi_round_workflow(
        QuerySearch(retrieval, options, FixturePlanner(plan)),
        judge_provider=judge,
        summary_provider=summary,
        refiner=refiner,
        config=config,
        audit_sink=audit_sink,
    )
    return workflow, plan["original"], retrieval, judge, summary


async def main():
    workflow, question, retrieval, judge, _ = fixture_workflow()
    output = await workflow.execute(question, ExecutionContext(run_id="offline-multi", request_id="offline-request"))
    print(
        json.dumps(
            {
                "stop_reason": output.stop_reason,
                "counters": output.counters.model_dump(),
                "retrieval_calls": len(retrieval.calls),
                "judge_provider_calls": len(judge.inputs),
                "trace": output.trace,
                "summary_status": output.summary_output["status"],
                "citation_count": len(output.summary_output["citations"]),
                "verification_status": output.verification_status,
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
