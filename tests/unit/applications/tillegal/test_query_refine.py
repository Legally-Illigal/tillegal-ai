"""Refine contracts, context isolation and Search compatibility; no network/model calls."""

import asyncio
import json
import unicodedata
from copy import deepcopy
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest

from examples.query_refine_offline import QUESTION, fixture_context
from src.applications.tillegal.agents.judge.schemas import error_result
from src.applications.tillegal.agents.query.agent import QueryPlan
from src.applications.tillegal.agents.query.refine import QueryRefineError, QueryRefiner, RefineLimits, normalize_query
from src.applications.tillegal.agents.search.agent import search
from src.applications.tillegal.retrieval.contracts import RetrievalResponse


def candidate(iid, text="tìm ngoại lệ nghĩa vụ báo trước", **changes):
    return {"text": text, "purpose": "question_part", "issue_ids": [iid], **changes}


def run(candidates=None, *, context=None, reason="GAP_SEARCH", raw=None, limits=None):
    plan, carrier, day, history = context or fixture_context()
    iid = next(iter(carrier.adapted.issue_map))
    proposal = {"candidates": [candidate(iid)] if candidates is None else candidates, "reason_code": reason}
    provider = AsyncMock(return_value=json.dumps(proposal, ensure_ascii=False) if raw is None else raw)
    agent = QueryRefiner(provider, "fixture/refine", limits=limits or RefineLimits())
    return asyncio.run(agent.refine(QUESTION, plan, carrier, day, history)), provider


def test_ready_preserves_context_and_no_mutation():
    context = fixture_context()
    before = deepcopy(context)
    result, provider = run(context=context)
    assert result.status == "READY" and result.reason_code == "NEW_GAP_QUERIES"
    original = context[0]
    assert result.plan.model_dump(exclude={"subqueries", "search_objectives"}) == QueryPlan.model_validate(
        original
    ).model_dump(exclude={"subqueries", "search_objectives"})
    assert context == before
    assert provider.await_count == 1
    payload = json.loads(provider.call_args.kwargs["user"])
    assert payload["missing_items"] == context[1].judge_result["missing_items"]
    assert payload["executed_query_history"] == context[3]
    assert "evidence" not in payload  # no unnecessary source-content prompt


def test_dedup_reindexes_and_merges_issue_associations():
    context = fixture_context()
    ids = list(context[1].adapted.issue_map)
    old = context[3][0]
    result, _ = run(
        [
            candidate(ids[0], "  " + old.upper() + "  "),
            candidate(ids[1], "Ngoại lệ báo trước"),
            candidate(ids[0], unicodedata.normalize("NFD", "ngoại lệ   báo trước")),
            candidate(ids[0], "nghĩa vụ bồi thường"),
        ],
        context=context,
    )
    assert len(result.plan.subqueries) == 2
    assert [o.model_dump() for o in result.plan.search_objectives] == [
        {"query_index": 0, "issue_indices": [0, 1]},
        {"query_index": 1, "issue_indices": [0]},
    ]
    assert [a.action for a in result.audit] == [
        "EXECUTED_DUPLICATE",
        "KEPT",
        "CANDIDATE_DUPLICATE",
        "KEPT",
    ]
    assert result.audit[2].query_index == 0
    assert result.audit[2].text != result.audit[1].text  # exact original retained


@pytest.mark.parametrize("left,right", [("báo trước", "bao truoc"), ("có bồi thường", "không bồi thường")])
def test_different_meanings_not_collapsed(left, right):
    context = fixture_context()
    iid = next(iter(context[1].adapted.issue_map))
    result, _ = run([candidate(iid, left), candidate(iid, right)], context=context)
    assert len(result.plan.subqueries) == 2
    assert normalize_query(left) != normalize_query(right)


def test_all_repeated_is_no_new_plan():
    context = fixture_context()
    iid = next(iter(context[1].adapted.issue_map))
    result, _ = run([candidate(iid, context[3][0])], context=context)
    assert result.status == "NO_NEW_PLAN" and result.plan is None
    assert result.reason_code == "ALL_QUERIES_REPEATED"


@pytest.mark.parametrize("reason", ["NO_SEARCHABLE_GAP", "MISSING_USER_FACTS"])
def test_no_searchable_gap_and_user_fact_gap(reason):
    result, _ = run([], reason=reason)
    assert result.status == "NO_NEW_PLAN" and result.reason_code == reason and result.plan is None


@pytest.mark.parametrize(
    "raw",
    [
        "{}",
        "not json",
        '{"candidates":[],"candidates":[],"reason_code":"NO_SEARCHABLE_GAP"}',
        '{"candidates":[],"reason_code":"GAP_SEARCH"}',
        '{"candidates":[],"reason_code":"NO_SEARCHABLE_GAP","original":"changed"}',
        '{"candidates":NaN,"reason_code":"NO_SEARCHABLE_GAP"}',
    ],
)
def test_malformed_model_output_is_error(raw):
    with pytest.raises(QueryRefineError, match="QUERY_REFINE_INVALID_RESPONSE"):
        run(raw=raw)


def test_foreign_model_issue_is_error_even_for_repeated_query():
    context = fixture_context()
    with pytest.raises(QueryRefineError, match="QUERY_REFINE_INVALID_RESPONSE"):
        run([candidate("foreign-id", context[3][0])], context=context)


@pytest.mark.parametrize("change", ["question", "plan", "date", "history", "mapping", "feedback", "bare"])
def test_bad_context_rejected_before_provider(change):
    plan, carrier, day, history = fixture_context()
    question = QUESTION
    if change == "question":
        question += "?"
    elif change == "plan":
        plan["issues"][0] = "changed"
    elif change == "date":
        day = "2026-02-30"
    elif change == "history":
        history = []
    elif change == "mapping":
        carrier.adapted.issue_map[next(iter(carrier.adapted.issue_map))]["issue_index"] = 1
    elif change == "feedback":
        carrier.judge_result["issue_checks"][0]["issue_id"] = "foreign"
    elif change == "bare":
        carrier = carrier.judge_result
    provider = AsyncMock()
    with pytest.raises(QueryRefineError, match="QUERY_REFINE_INVALID_INPUT"):
        asyncio.run(QueryRefiner(provider, "fixture").refine(question, plan, carrier, day, history))
    provider.assert_not_called()


def test_error_judge_not_insufficient():
    plan, carrier, day, history = fixture_context()
    carrier = replace(carrier, judge_result=error_result("FIXTURE_ERROR"))
    with pytest.raises(QueryRefineError, match="QUERY_REFINE_REQUIRES_INSUFFICIENT"):
        run(context=(plan, carrier, day, history))


def test_sufficient_judge_not_insufficient():
    from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult, adapt_search
    from tests.unit.applications.tillegal.test_judge_native import args, response, state

    native = state()
    adapted = adapt_search(native, **args())
    carrier = NativeJudgeResult(adapted, response(adapted), {})
    provider = AsyncMock()
    history = [*adapted.judge_input["query_text_history"], *(r.query for r in native["requests"])]
    with pytest.raises(QueryRefineError, match="QUERY_REFINE_REQUIRES_INSUFFICIENT"):
        asyncio.run(
            QueryRefiner(provider, "fixture").refine(
                native["plan"]["original"],
                native["plan"],
                carrier,
                adapted.judge_input["as_of_date"],
                history,
            )
        )
    provider.assert_not_called()


@pytest.mark.parametrize(
    "error,code",
    [
        (TimeoutError("private"), "QUERY_REFINE_TIMEOUT"),
        (RuntimeError("private"), "QUERY_REFINE_PROVIDER_ERROR"),
    ],
)
def test_provider_errors_are_not_no_new_plan(error, code):
    plan, carrier, day, history = fixture_context()
    provider = AsyncMock(side_effect=error)
    with pytest.raises(QueryRefineError, match=code) as exc:
        asyncio.run(QueryRefiner(provider, "fixture").refine(QUESTION, plan, carrier, day, history))
    assert "private" not in str(exc.value)
    assert provider.await_count == 1


def test_timeout_and_cancellation_propagation():
    async def scenario(cancel=False):
        entered = asyncio.Event()

        async def block(**kwargs):
            entered.set()
            await asyncio.Event().wait()

        plan, carrier, day, history = fixture_context()
        agent = QueryRefiner(block, "fixture", timeout_seconds=0.02 if not cancel else 15)
        task = asyncio.create_task(agent.refine(QUESTION, plan, carrier, day, history))
        await entered.wait()
        if cancel:
            task.cancel()
        with pytest.raises(asyncio.CancelledError if cancel else QueryRefineError):
            await task

    asyncio.run(scenario())
    asyncio.run(scenario(True))


@pytest.mark.parametrize(
    "limits",
    [
        RefineLimits(max_input_bytes=1024),
        RefineLimits(max_prompt_bytes=1024),
        RefineLimits(max_history_queries=1),
    ],
)
def test_bounded_input(limits):
    with pytest.raises(QueryRefineError):
        run(limits=limits)


def test_output_bound():
    with pytest.raises(QueryRefineError, match="QUERY_REFINE_INVALID_RESPONSE"):
        run(raw=" " * 129, limits=RefineLimits(max_output_chars=128))


def test_two_requests_do_not_mix_and_proposals_are_not_executed_history():
    async def scenario():
        async def complete(**kwargs):
            payload = json.loads(kwargs["user"])
            await asyncio.sleep(0)
            return json.dumps(
                {
                    "reason_code": "GAP_SEARCH",
                    "candidates": [
                        candidate(payload["incomplete_issues"][0]["issue_id"], payload["next_queries"][0]["text"]),
                    ],
                }
            )

        agent = QueryRefiner(complete, "fixture")
        contexts = [fixture_context(), fixture_context()]
        for index, context in enumerate(contexts):
            iid = next(iter(context[1].adapted.issue_map))
            context[1].judge_result["next_queries"] = [{"text": f"ngoại lệ loại {index}", "target_issue_id": iid}]
        results = await asyncio.gather(*[agent.refine(QUESTION, p, c, d, h) for p, c, d, h in contexts])
        assert [r.plan.subqueries[0].text for r in results] == ["ngoại lệ loại 0", "ngoại lệ loại 1"]

    asyncio.run(scenario())


def test_ready_plan_can_be_consumed_by_real_search_contract():
    result, _ = run()

    class FakeRetrieval:
        async def search(self, request):
            _, carrier, _, _ = fixture_context()
            raw = deepcopy(carrier.adapted.native_context["responses"][0])
            raw.update(request.model_dump(mode="json"), query_used=request.query)
            return RetrievalResponse.model_validate(raw)

    from src.applications.tillegal.agents.search.agent import SearchOptions

    _, carrier, _, _ = fixture_context()
    options = SearchOptions.model_validate(
        {k: carrier.adapted.native_context["requests"][0][k] for k in SearchOptions.model_fields}
    )
    searched = asyncio.run(search(result.plan.model_dump(), FakeRetrieval(), options))
    assert searched["status"] == "COMPLETED"
    assert searched["requests"][0].query == result.plan.subqueries[0].text


@pytest.mark.parametrize("change", ["valid_other_date", "missing_issues", "clarification", "next_query_issue"])
def test_additional_context_guards(change):
    plan, carrier, day, history = fixture_context()
    if change == "valid_other_date":
        day = "2026-11-28"
    elif change == "missing_issues":
        plan["issues"] = []
        plan["search_objectives"] = []
    elif change == "clarification":
        plan["clarification"] = "Cần thêm dữ kiện"
    else:
        carrier.judge_result["next_queries"] = [{"text": "tìm quy định", "target_issue_id": "foreign"}]
    provider = AsyncMock()
    with pytest.raises(QueryRefineError, match="QUERY_REFINE_INVALID_INPUT"):
        asyncio.run(QueryRefiner(provider, "fixture").refine(QUESTION, plan, carrier, day, history))
    provider.assert_not_called()


def test_model_cannot_rewrite_plan_or_issue_fields():
    context = fixture_context()
    iid = next(iter(context[1].adapted.issue_map))
    raw = json.dumps({"reason_code": "GAP_SEARCH", "candidates": [candidate(iid)], "issues": ["changed"]})
    with pytest.raises(QueryRefineError, match="QUERY_REFINE_INVALID_RESPONSE"):
        run(raw=raw, context=context)
