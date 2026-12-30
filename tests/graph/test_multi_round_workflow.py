"""Bounded real LangGraph tests, with injected synthetic agents/services only."""

import asyncio
import json
import threading
from copy import deepcopy
from time import perf_counter
from unittest.mock import AsyncMock

import pytest
from pydantic import ValidationError

from examples.evidence_multiround_offline import fixture_rounds, source
from examples.orchestrator_multiround_offline import FixtureJudge, FixturePlanner, FixtureRetrieval, FixtureSummary
from src.applications.tillegal.agents.query.agent import understand
from src.applications.tillegal.agents.query.refine import QueryRefiner
from src.applications.tillegal.graphs.multi_round import MultiRoundConfig, MultiRoundOutput, MultiRoundWorkflow
from src.framework.runtime.cancellation import ExecutionCancelledError
from src.framework.runtime.execution_context import ExecutionContext
from src.framework.runtime.lifecycle import ExecutionLifecycle, ExecutionStatus
from src.multi_round_bootstrap import create_multi_round_workflow
from src.query_search_bootstrap import QuerySearch


def setup(
    *,
    judge=None,
    summary=None,
    complete=None,
    retrieval=None,
    plan=None,
    config=None,
    same_evidence=False,
    audit_sink=None,
    deterministic=False,
):
    base, options, _ = fixture_rounds()
    plan = base if plan is None else plan
    retrieval = retrieval if retrieval is not None else FixtureRetrieval(plan, options, same_evidence=same_evidence)
    judge = judge if judge is not None else FixtureJudge()
    summary = summary if summary is not None else FixtureSummary()

    async def fixture_complete(**kwargs):
        value = json.loads(kwargs["user"])
        return json.dumps(
            {
                "reason_code": "GAP_SEARCH",
                "candidates": [
                    {
                        "text": "truy vấn bổ sung số " + str(len(value["executed_query_history"]) + 1),
                        "purpose": "question_part",
                        "issue_ids": [i["issue_id"] for i in value["incomplete_issues"]],
                    }
                ],
            }
        )

    complete = complete if complete is not None else AsyncMock(side_effect=fixture_complete)
    refiner = QueryRefiner(complete, "fixture/refine")
    workflow = create_multi_round_workflow(
        QuerySearch(retrieval, options, None if deterministic else FixturePlanner(plan)),
        judge_provider=judge,
        summary_provider=summary,
        refiner=refiner,
        config=config,
        audit_sink=audit_sink,
    )
    return workflow, plan["original"], retrieval, judge, summary, complete


def run(setup_result, **kwargs):
    flow, question, *_ = setup_result
    return asyncio.run(flow.execute(question, ExecutionContext(run_id="test-run", request_id="test-request"), **kwargs))


class NoneCoverageJudge:
    """Judge fixture: INSUFFICIENT with zero relevant coverage on every round."""

    mode = "mock"
    model = "fixture/none-coverage-judge"

    def __init__(self):
        self.inputs = []

    def generate(self, messages):
        value = json.loads(messages[-1]["content"])
        self.inputs.append(value)
        return json.dumps(
            {
                "status": "INSUFFICIENT",
                "issue_checks": [
                    {"issue_id": i["issue_id"], "coverage": "none", "evidence_ids": []}
                    for i in value["query_plan"]["issues"]
                ],
                "usable_evidence_ids": [],
                "missing_items": ["Không có nguồn liên quan trong kho."],
                "next_queries": [],
                "explanation": "Fixture: không có evidence liên quan.",
                "error_code": None,
            }
        )


def test_uncertain_scope_zero_coverage_stops_after_first_round():
    base, *_ = fixture_rounds()
    plan = deepcopy(base)
    plan["planning_warnings"] = ["SCOPE_UNCERTAIN_PROCEED"]
    judge = NoneCoverageJudge()
    output = run(setup(plan=plan, judge=judge))
    assert output.stop_reason == "no_relevant_evidence"
    assert output.counters.search_rounds_completed == output.counters.judge_attempts == 1
    assert output.counters.refine_calls == 0
    assert output.judge_status == "INSUFFICIENT"
    assert "JUDGE_INSUFFICIENT" in output.limitations
    assert MultiRoundOutput.model_validate_json(output.model_dump_json()) == output


def test_certain_scope_zero_coverage_keeps_refining_until_budget():
    base, *_ = fixture_rounds()
    plan = deepcopy(base)
    output = run(setup(plan=plan, judge=NoneCoverageJudge()))
    assert output.stop_reason == "search_budget_exhausted"
    assert output.counters.search_rounds_completed == 3
    assert output.counters.refine_calls == 2


def test_sufficient_first_round_never_refines():
    configured = setup(judge=FixtureJudge(1))
    output = run(configured)
    assert output.stop_reason == "judge_sufficient"
    assert output.counters.search_rounds_completed == output.counters.judge_attempts == 1
    assert output.counters.refine_calls == 0 and len(configured[2].calls) == 1
    configured[-1].assert_not_awaited()
    assert output.verification_status == "NOT_RUN" and output.draft_version == 1


def test_two_rounds_keep_old_sources_and_version():
    configured = setup()
    output = run(configured)
    assert output.counters.search_rounds_completed == 2
    assert output.counters.refine_calls == 1 and output.counters.judge_retries == 0
    old_ids = {e["evidence_id"] for e in configured[3].inputs[0]["evidence"]}
    final_ids = {e["evidence_id"] for e in configured[3].inputs[1]["evidence"]}
    assert old_ids < final_ids
    assert {c["evidence_id"] for c in output.summary_output["citations"]} == final_ids
    assert output.summary_output["status"] == "DRAFT_UNVERIFIED" and output.draft_version == 1
    assert MultiRoundOutput.model_validate_json(output.model_dump_json()) == output
    assert output.trace == [
        "query",
        "search",
        "accumulate",
        "judge",
        "refine",
        "search",
        "accumulate",
        "judge",
        "summary",
        "finalize",
    ]


def test_three_round_hard_budget_and_visible_limitations():
    configured = setup(judge=FixtureJudge(99))
    output = run(configured)
    assert output.stop_reason == "search_budget_exhausted"
    assert output.counters.search_rounds_completed == len(configured[2].calls) == len(configured[3].inputs) == 3
    assert output.judge_status == "INSUFFICIENT" and output.workflow_status == "COMPLETED"
    assert output.counters.refine_calls == 2
    assert output.summary_output["stop_reason"] == "search_budget_exhausted"
    assert "JUDGE_INSUFFICIENT" in output.summary_output["limitations"]
    assert "fixture" in output.summary_output["display_response"]


def test_subqueries_are_not_rounds():
    plan, _, _ = fixture_rounds()
    plan["subqueries"].append({"text": "mục tiêu thứ hai", "purpose": "question_part"})
    plan["search_objectives"] = [{"query_index": 0, "issue_indices": [0]}, {"query_index": 1, "issue_indices": [1]}]
    configured = setup(plan=plan, judge=FixtureJudge(1))
    output = run(configured)
    assert len(configured[2].calls) == 2 and output.counters.search_rounds_completed == 1
    assert len(output.search_rounds[0]["native_state"]["responses"]) == 2


@pytest.mark.parametrize("repeated", [False, True])
def test_no_new_query_is_not_error(repeated):
    async def complete(**kwargs):
        value = json.loads(kwargs["user"])
        return json.dumps(
            {
                "reason_code": "GAP_SEARCH" if repeated else "MISSING_USER_FACTS",
                "candidates": [
                    {
                        "text": value["executed_query_history"][0],
                        "purpose": "topic",
                        "issue_ids": [value["incomplete_issues"][0]["issue_id"]],
                    }
                ]
                if repeated
                else [],
            }
        )

    output = run(setup(judge=FixtureJudge(99), complete=complete))
    assert output.stop_reason == "no_new_query" and output.counters.search_rounds_completed == 1
    assert output.judge_status == "INSUFFICIENT" and output.workflow_status == "COMPLETED"


def test_new_association_counts_as_progress_with_same_evidence():
    plan, _, _ = fixture_rounds()
    plan["search_objectives"][0]["issue_indices"] = [0]
    configured = setup(
        plan=plan,
        same_evidence=True,
        judge=FixtureJudge(99),
        config={"max_search_rounds": 4, "max_judge_searches": 3, "no_progress_patience": 1},
    )
    output = run(configured)
    changes = [e for e in output.events if e["stage"] == "progress"]
    assert changes[1]["new_payloads"] == 0 and changes[1]["new_associations"] == 1
    assert output.counters.search_rounds_completed == 3  # second round must not be stopped
    assert output.stop_reason == "no_progress"


def test_patience_no_progress_and_sufficient_priority():
    output = run(
        setup(judge=FixtureJudge(99), same_evidence=True, config={"max_search_rounds": 5, "max_judge_searches": 4})
    )
    assert output.stop_reason == "no_progress" and output.counters.no_progress_streak == 2
    assert output.counters.search_rounds_completed == 3
    output = run(
        setup(judge=FixtureJudge(3), same_evidence=True, config={"max_search_rounds": 5, "max_judge_searches": 4})
    )
    assert output.stop_reason == "judge_sufficient"


@pytest.mark.parametrize("partial", [False, True])
def test_search_failure_is_archived_never_judged_as_complete(partial):
    from src.applications.tillegal.retrieval.errors import RetrievalErrorDetail

    plan, options, _ = fixture_rounds()
    if partial:
        plan["subqueries"].append({"text": "mục tiêu tiếp", "purpose": "topic"})
    retrieval = FixtureRetrieval(plan, options)
    actual = retrieval.search

    async def search(request):
        response = await actual(request)
        if len(retrieval.calls) == (2 if partial else 1):
            return response.model_copy(
                update={
                    "status": "FAILED",
                    "evidence": (),
                    "error": RetrievalErrorDetail(
                        category="DATABASE_FAILURE", code="FIXTURE_READ_FAILED", stage="read", message="fixture"
                    ),
                }
            )
        return response

    retrieval.search = search
    configured = setup(plan=plan, retrieval=retrieval)
    output = run(configured)
    assert output.workflow_status == "ERROR" and output.stop_reason == "search_failed"
    assert output.counters.search_rounds_completed == 1 and not configured[3].inputs
    assert output.search_rounds[0]["native_state"]["completeness"] == ("PARTIAL" if partial else "FAILED")
    assert output.summary_output is None


def test_failed_later_round_does_not_return_stale_success():
    from src.applications.tillegal.retrieval.errors import RetrievalErrorDetail

    plan, options, _ = fixture_rounds()
    retrieval = FixtureRetrieval(plan, options)
    actual = retrieval.search

    async def failing_second(request):
        result = await actual(request)
        if len(retrieval.calls) > 1:
            return result.model_copy(
                update={
                    "status": "FAILED",
                    "evidence": (),
                    "error": RetrievalErrorDetail(
                        category="DATABASE_FAILURE", code="FIXTURE_FAILED", stage="read", message="fixture"
                    ),
                }
            )
        return result

    retrieval.search = failing_second
    configured = setup(retrieval=retrieval)
    output = run(configured)
    assert output.workflow_status == "ERROR" and output.stop_reason == "search_failed"
    assert output.counters.search_rounds_completed == 2 and len(configured[3].inputs) == 1
    assert output.judge_carrier["adapted"]["judge_input"]["search_rounds_completed"] == 1
    assert len(output.evidence_archive["search_rounds"]) == 2 and output.summary_output is None


@pytest.mark.parametrize("code", ["GEMINI_RATE_LIMITED", "GEMINI_SERVICE_UNAVAILABLE", "INVALID_OUTPUT_REFERENCE"])
def test_allowlisted_retry_has_same_input_and_never_searches_again(code):
    judge = FixtureJudge(1, error_codes=[code])
    configured = setup(judge=judge, config={"retry_backoff_seconds": 0.0})
    output = run(configured)
    assert output.counters.judge_attempts == 2 and output.counters.judge_retries == 1
    assert len(configured[2].calls) == 1 and judge.inputs[0] == judge.inputs[1]
    assert output.stop_reason == "judge_sufficient" and not output.errors
    attempts = [e for e in output.events if e["stage"] == "judge" and e["phase"] == "started"]
    assert attempts[0]["round_id"] == attempts[1]["round_id"] == "round-1"
    assert attempts[0]["attempt_id"] != attempts[1]["attempt_id"]


@pytest.mark.parametrize(
    "code",
    [
        "PROVIDER_TIMEOUT",
        "PROVIDER_ERROR",
        "GEMINI_PERMISSION_DENIED",
        "GEMINI_INVALID_REQUEST",
        "JUDGE_INPUT_LIMIT",
    ],
)
def test_nonallowlisted_errors_not_retried(code):
    configured = setup(judge=FixtureJudge(1, error_codes=[code]))
    output = run(configured)
    assert output.workflow_status == "ERROR" and output.stop_reason == "judge_error"
    assert output.judge_status == "ERROR" and output.counters.judge_attempts == 1
    assert output.counters.judge_retries == 0 and len(configured[2].calls) == 1


def test_retry_budget_exhausted():
    configured = setup(
        judge=FixtureJudge(1, error_codes=["GEMINI_SERVICE_UNAVAILABLE"] * 3), config={"retry_backoff_seconds": 0.0}
    )
    output = run(configured)
    assert output.workflow_status == "ERROR" and output.counters.judge_attempts == 2
    assert output.counters.judge_retries == 1 and output.summary_output is None


def test_invalid_judge_schema_not_retried():
    judge = FixtureJudge(1)
    judge.generate = lambda messages: "invalid json"
    output = run(setup(judge=judge))
    assert output.errors == ["INVALID_OUTPUT_JSON"] and output.counters.judge_retries == 0


def test_refine_error_not_no_new_plan_and_failed_event_retained():
    output = run(setup(judge=FixtureJudge(99), complete=AsyncMock(return_value="invalid")))
    assert output.stop_reason == "refine_error" and output.workflow_status == "ERROR"
    assert output.counters.search_rounds_completed == 1
    assert any(e["stage"] == "refine" and e["phase"] == "failed" for e in output.events)


def test_summary_error_not_completed():
    summary = FixtureSummary()
    summary.generate = lambda messages: "invalid"
    output = run(setup(judge=FixtureJudge(1), summary=summary))
    assert output.stop_reason == "summary_error" and output.workflow_status == "ERROR"
    assert output.summary_output["status"] == "ERROR" and output.verification_status == "NOT_RUN"


def test_clarification_skips_search_and_refine():
    configured = setup(plan=understand("Có được không?"), deterministic=True)
    output = run(configured)
    assert output.stop_reason == "clarification_required" and output.workflow_status == "CLARIFICATION_REQUIRED"
    assert output.counters.search_rounds_completed == 0 and not configured[2].calls


@pytest.mark.parametrize("stage", ["search", "refine", "judge", "summary", "judge_retry"])
def test_cancellation_during_stages_no_further_attempt(stage):
    async def scenario():
        context = ExecutionContext(run_id="cancel-run", request_id="cancel-request")
        entered = asyncio.Event()
        thread_release = threading.Event()
        events = []

        async def sink(event):
            events.append(event)
            if event["stage"] == stage and event["phase"] == "started" and stage == "judge_retry":
                entered.set()

        configured = setup(
            audit_sink=sink,
            judge=FixtureJudge(
                1 if stage == "summary" else 99,
                error_codes=["GEMINI_SERVICE_UNAVAILABLE"] if stage == "judge_retry" else [],
            ),
            config={"retry_backoff_seconds": 10.0},
        )
        flow, question, retrieval, judge, summary, complete = configured
        if stage == "search":

            async def block(request):
                entered.set()
                await asyncio.Event().wait()

            retrieval.search = block
        elif stage == "refine":

            async def block(**kwargs):
                entered.set()
                await asyncio.Event().wait()

            complete.side_effect = block
        elif stage in {"judge", "summary"}:
            provider = judge if stage == "judge" else summary
            original = provider.generate
            loop = asyncio.get_running_loop()

            def block(messages):
                loop.call_soon_threadsafe(entered.set)
                assert thread_release.wait(3)
                return original(messages)

            provider.generate = block
        lifecycle = ExecutionLifecycle()
        task = asyncio.create_task(flow.execute(question, context, lifecycle=lifecycle))
        try:
            await asyncio.wait_for(entered.wait(), 2)
            context.cancellation_token.cancel("test cancellation")
            with pytest.raises((ExecutionCancelledError, asyncio.CancelledError)):
                await task
            assert lifecycle.snapshot.status is ExecutionStatus.CANCELLED
            assert not any(e["stage"] == "finalize" for e in events)
            if stage == "judge_retry":
                assert len(judge.inputs) == 1
        finally:
            thread_release.set()

    asyncio.run(scenario())


def test_cancellation_before_attempt_does_not_call_service():
    async def scenario():
        context = ExecutionContext(run_id="before", request_id="before")

        async def sink(event):
            if event["stage"] == "search" and event["phase"] == "started":
                context.cancellation_token.cancel()

        configured = setup(audit_sink=sink)
        with pytest.raises(asyncio.CancelledError):
            await configured[0].execute(configured[1], context)
        assert not configured[2].calls and not configured[3].inputs

    asyncio.run(scenario())


def test_global_deadline_not_reset_between_rounds():
    async def scenario():
        configured = setup(judge=FixtureJudge(99))
        flow, question, retrieval, judge, *_ = configured
        original = retrieval.search

        async def slow(request):
            await asyncio.sleep(0.08)
            return await original(request)

        retrieval.search = slow
        lifecycle = ExecutionLifecycle()
        start = perf_counter()
        with pytest.raises(TimeoutError):
            await flow.execute(
                question,
                ExecutionContext(run_id="timeout", request_id="timeout"),
                timeout_seconds=0.12,
                lifecycle=lifecycle,
            )
        assert perf_counter() - start < 0.5
        assert len(judge.inputs) < 3 and len(retrieval.calls) < 3
        assert lifecycle.snapshot.status is ExecutionStatus.FAILED

    asyncio.run(scenario())


def test_concurrent_requests_have_independent_store_and_counters():
    async def scenario():
        configured = setup(same_evidence=True)
        flow, question, *_ = configured
        results = await asyncio.gather(
            *[flow.execute(question, ExecutionContext(run_id=f"r{i}", request_id=f"q{i}")) for i in range(2)]
        )
        assert [r.counters.search_rounds_completed for r in results] == [2, 2]
        assert not set(results[0].evidence_archive["evidence_store"]) & set(
            results[1].evidence_archive["evidence_store"]
        )
        assert all(e["request_id"] == r.request_id for r in results for e in r.events)

    asyncio.run(scenario())


def test_input_limit_never_truncates_evidence():
    plan, options, _ = fixture_rounds()
    retrieval = FixtureRetrieval(plan, options)
    original = retrieval.search

    async def large(request):
        response = await original(request)
        evidence = source(1).model_copy(update={"content": "x" * 100000})
        return response.model_copy(update={"evidence": (evidence,)})

    retrieval.search = large
    output = run(setup(retrieval=retrieval))
    # A 100KB chunk fits the 110KB projection ceiling; the invariant is that the
    # evidence is never silently truncated to fit any ceiling.
    assert output.workflow_status == "COMPLETED"
    assert len(next(iter(output.evidence_archive["evidence_store"].values()))["native"]["content"]) == 100000
    assert output.summary_output is not None

    async def oversized(request):
        response = await original(request)
        evidence = source(1).model_copy(update={"content": "y" * 130000})
        return response.model_copy(update={"evidence": (evidence,)})

    retrieval.search = oversized
    output = run(setup(retrieval=retrieval))
    assert output.workflow_status == "ERROR" and output.stop_reason == "judge_error"
    assert len(next(iter(output.evidence_archive["evidence_store"].values()))["native"]["content"]) == 130000
    assert output.counters.search_rounds_completed == 1 and output.summary_output is None


@pytest.mark.parametrize(
    "config",
    [
        {"max_search_rounds": True},
        {"max_search_rounds": 0},
        {"max_search_rounds": 17},
        {"max_search_rounds": 2.5},
        {"max_judge_retries": True},
        {"max_judge_retries": -1},
        {"max_judge_retries": 4},
        {"no_progress_patience": 0},
        {"retry_backoff_seconds": float("inf")},
        {"retry_backoff_seconds": True},
    ],
)
def test_invalid_budgets(config):
    with pytest.raises(ValidationError):
        MultiRoundConfig(**config)


def test_recursion_limit_allows_maximum_business_budget():
    output = run(
        setup(
            judge=FixtureJudge(99),
            same_evidence=True,
            config={"max_search_rounds": 16, "max_judge_searches": 15, "no_progress_patience": 16},
        )
    )
    assert output.counters.search_rounds_completed == 16 and output.stop_reason == "search_budget_exhausted"


def test_explicit_live_opt_in_and_missing_refiner():
    configured = setup()
    plan, options, _ = fixture_rounds()
    pipeline = QuerySearch(configured[2], options, FixturePlanner(plan))
    judge = FixtureJudge()
    judge.mode = "live"
    with pytest.raises(ValueError, match="OPT_IN"):
        create_multi_round_workflow(pipeline, judge_provider=judge, summary_provider=FixtureSummary(), refiner=object())
    with pytest.raises(ValueError, match="REFINER"):
        MultiRoundWorkflow(pipeline, object(), object(), None)


@pytest.mark.parametrize("reported_code", ["GEMINI_SERVICE_UNAVAILABLE", "INVALID_OUTPUT_CONSISTENCY"])
def test_model_reported_transient_code_cannot_trigger_technical_retry(reported_code):
    from src.applications.tillegal.agents.judge.schemas import error_result

    judge = FixtureJudge(1)
    judge.generate = lambda messages: json.dumps(error_result(reported_code))
    output = run(setup(judge=judge))
    assert output.workflow_status == "ERROR" and output.counters.judge_attempts == 1
    assert output.counters.judge_retries == 0


def test_gemini_bridge_stays_on_owner_loop_across_rounds(monkeypatch):
    from pathlib import Path

    from src.applications.tillegal.agents.judge.agent import JudgeAgent
    from src.applications.tillegal.agents.response.agent import SummaryAgent

    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[2] / "scripts"))
    from src.applications.tillegal.agents.judge.schemas import OUTPUT_SCHEMA
    from src.applications.tillegal.agents.response.schemas import LLM_OUTPUT_SCHEMA
    from src.applications.tillegal.owner_loop_provider import OwnerLoopProvider

    loops = []
    fixture_judge, fixture_summary = FixtureJudge(2), FixtureSummary()

    class FakeCompletion:
        def __init__(self, *args, **kwargs):
            pass

        async def __call__(self, **kwargs):
            loops.append(asyncio.get_running_loop())
            await asyncio.sleep(0)
            properties = kwargs["schema"]["properties"]
            if "status" in properties:
                return fixture_judge.generate([{"content": kwargs["user"]}])
            if "units" in properties:
                return fixture_summary.generate([{"content": kwargs["user"]}])
            data = json.loads(kwargs["user"])
            return json.dumps(
                {
                    "reason_code": "GAP_SEARCH",
                    "candidates": [
                        {
                            "text": "truy vấn mới trên owner loop",
                            "purpose": "topic",
                            "issue_ids": [i["issue_id"] for i in data["incomplete_issues"]],
                        }
                    ],
                }
            )

    async def scenario():
        owner = asyncio.get_running_loop()
        plan, options, _ = fixture_rounds()
        retrieval = FixtureRetrieval(plan, options)
        pipeline = QuerySearch(retrieval, options, FixturePlanner(plan))
        flow = MultiRoundWorkflow(
            pipeline,
            JudgeAgent(OwnerLoopProvider(FakeCompletion(), "fixture", owner, OUTPUT_SCHEMA, OUTPUT_SCHEMA)),
            SummaryAgent(OwnerLoopProvider(FakeCompletion(), "fixture", owner, LLM_OUTPUT_SCHEMA, LLM_OUTPUT_SCHEMA)),
            QueryRefiner(FakeCompletion(), "fixture"),
        )
        output = await flow.execute(plan["original"], ExecutionContext(run_id="owner", request_id="owner"))
        assert output.counters.search_rounds_completed == 2
        assert len(loops) == 4 and all(loop is owner for loop in loops)

    asyncio.run(scenario())


def test_late_worker_result_after_timeout_does_not_start_retry_or_summary():
    async def scenario():
        entered = asyncio.Event()
        finished = asyncio.Event()
        release = threading.Event()
        events = []

        async def sink(event):
            events.append(event)

        judge = FixtureJudge(1, error_codes=["GEMINI_SERVICE_UNAVAILABLE"])
        actual = judge.generate
        loop = asyncio.get_running_loop()

        def block(messages):
            loop.call_soon_threadsafe(entered.set)
            try:
                assert release.wait(2)
                return actual(messages)
            finally:
                loop.call_soon_threadsafe(finished.set)

        judge.generate = block
        configured = setup(judge=judge, audit_sink=sink)
        task = asyncio.create_task(
            configured[0].execute(
                configured[1], ExecutionContext(run_id="late", request_id="late"), timeout_seconds=0.1
            )
        )
        try:
            await asyncio.wait_for(entered.wait(), 1)
            with pytest.raises(TimeoutError):
                await task
            release.set()
            await asyncio.wait_for(finished.wait(), 1)
            assert not any(e["stage"] in {"judge_retry", "summary", "finalize"} for e in events)
            assert not any(e["stage"] == "judge" and e["phase"] == "finished" for e in events)
            assert len(judge.inputs) == 1
            assert any(
                e["stage"] == "workflow" and e["phase"] == "interrupted" and e["code"] == "QA_TIMEOUT" for e in events
            )
        finally:
            release.set()

    asyncio.run(scenario())


def test_owner_loop_bridge_rejects_sync_call_on_owner_loop():
    from src.applications.tillegal.agents.judge.support import GenerationError
    from src.applications.tillegal.owner_loop_provider import OwnerLoopProvider

    async def scenario():
        complete = AsyncMock()
        bridge = OwnerLoopProvider(complete, "fixture", asyncio.get_running_loop(), {}, {})
        with pytest.raises(GenerationError, match="PROVIDER_SYNC_CALL_ON_OWNER_LOOP"):
            bridge.generate([{"content": "system"}, {"content": "user"}])
        complete.assert_not_called()

    asyncio.run(scenario())


def test_owner_loop_bridge_timeout_is_terminal_not_retried():
    from src.applications.tillegal.agents.judge.agent import JudgeAgent
    from src.applications.tillegal.agents.judge.schemas import OUTPUT_SCHEMA
    from src.applications.tillegal.agents.response.agent import SummaryAgent
    from src.applications.tillegal.owner_loop_provider import OwnerLoopProvider

    async def scenario():
        calls = []
        cancelled = asyncio.Event()

        async def complete(**kwargs):
            calls.append(kwargs)
            try:
                await asyncio.Event().wait()
            finally:
                cancelled.set()

        plan, options, _ = fixture_rounds()
        configured = setup()
        summary = FixtureSummary()
        bridge = OwnerLoopProvider(
            complete, "fixture", asyncio.get_running_loop(), OUTPUT_SCHEMA, OUTPUT_SCHEMA, timeout_seconds=0.02
        )
        flow = MultiRoundWorkflow(
            QuerySearch(configured[2], options, FixturePlanner(plan)),
            JudgeAgent(bridge),
            SummaryAgent(summary),
            QueryRefiner(AsyncMock(), "fixture"),
        )
        output = await flow.execute(plan["original"], ExecutionContext(run_id="bridge", request_id="bridge"))
        await asyncio.wait_for(cancelled.wait(), 1)
        assert output.errors == ["PROVIDER_TIMEOUT"] and output.counters.judge_retries == 0
        assert len(calls) == 1 and not summary.inputs

    asyncio.run(scenario())


@pytest.mark.parametrize("judge_budget,expected", [(0, 1), (1, 2), (2, 3)])
def test_judge_search_budget_reserves_verify_rounds(judge_budget, expected):
    output = run(
        setup(
            judge=FixtureJudge(99),
            config={
                "max_search_rounds": 5,
                "max_judge_searches": judge_budget,
            },
        )
    )
    assert output.counters.search_rounds_completed == expected
    assert output.counters.refine_calls == expected - 1
    assert output.stop_reason == "search_budget_exhausted"


def test_second_round_token_limit_returns_error_for_latest_carrier():
    from src.applications.tillegal.agents.judge.support import GenerationError

    judge = FixtureJudge(99)
    generate = judge.generate

    def limited(messages):
        if json.loads(messages[-1]["content"])["search_rounds_completed"] == 2:
            raise GenerationError("GEMINI_INPUT_TOKEN_LIMIT")
        return generate(messages)

    judge.generate = limited
    configured = setup(judge=judge)
    output = run(configured)
    assert output.workflow_status == "ERROR"
    assert output.errors == ["GEMINI_INPUT_TOKEN_LIMIT"]
    assert output.counters.search_rounds_completed == 2
    assert output.judge_carrier["adapted"]["judge_input"]["search_rounds_completed"] == 2
    assert output.summary_output is None and not configured[4].inputs
    assert output.counters.judge_retries == 0


@pytest.mark.parametrize("always_invalid", [False, True])
def test_judge_consistency_correction_is_bounded_without_research(always_invalid):
    judge = FixtureJudge(1)
    generate = judge.generate
    prompts = []

    def inconsistent_first(messages):
        prompts.append(deepcopy(messages))
        raw = generate(messages)
        if len(prompts) == 1 or always_invalid:
            result = json.loads(raw)
            result["status"] = "INSUFFICIENT"
            # A full issue set with no missing items contradicts INSUFFICIENT.
            result["missing_items"] = []
            return json.dumps(result)
        return raw

    judge.generate = inconsistent_first
    configured = setup(judge=judge, config={"retry_backoff_seconds": 0.0})
    result = run(configured)
    assert result.counters.judge_attempts == 2
    assert result.counters.judge_retries == 1
    assert len(configured[2].calls) == 1
    assert prompts[0][1] == prompts[1][1]
    assert "INVALID_OUTPUT_CONSISTENCY" in prompts[1][0]["content"]
    if always_invalid:
        assert result.workflow_status == "ERROR"
        assert "INVALID_OUTPUT_CONSISTENCY" in result.errors
        assert result.summary_output is None
    else:
        assert result.workflow_status == "COMPLETED"
        assert result.stop_reason == "judge_sufficient"


@pytest.mark.parametrize("always_invalid", [False, True])
def test_judge_reference_correction_is_bounded_without_research(always_invalid):
    judge = FixtureJudge(1)
    generate = judge.generate
    prompts = []

    def invalid_reference_first(messages):
        prompts.append(deepcopy(messages))
        raw = generate(messages)
        if len(prompts) == 1 or always_invalid:
            result = json.loads(raw)
            result["usable_evidence_ids"] = ["E:foreign-uuid"]
            return json.dumps(result)
        return raw

    judge.generate = invalid_reference_first
    configured = setup(judge=judge, config={"retry_backoff_seconds": 0.0})
    result = run(configured)
    assert result.counters.judge_attempts == 2
    assert result.counters.judge_retries == 1
    assert len(configured[2].calls) == 1
    assert prompts[0][1] == prompts[1][1]
    assert "INVALID_OUTPUT_REFERENCE" in prompts[1][0]["content"]
    if always_invalid:
        assert result.workflow_status == "ERROR"
        assert "INVALID_OUTPUT_REFERENCE" in result.errors
        assert result.summary_output is None
    else:
        assert result.workflow_status == "COMPLETED"
