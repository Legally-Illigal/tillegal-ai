"""Real orchestrator, three synthetic top-10 searches; never a live model."""

import asyncio
import json
from hashlib import sha256
from unittest.mock import AsyncMock

from examples.evidence_multiround_offline import fixture_rounds, native_state, source
from examples.orchestrator_multiround_offline import FixtureJudge, FixturePlanner, FixtureSummary
from src.applications.tillegal.agents.judge.context_pack import ContextPacker, PackingConfig, request_for
from src.applications.tillegal.agents.judge.support import canonical_json
from src.applications.tillegal.agents.query.refine import QueryRefiner
from src.framework.runtime.execution_context import ExecutionContext
from src.multi_round_bootstrap import create_multi_round_workflow
from src.query_search_bootstrap import QuerySearch

PROFILE = {"model": "gemini-3.5-flash-lite", "max_output_tokens": 4096}


class RecordingJudge(FixtureJudge):
    def __init__(self):
        super().__init__(99)
        self.requests = []

    def prepare_request(self, messages):
        return request_for(messages, PROFILE)

    def generate_prepared(self, request):
        self.requests.append(request)
        return self.generate([{}, {"content": request["contents"][0]["parts"][0]["text"]}])


def workflow(enabled=True, fail_round=None, mode="selection"):
    plan, options, _ = fixture_rounds()
    options = options.model_copy(update={"top_k": 10})
    calls, counted = [], []

    class Retrieval:
        async def search(self, request):
            assert request.top_k == 10
            calls.append(request)
            p = {**plan, "subqueries": [{"text": request.query, "purpose": "question_part"}]}
            items = []
            for n in range(10):
                e = source(len(calls) * 10 + n, rank=n + 1)
                content = ("Synthetic conditions and exceptions. " * 35) + str(n)
                items.append(
                    e.model_copy(update={"content": content, "content_sha256": sha256(content.encode()).hexdigest()})
                )
            return native_state(p, options, items, response_number=len(calls))["responses"][0]

    async def counter(request, *, model):
        counted.append(request)
        value = json.loads(request["contents"][0]["parts"][0]["text"])
        if value["search_rounds_completed"] == fail_round:
            raise RuntimeError("synthetic counter failure")
        return max(1, (len(canonical_json(request)) + 2) // 3)

    async def refine(**kwargs):
        value = json.loads(kwargs["user"])
        return json.dumps(
            {
                "reason_code": "GAP_SEARCH",
                "candidates": [
                    {
                        "text": "synthetic next " + str(len(calls)),
                        "purpose": "question_part",
                        "issue_ids": [i["issue_id"] for i in value["incomplete_issues"]],
                    }
                ],
            }
        )

    judge = RecordingJudge()
    packer = ContextPacker(counter, profile=PROFILE, config=PackingConfig(), count_method="fake-offline")
    flow = create_multi_round_workflow(
        QuerySearch(Retrieval(), options, FixturePlanner(plan)),
        judge_provider=judge,
        summary_provider=FixtureSummary(),
        refiner=QueryRefiner(AsyncMock(side_effect=refine), "fixture"),
        config={
            "max_search_rounds": 3,
            "max_judge_searches": 2,
            "judge_context_pack_enabled": enabled,
            "judge_context_mode": mode,
        },
        context_packer=packer,
    )
    return flow, plan, calls, counted, judge


def execute(configured):
    flow, plan, *_ = configured
    return asyncio.run(flow.execute(plan["original"], ExecutionContext(run_id="pack", request_id="pack")))


def test_three_rounds_top10_accumulated_sources_no_old_verdict():
    configured = workflow()
    output = execute(configured)
    assert output.workflow_status == "COMPLETED", output.errors
    assert len(configured[2]) == output.counters.search_rounds_completed == 3
    assert len(output.evidence_archive["evidence_store"]) == 30
    assert [v["search_rounds_completed"] for v in configured[4].inputs] == [1, 2, 3]
    assert output.judge_carrier["adapted"]["judge_input"]["search_rounds_completed"] == 3
    assert output.judge_carrier["adapted"]["native_context"]["manifest"]["omitted_evidence_ids"]
    for request in configured[4].requests:
        assert request in configured[3]
        assert (len(canonical_json(request)) + 2) // 3 <= 16000 - 512


def test_disabled_flag_does_not_pack_count_or_change_legacy_carrier():
    configured = workflow(enabled=False)
    output = execute(configured)
    assert not configured[3] and not configured[4].requests
    assert output.judge_carrier["adapted"]["native_context"]["schema_version"] == "multi-round-v1"
    assert "packing_scope" not in output.judge_carrier["adapted"]["judge_input"]["context"]
    assert len(output.judge_carrier["adapted"]["judge_input"]["evidence"]) == 30


def test_counter_failure_after_first_verdict_clears_current_carrier():
    configured = workflow(fail_round=2)
    output = execute(configured)
    assert output.workflow_status == "ERROR"
    assert output.errors == ["JUDGE_PACK_COUNTER_ERROR"]
    assert len(configured[4].inputs) == 1
    assert output.judge_carrier is None and output.summary_output is None
    assert len(output.evidence_archive["search_rounds"]) == 2
    failure = [e for e in output.events if e["stage"] == "judge" and e["phase"] == "failed"][-1]
    assert len(failure["diagnostic"]["unassessed_evidence_ids"]) == 20
