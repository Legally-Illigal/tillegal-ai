import asyncio
import json
from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from examples.query_refine_offline import QUESTION, fixture_context
from src.applications.tillegal.agents.query.agent import QueryPlan
from src.applications.tillegal.agents.query.refine import QueryRefiner, observed_locations


def test_refine_keeps_valid_judge_hint_when_model_prematurely_says_no_gap():
    plan, carrier, day, history = fixture_context()
    result = deepcopy(carrier.judge_result)
    issue = next(iter(carrier.adapted.issue_map))
    hint = "tìm quy định ngoại lệ còn thiếu trong luật lao động"
    result["next_queries"] = [{"text": hint, "target_issue_id": issue}]
    carrier = replace(carrier, judge_result=result)
    provider = AsyncMock(return_value=json.dumps({"candidates": [], "reason_code": "NO_SEARCHABLE_GAP"}))
    refined = asyncio.run(QueryRefiner(provider, "fixture").refine(QUESTION, plan, carrier, day, history))
    assert refined.status == "READY"
    assert refined.planning_source == "judge_hint_fallback"
    assert refined.plan.subqueries[0].text == hint
    provider.assert_awaited_once()  # no extra provider retry


@pytest.mark.parametrize("article,clause", [("58", "1"), ("125", "3")])
def test_parent_locator_uses_observed_source_not_hardcoded_law(article, clause):
    breadcrumb = f"Luật 99/2025/QH15 > Điều {article}: Tiêu đề > Khoản {clause} > Điểm c"
    native = {
        "title": "Luật 99/2025/QH15",
        "source_document_id": "doc-1",
        "chunk_metadata": {"breadcrumb": breadcrumb},
        "content": "Do not expose raw source text",
    }
    rebuilt = SimpleNamespace(
        judge_input={"evidence": [{"evidence_id": "E:1"}]}, evidence_map={"E:1": {"native": native}}
    )
    rows = observed_locations(rebuilt, {"issue_checks": [{"issue_id": "I:1", "evidence_ids": ["E:1"]}]}, {"I:1"})
    assert rows[0]["parent_lookup_query"] == f"Toàn bộ khoản {clause} Điều {article} Luật 99/2025/QH15"
    assert "Điểm c" not in rows[0]["parent_location"]
    assert "Do not expose" not in json.dumps(rows)
    rebuilt.judge_input["evidence"] = []
    assert observed_locations(rebuilt, {"issue_checks": [{"issue_id": "I:1", "evidence_ids": ["E:1"]}]}, {"I:1"}) == []


def test_source_locator_fallback_precedes_broad_hint(monkeypatch):
    plan, carrier, day, history = fixture_context()
    issue = next(iter(carrier.adapted.issue_map))
    user = {
        "next_queries": [{"text": "broad query", "target_issue_id": issue}],
        "observed_source_locations": [
            {"issue_ids": [issue], "parent_lookup_query": "Toàn bộ khoản 2 Điều 90 Luật 99/2025/QH15"}
        ],
    }
    monkeypatch.setattr(
        "src.applications.tillegal.agents.query.refine._context",
        lambda *args: (QueryPlan.model_validate(plan), carrier.adapted.issue_map, {issue}, set(), user),
    )
    provider = AsyncMock(return_value=json.dumps({"candidates": [], "reason_code": "NO_SEARCHABLE_GAP"}))
    refined = asyncio.run(QueryRefiner(provider, "fixture").refine(QUESTION, plan, carrier, day, history))
    assert refined.planning_source == "source_location_fallback"
    assert len(refined.plan.subqueries) == 1
    assert refined.plan.subqueries[0].text == user["observed_source_locations"][0]["parent_lookup_query"]


def test_parent_lookup_prioritizes_wording_of_requested_object_not_source_order():
    entries = {}
    for eid, clause, wording in [
        ("E:1", "2", "bằng độc quyền giải pháp hữu ích"),
        ("E:2", "1", "bằng độc quyền sáng chế"),
    ]:
        entries[eid] = {
            "native": {
                "title": "Luật 99/2025/QH15",
                "source_document_id": "doc-1",
                "content": "Điều kiện cấp " + wording,
                "chunk_metadata": {"breadcrumb": f"Luật 99/2025/QH15 > Điều 90 > Khoản {clause} > Điểm c"},
            }
        }
    rebuilt = SimpleNamespace(
        judge_input={
            "question": "Điều kiện cấp bằng độc quyền sáng chế?",
            "evidence": [{"evidence_id": eid} for eid in entries],
        },
        evidence_map=entries,
    )
    rows = observed_locations(rebuilt, {"issue_checks": [{"issue_id": "I:1", "evidence_ids": list(entries)}]}, {"I:1"})
    assert "khoản 1" in rows[0]["parent_lookup_query"]
