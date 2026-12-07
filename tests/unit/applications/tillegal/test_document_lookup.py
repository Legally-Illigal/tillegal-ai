"""Identity lookup is not current-law advice or a trusted legal validity proof."""

import asyncio
import json
from datetime import UTC, date, datetime
from unittest.mock import AsyncMock

import pytest

from src.application.services.document_lookup import select_document
from src.application.services.retrieval_service import RetrievalService
from src.applications.tillegal.agents.contract_v2 import SearchEnvelopeV2
from src.applications.tillegal.agents.evidence.accumulator import accumulate_rounds, make_search_round
from src.applications.tillegal.agents.query.agent import understand
from src.applications.tillegal.agents.query.document import DocumentTarget, document_question, number_key
from src.applications.tillegal.agents.query.semantic import SemanticQueryAgent
from src.applications.tillegal.agents.search.agent import SearchOptions, search
from src.applications.tillegal.retrieval.contracts import DocumentLookupResponse, RetrievalRequest
from tests.unit.applications.tillegal.retrieval.test_service import Unused, chunk_row, source_row

STATUS = "Thông tư 01/2007/TT-BKHCN còn hiệu lực không?"
REPLACEMENT = "Thông tư 01/2007/TT-BKHCN còn hiệu lực không và được thay thế bởi văn bản nào?"


def options():
    return SearchOptions(
        mode="bm25", top_k=10, as_of_date=date(2026, 12, 4), allowed_usage_policies=("EXPERIMENTAL_ONLY",)
    )


def source(**changes):
    return source_row(
        document_number="01/2007/TT-BKHCN",
        document_type="Thông tư",
        issuing_authority="Bộ Khoa học và Công nghệ",
        effective_from="2007-05-09",
        effective_to="2023-11-30",
        effect_status_reported="Hết hiệu lực toàn bộ",
        **changes,
    )


class Documents:
    def __init__(self, sources=None):
        self.sources = [source()] if sources is None else sources
        self.calls = []

    async def resolve(self, target, request):
        self.calls.append((target, request))
        selected = select_document(self.sources, target, request.allowed_usage_policies)
        if selected is None:
            return None
        return (
            selected,
            [chunk_row()],
            {
                "total_chunks": 173,
                "observed_at": datetime(2026, 12, 4, tzinfo=UTC),
                "database_snapshot": "synthetic-read-snapshot",
            },
        )


def service(documents=None):
    return RetrievalService(
        Unused(),
        Unused(),
        Unused(),
        Unused(),
        lambda text: tuple(text.split()),
        document_lookup=documents or Documents(),
    )


def test_expired_document_resolves_without_legal_proof_and_roundtrips():
    state = asyncio.run(search(understand(STATUS), service(), options()))
    assert state["status"] == "COMPLETED"
    response = state["responses"][0]
    assert response.status == "OK" and response.evidence[0].effective_to == date(2023, 11, 30)
    assert response.document_binding.legal_validity == "UNVERIFIED"
    assert response.document_binding.total_chunks == 173 and response.document_binding.included_chunks == 1
    assert "DOCUMENT_CONTENT_PARTIAL" in state["warnings"]
    assert response.evidence[0].hash_check == "MATCHED_STORED"
    assert response.evidence[0].score_kind == "DOCUMENT_IDENTITY"
    assert DocumentLookupResponse.model_validate_json(response.model_dump_json()) == response
    round_ = make_search_round(state, round_id="r1", round_index=0, request_id="test", options=options())
    restored = SearchEnvelopeV2.restore_subtypes(json.loads(json.dumps(round_.native_state)))
    assert isinstance(restored["responses"][0], DocumentLookupResponse)
    archive = accumulate_rounds([round_], request_id="test", canonical_plan=understand(STATUS), options=options())
    assert archive.evidence_store
    from src.applications.tillegal.agents.judge.multiround import adapt_rounds

    assert adapt_rounds(archive).judge_input["evidence"]


def test_current_law_advice_keeps_existing_eligibility():
    from src.application.services.retrieval_service import _SourceRow
    from src.applications.tillegal.retrieval.errors import RetrievalServiceError

    question = "Tư vấn quy định hiện hành về nhãn hiệu theo Thông tư 01/2007/TT-BKHCN"
    assert all(q["purpose"] != "document_lookup" for q in understand(question)["subqueries"])
    with pytest.raises(RetrievalServiceError) as exc:
        service()._check_eligibility(
            _SourceRow.model_validate(source()), RetrievalRequest(query=question, **options().model_dump())
        )
    assert exc.value.detail.code == "ELIGIBILITY_CHANGED"


@pytest.mark.parametrize("near", ["101/2007/TT-BKHCN", "01/20070/TT-BKHCN", "01/2007/TT-BTC"])
def test_near_document_numbers_are_not_matches(near):
    wrong = {**source(), "document_number": near}
    state = asyncio.run(search(understand(STATUS), service(Documents([wrong])), options()))
    assert state["responses"][0].error.code == "DOCUMENT_LOOKUP_NOT_FOUND"
    assert not state["evidence"]


def test_missing_source_never_falls_back_to_topic_or_related_search():
    svc = service(Documents([]))
    svc.search = AsyncMock(side_effect=AssertionError("No unrelated fallback"))
    state = asyncio.run(search(understand(REPLACEMENT), svc, options()))
    assert state["responses"][0].error.code == "DOCUMENT_LOOKUP_NOT_FOUND"
    assert state["skipped_subqueries"] == (1,) and not state["evidence"]
    svc.search.assert_not_called()
    from src.application.services.consultation_errors import failure_for_codes

    public_failure = failure_for_codes([state["responses"][0].error.code])
    assert public_failure.code == "QA_DOCUMENT_NOT_FOUND" and not public_failure.retryable
    assert "Chưa tìm thấy" in public_failure.message


@pytest.mark.parametrize("question", ["Thông tư 01/2007/TT-BKHCN", "01/2007/TT-BKHCN"])
def test_bare_identifier_clarifies_before_provider_or_search(question):
    complete = AsyncMock(side_effect=AssertionError("No Gemini"))
    plan = asyncio.run(SemanticQueryAgent(complete, "fixture/model").understand(question))
    assert plan["clarification"] and not plan["issues"]
    complete.assert_not_called()
    svc = service()
    state = asyncio.run(search(plan, svc, options()))
    assert state["status"] == "CLARIFICATION_REQUIRED" and not state["requests"]


def test_status_and_replacement_remain_separate_and_ordered():
    complete = AsyncMock(side_effect=AssertionError("No Gemini for explicit document question"))
    plan = asyncio.run(SemanticQueryAgent(complete, "fixture/model").understand(REPLACEMENT))
    assert len(plan["issues"]) == 2
    assert [q["purpose"] for q in plan["subqueries"]] == ["document_lookup", "related_document"]
    assert all("01/2007/TT-BKHCN" in q["text"] for q in plan["subqueries"])
    assert "REPLACEMENT_RELATION_REQUIRES_EVIDENCE" in plan["planning_warnings"]
    svc = service()
    order = []
    original = svc.search_document

    async def resolve(request, target):
        order.append("identity")
        return await original(request, target)

    async def related(request):
        order.append("related")
        assert request.purpose == "current_advice"
        from uuid import uuid4

        from src.applications.tillegal.retrieval.contracts import RetrievalResponse

        return RetrievalResponse(
            **request.model_dump(),
            request_id=uuid4(),
            query_used=request.query,
            selected_index_name="fixture",
            index=None,
            status="NO_MATCH",
            retrieved_at=datetime.now(UTC),
        )

    svc.search_document = resolve
    svc.search = related
    state = asyncio.run(search(plan, svc, options()))
    assert order == ["identity", "related"]
    assert len(state["evidence"]) == 1 and state["responses"][1].status == "NO_MATCH"
    assert state["evidence"][0].occurrences[0].issue_indices == (0,)
    assert state["responses"][0].document_binding.legal_validity == "UNVERIFIED"


@pytest.mark.parametrize(
    "question",
    [
        STATUS,
        "Nội dung Thông tư 01/2007/TT-BKHCN là gì?",
        "Thông tư 01/2007/TT-BKHCN: nội dung văn bản này là gì?",
        "Văn bản nào thay thế Thông tư 01/2007/TT-BKHCN?",
    ],
)
def test_explicit_document_goals_use_lookup(question):
    plan = understand(question)
    assert not plan["clarification"] and plan["subqueries"][0]["purpose"] == "document_lookup"


@pytest.mark.parametrize("goal", ["còn hiệu lực không?", "hết hiệu lực chưa?", "có hiệu lực không?"])
def test_authority_and_type_are_exact_metadata_requirements(goal):
    parsed = document_question("Thông tư 01/2007/TT-BKHCN của Bộ Khoa học và Công nghệ " + goal)
    assert parsed[0].authority == "bộ khoa học và công nghệ"
    assert select_document([source()], parsed[0], ("EXPERIMENTAL_ONLY",))
    assert select_document([source()], DocumentTarget(parsed[0].number, "nghị định"), ("EXPERIMENTAL_ONLY",)) is None
    assert (
        select_document(
            [source()], DocumentTarget(parsed[0].number, "thông tư", "bộ tài chính"), ("EXPERIMENTAL_ONLY",)
        )
        is None
    )
    assert number_key("01 / 2007 / TT–BKHCN") == number_key("1/2007/tt-bkhcn")


def test_normalized_number_span_survives_plan_and_lookup():
    question = "Thông tư 01 / 2007 / TT–BKHCN còn hiệu lực không?"
    plan = understand(question)
    assert plan["citations"][0]["text"] == "01 / 2007 / TT–BKHCN"
    state = asyncio.run(search(plan, service(), options()))
    assert state["responses"][0].document_binding.document_number == "01/2007/TT-BKHCN"


def test_policy_and_identity_ambiguity_still_fail_closed():
    for sources, code in [
        ([{**source(), "usage_policy": "PRIVATE"}], "DOCUMENT_LOOKUP_POLICY_EXCLUDED"),
        ([source(), source()], "DOCUMENT_LOOKUP_SOURCE_AMBIGUOUS"),
    ]:
        state = asyncio.run(search(understand(STATUS), service(Documents(sources)), options()))
        assert state["responses"][0].error.code == code
        assert not state["evidence"]


def test_title_mentions_cannot_override_canonical_identity():
    wrong = {**source(), "document_number": "101/2007/TT-BKHCN", "title": "Thông tư 01/2007/TT-BKHCN"}
    state = asyncio.run(search(understand(STATUS), service(Documents([wrong])), options()))
    assert state["responses"][0].error.code == "DOCUMENT_LOOKUP_NOT_FOUND"


def test_fixture_full_workflow_keeps_provenance_without_claiming_validity():
    from examples.orchestrator_multiround_offline import FixtureJudge, FixtureSummary
    from src.applications.tillegal.agents.query.refine import QueryRefiner
    from src.applications.tillegal.agents.verify.context import ContextBuilder
    from src.framework.runtime.execution_context import ExecutionContext
    from src.multi_round_bootstrap import create_multi_round_workflow
    from src.query_search_bootstrap import QuerySearch

    class ExtractiveSummary(FixtureSummary):
        def generate(self, messages):
            payload = json.loads(messages[-1]["content"])
            result = json.loads(super().generate(messages))
            for unit in result["units"]:
                unit["text"] = next(
                    e["content"] for e in payload["evidence"] if e["evidence_id"] == unit["evidence_ids"][0]
                )
            return json.dumps(result)

    workflow = create_multi_round_workflow(
        QuerySearch(service(), options()),
        judge_provider=FixtureJudge(1),
        summary_provider=ExtractiveSummary(),
        refiner=QueryRefiner(
            AsyncMock(side_effect=AssertionError("No refine on sufficient fixture")), "fixture/refine"
        ),
        config={"max_search_rounds": 1},
    )
    output = asyncio.run(workflow.execute(STATUS, ExecutionContext(request_id="doc", run_id="doc")))
    assert output.workflow_status == "COMPLETED" and output.verification_status == "NOT_RUN"
    assert output.summary_output["citations"][0]["effective_to"] == "2023-11-30"
    contexts, pairs, errors = ContextBuilder().build(
        output.summary_output["claims"][0], output.summary_output["citations"]
    )
    assert contexts and not errors
    assert all(p["dimensions"]["temporal_validity"].outcome == "UNKNOWN" for p in pairs.values())


def test_missing_identity_is_public_not_found_without_judge_or_summary():
    from examples.orchestrator_multiround_offline import FixtureJudge, FixtureSummary
    from src.application.services.consultation_errors import workflow_failure
    from src.applications.tillegal.agents.query.refine import QueryRefiner
    from src.framework.runtime.execution_context import ExecutionContext
    from src.multi_round_bootstrap import create_multi_round_workflow
    from src.query_search_bootstrap import QuerySearch

    judge, summary = FixtureJudge(1), FixtureSummary()
    workflow = create_multi_round_workflow(
        QuerySearch(service(Documents([])), options()),
        judge_provider=judge,
        summary_provider=summary,
        refiner=QueryRefiner(AsyncMock(side_effect=AssertionError("No refine")), "fixture/refine"),
        config={"max_search_rounds": 1},
    )
    output = asyncio.run(workflow.execute(REPLACEMENT, ExecutionContext(request_id="missing", run_id="missing")))
    assert output.workflow_status == "ERROR" and output.stop_reason == "search_failed"
    assert not judge.inputs and not summary.inputs
    assert workflow_failure(output).code == "QA_DOCUMENT_NOT_FOUND"
