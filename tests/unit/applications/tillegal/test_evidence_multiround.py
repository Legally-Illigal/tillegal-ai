"""Native rounds/store and Judge/Summary consumers. All data/services/providers are synthetic."""

import asyncio
import json
from copy import deepcopy
from dataclasses import asdict
from unittest.mock import AsyncMock, Mock

import pytest

from examples.evidence_multiround_offline import (
    REQUEST_ID,
    fixture_judge_output,
    fixture_rounds,
    fixture_summary_output,
    native_state,
)
from src.applications.tillegal.agents.evidence.accumulator import (
    AccumulationError,
    AccumulationLimits,
    accumulate_rounds,
    append_round,
    make_search_round,
    validate_aggregate,
)
from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult, adapt_search, restore_judge_carrier
from src.applications.tillegal.agents.judge.agent import FixtureJudgeProvider, JudgeAgent
from src.applications.tillegal.agents.judge.multiround import adapt_rounds, evaluate_rounds
from src.applications.tillegal.agents.query.refine import QueryRefiner
from src.applications.tillegal.agents.response.adapter import adapt_judge
from src.applications.tillegal.agents.response.agent import FixtureSummaryProvider, SummaryAgent
from src.applications.tillegal.agents.search.agent import _finish


def aggregate(rounds=None, *, request_id=REQUEST_ID, limits=None):
    plan, options, fixture = fixture_rounds(request_id=request_id)
    return accumulate_rounds(
        fixture if rounds is None else rounds,
        request_id=request_id,
        canonical_plan=plan,
        options=options,
        limits=limits,
    )


def carrier(archive=None):
    archive = archive or aggregate()
    adapted = adapt_rounds(archive)
    return evaluate_rounds(archive, judge=JudgeAgent(FixtureJudgeProvider(fixture_judge_output(adapted))))


def test_store_retains_old_evidence_and_one_pass_ids():
    plan, options, rounds = fixture_rounds()
    before = deepcopy(rounds)
    first = aggregate(rounds[:1])
    combined = append_round(first, rounds[1])
    single = adapt_search(
        rounds[0].native_state,
        request_id=REQUEST_ID,
        options=options,
        search_rounds_completed=1,
        query_history=[],
        query_text_history=[],
    )
    assert set(single.evidence_map) == set(first.evidence_store)
    assert set(first.evidence_store) < set(combined.evidence_store)
    for eid, old in first.evidence_store.items():
        assert combined.evidence_store[eid].native == old.native
        assert len(combined.evidence_store[eid].occurrences) == 2
        assert [o.rank for o in combined.evidence_store[eid].occurrences] == [1, 2]
    assert rounds == before
    assert combined == aggregate(rounds)
    assert validate_aggregate(json.loads(combined.model_dump_json())) == combined
    assert combined.canonical_plan.original == plan["original"]


def test_reordering_evidence_only_changes_occurrences_not_ids():
    plan, options, rounds = fixture_rounds()
    state = rounds[1].native_state
    response = state["responses"][0]
    from src.applications.tillegal.retrieval.contracts import UnifiedEvidence

    items = [
        UnifiedEvidence.model_validate(e).model_copy(update={"rank": i + 1})
        for i, e in enumerate(reversed(response["evidence"]))
    ]
    second = make_search_round(
        native_state(state["plan"], options, items, response_number=10),
        round_id="round-2",
        round_index=1,
        request_id=REQUEST_ID,
        options=options,
    )
    changed = aggregate([rounds[0], second])
    assert set(changed.evidence_store) == set(aggregate().evidence_store)
    assert not changed.diagnostics


@pytest.mark.parametrize(
    "field,value",
    [
        ("content", "Nội dung khác"),
        ("source_snapshot_id", "another-snapshot"),
        ("source_metadata", {"source": "changed"}),
        ("effective_from", "2025-01-01"),
    ],
)
def test_same_chunk_different_payload_stays_distinct(field, value):
    _, options, rounds = fixture_rounds()
    state = deepcopy(rounds[1].native_state)
    state["responses"][0]["evidence"][1][field] = value
    from src.applications.tillegal.retrieval.contracts import UnifiedEvidence

    items = [UnifiedEvidence.model_validate(e) for e in state["responses"][0]["evidence"]]
    modified = make_search_round(
        native_state(state["plan"], options, items, response_number=10),
        round_id="round-2",
        round_index=1,
        request_id=REQUEST_ID,
        options=options,
    )
    store = aggregate([rounds[0], modified])
    assert len(store.evidence_store) == 3
    assert len(store.diagnostics) == 1 and len(store.diagnostics[0].evidence_ids) == 2
    assert "EVIDENCE_IDENTITY_CONFLICT" in adapt_rounds(store).judge_input["context"]["native_search"]["warnings"]


def test_provenance_round_associations_and_unknown_metadata():
    archive = aggregate()
    a = next(e for e in archive.evidence_store.values() if len(e.occurrences) == 2)
    assert a.native["source_snapshot_id"] is None
    assert a.native["effective_from"] is None
    assert [o.round_id for o in a.occurrences] == ["round-1", "round-2"]
    assert [o.round_index for o in a.occurrences] == [0, 1]
    assert [o.request_id for o in a.occurrences][0] != [o.request_id for o in a.occurrences][1]
    assert all(o.issue_indices == (0, 1) and tuple(archive.issue_map) == o.issue_ids for o in a.occurrences)
    assert all(o.subquery_index == o.response_index == 0 for o in a.occurrences)
    assert all(o.retrieval_method == "bm25" for o in a.occurrences)
    assert len(a.payload_content_sha256) == 64


@pytest.mark.parametrize("mode", ["duplicate_id", "duplicate_index", "reversed", "gap"])
def test_duplicate_and_round_order_policy(mode):
    _, _, rounds = fixture_rounds()
    if mode == "duplicate_id":
        rounds[1] = rounds[1].model_copy(update={"round_id": "round-1"})
    elif mode == "duplicate_index":
        rounds[1] = rounds[1].model_copy(update={"round_index": 0})
    elif mode == "reversed":
        rounds.reverse()
    else:
        rounds[1] = rounds[1].model_copy(update={"round_index": 2})
    with pytest.raises(AccumulationError):
        aggregate(rounds)


@pytest.mark.parametrize("change", ["request", "question", "issues", "date", "top_k", "mode", "policies"])
def test_cross_context_is_rejected(change):
    _, _, rounds = fixture_rounds()
    second = rounds[1].model_dump(mode="json")
    if change == "request":
        second["request_id"] = "another-request"
    elif change in {"question", "issues"}:
        second["native_state"]["plan"]["original" if change == "question" else "issues"] = (
            "Câu hỏi khác" if change == "question" else ["Issue khác"]
        )
    else:
        key = {"date": "as_of_date", "policies": "allowed_usage_policies"}.get(change, change)
        second["options"][key] = {"date": "2026-11-28", "top_k": 2, "mode": "dense", "policies": ["OTHER"]}[change]
    with pytest.raises(AccumulationError):
        aggregate([rounds[0], second])


@pytest.mark.parametrize("partial", [False, True])
def test_incomplete_rounds_archived_but_never_sent_to_judge(partial):
    from src.applications.tillegal.retrieval.errors import RetrievalErrorDetail
    from tests.unit.applications.tillegal.test_judge_native import args, state

    native = state()
    count = 2 if partial else 1
    responses = list(native["responses"][:count])
    responses[-1] = responses[-1].model_copy(
        update={
            "status": "FAILED",
            "evidence": (),
            "error": RetrievalErrorDetail(
                code="FIXTURE_FAILED", category="DATABASE_FAILURE", stage="read", message="fixture"
            ),
        }
    )
    failed = _finish(
        native["plan"], native["requests"][:count], responses, total=len(native["plan"]["subqueries"]), calls=count
    )
    options = args()["options"]
    round_ = make_search_round(
        failed, round_id="incomplete", round_index=0, request_id="failed-request", options=options
    )
    archive = accumulate_rounds([round_], request_id="failed-request", canonical_plan=native["plan"], options=options)
    assert archive.search_rounds[0].native_state["completeness"] == ("PARTIAL" if partial else "FAILED")
    assert archive.search_rounds[0].native_state["errors"]
    provider = Mock()
    with pytest.raises(AccumulationError, match="MULTI_ROUND_INCOMPLETE"):
        evaluate_rounds(archive, judge=JudgeAgent(provider))
    provider.generate.assert_not_called()


def test_judge_receives_full_store_and_executed_history():
    a = aggregate()
    adapted = adapt_rounds(a)
    provider = Mock(structured_output=False)
    provider.generate.return_value = json.dumps(fixture_judge_output(adapted))
    result = evaluate_rounds(a, judge=JudgeAgent(provider))
    assert result.judge_result["status"] == "SUFFICIENT"
    payload = json.loads(provider.generate.call_args.args[0][1]["content"])
    assert {e["evidence_id"] for e in payload["evidence"]} == set(a.evidence_store)
    assert payload["search_rounds_completed"] == 2
    assert payload["query_text_history"] == [r.native_state["requests"][0]["query"] for r in a.search_rounds]
    assert payload["query_history"] == [r.native_state["responses"][0]["request_id"] for r in a.search_rounds]


def test_summary_resolves_sources_from_both_rounds_and_envelope_serializes():
    from src.applications.tillegal.graphs.single_pass import SinglePassOutput

    c = carrier()
    value = adapt_judge(c)
    before = deepcopy(value)
    result = SummaryAgent(FixtureSummaryProvider(fixture_summary_output(c.adapted))).summarize(value)
    assert result["status"] == "DRAFT_UNVERIFIED" and result["draft_version"] == 1
    assert {e["evidence_id"] for e in result["citations"]} == set(c.adapted.evidence_map)
    for citation in result["citations"]:
        native = c.adapted.evidence_map[citation["evidence_id"]]["native"]
        assert citation["content"] == native["content"] and citation["source_url"] == native["source_url"]
        assert citation["document_version_id"] is None and citation["temporal_status"] == "UNKNOWN"
    assert value == before
    public = SinglePassOutput(
        request_id=REQUEST_ID,
        run_id="fixture",
        workflow_status="COMPLETED",
        judge_status="SUFFICIENT",
        summary_output=result,
        draft_version=1,
        limitations=result["limitations"],
        as_of_date=value["as_of_date"],
        stop_reason="fixture",
        errors=[],
        judge_carrier=asdict(c),
        summary_telemetry={},
        trace=[],
    )
    assert SinglePassOutput.model_validate_json(public.model_dump_json()) == public


@pytest.mark.parametrize("change", ["store", "issue_map", "occurrence", "projected_map", "foreign_id", "version"])
def test_tampered_carriers_rejected_without_model_call(change):
    value = adapt_judge(carrier())
    adapted = value["carrier"]["adapted"]
    eid = next(iter(adapted["evidence_map"]))
    archive = adapted["native_context"]["aggregate"]
    if change == "store":
        archive["evidence_store"][eid]["native"]["title"] = "tampered"
    elif change == "issue_map":
        archive["issue_map"][next(iter(archive["issue_map"]))]["issue_index"] = 3
    elif change == "occurrence":
        archive["evidence_store"][eid]["occurrences"][0]["round_id"] = "foreign"
    elif change == "projected_map":
        adapted["evidence_map"][eid]["native"]["title"] = "tampered"
    elif change == "foreign_id":
        value["judge_result"]["usable_evidence_ids"] = ["foreign"]
        value["carrier"]["judge_result"] = deepcopy(value["judge_result"])
    else:
        adapted["native_context"]["schema_version"] = "unsupported"
    provider = Mock()
    result = SummaryAgent(provider).summarize(value)
    assert result["error"]["code"] == "SUMMARY_INVALID_NATIVE_CARRIER"
    provider.generate.assert_not_called()


def test_refine_can_consume_validated_multiround_carrier():
    a = aggregate()
    adapted = adapt_rounds(a)
    output = fixture_judge_output(adapted)
    output.update(status="INSUFFICIENT", missing_items=["Thiếu ngoại lệ"])
    for check in output["issue_checks"]:
        check["coverage"] = "partial"
    c = NativeJudgeResult(adapted, output, {})
    iid = next(iter(adapted.issue_map))
    provider = AsyncMock(
        return_value=json.dumps(
            {
                "reason_code": "GAP_SEARCH",
                "candidates": [{"text": "tìm phạm vi ngoại lệ mới", "purpose": "question_part", "issue_ids": [iid]}],
            }
        )
    )
    result = asyncio.run(
        QueryRefiner(provider, "fixture").refine(
            a.canonical_plan.original,
            a.search_rounds[-1].native_state["plan"],
            c,
            a.options.as_of_date,
            adapted.judge_input["query_text_history"],
        )
    )
    assert result.status == "READY" and result.plan.issues == a.canonical_plan.issues


@pytest.mark.parametrize(
    "limits",
    [
        AccumulationLimits(max_archive_bytes=1024),
        AccumulationLimits(max_rounds=1),
        AccumulationLimits(max_evidence=1),
        AccumulationLimits(max_occurrences=1),
    ],
)
def test_archive_limits(limits):
    with pytest.raises(AccumulationError):
        aggregate(limits=limits)


def test_projection_limit_before_judge_and_empty_fast_path():
    with pytest.raises(AccumulationError, match="MULTI_ROUND_JUDGE_INPUT_LIMIT"):
        adapt_rounds(aggregate(), limits=AccumulationLimits(max_judge_input_bytes=1024))
    plan, options, rounds = fixture_rounds(empty=True)
    archive = accumulate_rounds(rounds, request_id=REQUEST_ID, canonical_plan=plan, options=options)
    provider = Mock(spec=["generate"])
    c = evaluate_rounds(archive, judge=JudgeAgent(provider))
    assert c.judge_result["status"] == "INSUFFICIENT"
    provider.generate.assert_not_called()
    summary_provider = Mock(spec=["generate"])
    result = SummaryAgent(summary_provider).summarize(adapt_judge(c))
    assert result["status"] == "ABSTAINED_UNVERIFIED"
    summary_provider.generate.assert_not_called()


def test_two_requests_no_shared_store_and_round_duplicate_ingestion():
    first = aggregate()
    second = aggregate(request_id="another-request")
    assert not set(first.evidence_store).intersection(second.evidence_store)
    first.evidence_store.clear()  # Mutating this returned snapshot cannot touch another request.
    assert len(second.evidence_store) == 2
    _, _, rounds = fixture_rounds()
    with pytest.raises(AccumulationError):
        append_round(aggregate(rounds[:1]), rounds[0])


def test_native_hybrid_reranking_extensions_survive_json_archive():
    from src.applications.tillegal.agents.query.agent import understand
    from src.applications.tillegal.agents.search.agent import search
    from tests.unit.applications.tillegal.retrieval.test_reranking import configured
    from tests.unit.applications.tillegal.test_query_search_multimode import options

    svc, *_ = configured()
    plan = understand("Tôi muốn nghỉ việc theo hợp đồng lao động 2 năm")
    opts = options("rerank")
    state = asyncio.run(search(plan, svc, opts))
    round_ = make_search_round(state, round_id="hybrid", round_index=0, request_id="hybrid-request", options=opts)
    archive = accumulate_rounds([round_], request_id="hybrid-request", canonical_plan=plan, options=opts)
    restored = validate_aggregate(json.loads(archive.model_dump_json()))
    response = restored.search_rounds[0].native_state["responses"][0]
    assert "fusion" in response and "reranking" in response
    assert restore_judge_carrier(asdict(carrier(restored))).adapted.native_context["aggregate"] == restored.model_dump(
        mode="json"
    )


def test_repeated_query_occurrences_in_distinct_rounds_are_not_discarded():
    _, _, rounds = fixture_rounds()
    second = rounds[0].model_copy(update={"round_id": "round-2", "round_index": 1})
    archive = aggregate([rounds[0], second])
    assert len(archive.evidence_store) == 1
    item = next(iter(archive.evidence_store.values()))
    assert len(item.occurrences) == 2
    assert item.occurrences[0].query == item.occurrences[1].query
    assert item.occurrences[0].round_id != item.occurrences[1].round_id
    assert adapt_rounds(archive).judge_input["search_rounds_completed"] == 2


@pytest.mark.parametrize("change", ["counter", "native_group", "native_query", "native_options"])
def test_forged_native_execution_is_rejected(change):
    _, _, rounds = fixture_rounds()
    second = rounds[1].model_dump(mode="json")
    state = second["native_state"]
    if change == "counter":
        state["executed_searches"] = 99
    elif change == "native_group":
        state["evidence"][0]["occurrences"][0]["issue_indices"] = [3]
    elif change == "native_query":
        state["responses"][0]["query"] = "wrong query"
    else:
        state["requests"][0]["top_k"] = 2
    with pytest.raises(AccumulationError):
        aggregate([rounds[0], second])


def test_documented_archive_json_uses_real_boundary():
    from pathlib import Path

    path = Path(__file__).resolve().parents[4] / "examples" / "evidence_multiround.json"
    validated = validate_aggregate(json.loads(path.read_text(encoding="utf-8")))
    assert validated == aggregate()
