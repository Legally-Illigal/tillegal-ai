"""Regression tests for the IP benchmark scoring contract (no live credentials)."""
import asyncio
from unittest.mock import AsyncMock

import pytest

from tests.evaluation import benchmark_retrieval as retrieval
from tests.evaluation import run_benchmark as qa


@pytest.mark.parametrize(("title", "ref", "expected"), [
    ("Luật Sở hữu trí tuệ", "Điều 27; Khoản 2; Điểm a", 1),
    ("Luật Sở hữu trí tuệ", "điểm a khoản 2 Điều 27", 1),
    ("Luật Sở hữu trí tuệ", "Điều 270; Khoản 2", 0),
    ("Luật Sở hữu trí tuệ", "Điều 27a; Khoản 2", 0),
    ("Luật Lao động", "Điều 27; Khoản 2", 0),
])
def test_structured_citation(title, ref, expected):
    scores = qa.score_articles("Khoản 2 Điều 27", [{"documentTitle": title, "articleReference": ref}],
                               ["Điều 27"], ["Khoản 2 Điều 27"], ["Luật Sở hữu trí tuệ"])
    assert scores["citation_precision"] == scores["clause_score"] == expected


def test_wrong_duration():
    claim = "Thời hạn bảo hộ là 75 năm kể từ khi công bố"
    assert qa.score_factual_claims(claim.replace("75", "50"), [claim])["score"] == 0
    assert qa.score_factual_claims(claim.replace("75", "bảy mươi lăm"), [claim])["score"] == 1


def test_month_duration_and_limits_are_not_evidence():
    claim = "Thời hạn phản đối là 2 tháng kể từ ngày công bố đơn"
    assert qa.score_factual_claims(claim.replace("2 tháng", "03 tháng"), [claim])["score"] == 0
    assert qa.score_factual_claims(claim.replace("2 tháng", "02 tháng"), [claim])["score"] == 1
    assert qa.score_factual_claims("Chưa đủ căn cứ.\n\nGiới hạn\n" + claim, [claim])["score"] == 0


@pytest.mark.parametrize(("behavior", "workflow", "success", "expected"), [
    ("answer", "COMPLETED", True, "PASS"),
    ("answer", "CLARIFICATION_REQUIRED", True, "FAIL"),
    ("clarify", "CLARIFICATION_REQUIRED", True, "PASS"),
    ("clarify", "CLARIFICATION_REQUIRED", False, "API_ERROR"),
])
def test_behavior_is_not_category(monkeypatch, behavior, workflow, success, expected):
    response = {"success": success, "workflow_status": workflow, "content": "Phần mềm vẫn được bảo hộ", "citations": []}
    monkeypatch.setattr(qa, "call_consultation_api", AsyncMock(return_value=response))
    result = asyncio.run(qa.evaluate_single_turn(object(), "", "", "?", [], [], ["Phần mềm vẫn được bảo hộ"],
                         "negative_test", "2026-11-30", False, expected_behavior=behavior))
    assert result["status"] == expected


def test_failed_retrieval_is_unscored(monkeypatch):
    monkeypatch.setattr(retrieval, "create_retrieval_service", lambda *args, **kwargs: object())
    failure = dict(status="FAILED", error_code="INDEX_NOT_READY", first_hit_rank=None,
                   reciprocal_rank=0, hits_at={5: False}, latency_ms=0)
    monkeypatch.setattr(retrieval, "evaluate_single_retrieval", AsyncMock(return_value=failure))
    result = asyncio.run(retrieval.run_retrieval_benchmark(retrieval.DEFAULT_DATASET, "direct_lookup", 10,
                         retrieval.RetrievalMode.DENSE, 2))
    assert result["summary"]["scored_cases"] == 0
    assert result["summary"]["failed_cases"] == 10
    assert result["summary"]["mean_reciprocal_rank"] is None
