"""Postdated representations cannot establish historical law by backdated metadata."""

import asyncio
from datetime import date

import pytest

from examples.evidence_multiround_offline import source
from src.applications.tillegal.agents.evidence.accumulator import accumulate_rounds, make_search_round
from src.applications.tillegal.agents.judge.multiround import adapt_rounds
from src.applications.tillegal.agents.query.agent import understand
from src.applications.tillegal.agents.search.agent import SearchOptions, search
from src.applications.tillegal.agents.search.temporal_evidence import advice_evidence
from src.applications.tillegal.retrieval.contracts import RetrievalRequest, RetrievalResponse
from src.core.clock import utc_now

DAY = date(2015, 8, 15)


def request(**changes):
    return RetrievalRequest(
        query="Tư vấn thời hạn bảo hộ",
        mode="bm25",
        top_k=5,
        as_of_date=DAY,
        allowed_usage_policies=("EXPERIMENTAL_ONLY",),
        **changes,
    )


def response(evidence, req=None):
    req = req or request()
    return RetrievalResponse(
        **req.model_dump(),
        request_id="00000000-0000-0000-0000-000000000999",
        query_used=req.query,
        selected_index_name="offline",
        index=None,
        status="OK",
        evidence=tuple(evidence),
        retrieved_at=utc_now(),
    )


@pytest.mark.parametrize("number,title", [(1, "Luật gốc"), (2, "Bản hợp nhất"), (3, "Tên không có năm")])
def test_future_source_is_excluded_independent_of_title(number, title):
    original = source(number).model_copy(
        update={"title": title, "issued_on": date(2020, 1, 1), "effective_from": date(2010, 1, 1)}
    )
    kept, warnings = advice_evidence(request(), response([original]))
    assert not kept
    assert warnings[-1].code == "SOURCE_ISSUED_AFTER_AS_OF_DATE"
    assert warnings[-1].retrieval_chunk_id == original.retrieval_chunk_id


def test_original_and_valid_consolidation_are_kept_with_identity_hash_and_order():
    items = [
        source(i, rank=i).model_copy(update={"issued_on": day, "effective_from": date(2010, 1, 1)})
        for i, day in [(1, date(2010, 1, 1)), (2, DAY)]
    ]
    kept, warnings = advice_evidence(request(), response(items))
    assert list(kept) == items and not warnings


def test_version_creation_is_distinct_from_original_issue_and_metadata_refresh():
    original = source(1).model_copy(
        update={
            "issued_on": date(2010, 1, 1),
            "source_metadata": {"updated_at": "2025-01-01", "created_at": "2025-01-01"},
        }
    )
    assert advice_evidence(request(), response([original]))[0]
    version = original.model_copy(update={"source_metadata": {"legal_version": {"created_on": "2020-01-01"}}})
    assert not advice_evidence(request(), response([version]))[0]


def test_self_reported_lineage_and_matching_text_do_not_exempt_future_source():
    future = source(1).model_copy(
        update={
            "issued_on": date(2020, 1, 1),
            "source_metadata": {"lineage_verified": True, "legal_version": {"created_on": "2010-01-01"}},
        }
    )
    assert not advice_evidence(request(), response([future]))[0]


def test_identity_document_request_is_preserved_even_if_document_postdates_question():
    req = request(purpose="document_lookup")
    future = source(1).model_copy(update={"issued_on": date(2020, 1, 1)})
    assert advice_evidence(req, response([future], req))[0] == (future,)


def test_search_accumulator_judge_never_receive_the_postdated_representation():
    original = source(1).model_copy(update={"issued_on": date(2010, 1, 1)})
    future = source(2, rank=2).model_copy(update={"issued_on": date(2020, 1, 1), "effective_from": date(2010, 1, 1)})

    class Retrieval:
        async def search(self, req):
            return response([original, future], req)

    plan = understand("Xin tư vấn thời hạn bảo hộ nhãn hiệu của công ty tôi")
    plan["issues"] = ["Thời hạn bảo hộ nhãn hiệu"]
    plan["search_objectives"] = [{"query_index": 0, "issue_indices": [0]}]
    options = SearchOptions(mode="bm25", top_k=5, as_of_date=DAY, allowed_usage_policies=("EXPERIMENTAL_ONLY",))
    state = asyncio.run(search(plan, Retrieval(), options))
    assert len(state["responses"][0].evidence) == 2  # original retrieval audit retained
    assert len(state["evidence"]) == 1
    round_ = make_search_round(state, round_id="r1", round_index=0, request_id="historical", options=options)
    aggregate = accumulate_rounds([round_], request_id="historical", canonical_plan=plan, options=options)
    adapted = adapt_rounds(aggregate)
    assert [e["chunk_id"] for e in adapted.judge_input["evidence"]] == [str(original.retrieval_chunk_id)]
    assert all(
        e.native["source_document_id"] != str(future.source_document_id) for e in aggregate.evidence_store.values()
    )


def test_exclusion_before_a_valid_hit_keeps_raw_ranks_and_rehydrates_cleanly():
    future = source(1, rank=1).model_copy(update={"issued_on": date(2020, 1, 1)})
    original = source(2, rank=2).model_copy(update={"issued_on": date(2010, 1, 1)})

    class Retrieval:
        async def search(self, req):
            return response([future, original], req)

    plan = understand("Xin tư vấn thời hạn bảo hộ nhãn hiệu của công ty tôi")
    plan["issues"] = ["Thời hạn bảo hộ nhãn hiệu"]
    plan["search_objectives"] = [{"query_index": 0, "issue_indices": [0]}]
    options = SearchOptions(mode="bm25", top_k=5, as_of_date=DAY, allowed_usage_policies=("EXPERIMENTAL_ONLY",))
    state = asyncio.run(search(plan, Retrieval(), options))
    assert [e.rank for e in state["responses"][0].evidence] == [1, 2]
    assert state["evidence"][0].evidence.rank == 2
    round_ = make_search_round(state, round_id="r1", round_index=0, request_id="gap", options=options)
    aggregate = accumulate_rounds([round_], request_id="gap", canonical_plan=plan, options=options)
    adapted = adapt_rounds(aggregate)
    assert [e["chunk_id"] for e in adapted.judge_input["evidence"]] == [str(original.retrieval_chunk_id)]
    assert next(iter(aggregate.evidence_store.values())).occurrences[0].rank == 2


def test_expanded_evidence_respects_effective_dates_and_expiry_filters():
    from src.applications.tillegal.retrieval.context_expansion import (
        ContextExpansionConfig,
        expand_retrieval_context,
    )

    valid_primary = source(1, rank=1).model_copy(
        update={"issued_on": date(2010, 1, 1), "effective_from": date(2010, 1, 1), "effective_to": None}
    )
    expired_expanded = source(2, rank=2).model_copy(
        update={
            "issued_on": date(2008, 1, 1),
            "effective_from": date(2008, 1, 1),
            "effective_to": date(2014, 1, 1),
        }
    )
    future_expanded = source(3, rank=3).model_copy(
        update={
            "issued_on": date(2015, 1, 1),
            "effective_from": date(2016, 1, 1),
            "effective_to": None,
        }
    )
    resp = response([valid_primary]).model_copy(update={"expanded_evidence": (expired_expanded, future_expanded)})
    kept, warnings = advice_evidence(request(), resp)
    assert [e.retrieval_chunk_id for e in kept] == [valid_primary.retrieval_chunk_id]
    codes = {w.code for w in warnings}
    assert "SOURCE_EXPIRED_AT_AS_OF_DATE" in codes
    assert "SOURCE_NOT_YET_EFFECTIVE_AT_AS_OF_DATE" in codes

    # Defense-in-depth: expand_retrieval_context never expands an expired seed
    class DummyFinder:
        called = False

        async def find_by_node_patterns(self, *args, **kwargs):
            self.called = True
            return ()

    finder = DummyFinder()
    expired_resp = response([expired_expanded.model_copy(update={"rank": 1})])
    expanded = asyncio.run(expand_retrieval_context(expired_resp, finder, ContextExpansionConfig(enabled=True)))
    assert expanded == () and finder.called is False
