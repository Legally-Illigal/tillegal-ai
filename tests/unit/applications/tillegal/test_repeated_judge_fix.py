from copy import deepcopy

import pytest

from src.applications.tillegal.agents.judge.adapter import adapt_search
from src.applications.tillegal.agents.judge.agent import FixtureJudgeProvider, JudgeAgent
from src.applications.tillegal.agents.judge.schemas import JudgeError, accept_generated_output, validate_output
from tests.unit.applications.tillegal.test_judge_native import args, response, state


def test_filters_only_queries_preserving_verdict_and_strict_restore():
    a = adapt_search(state(), **args())
    v = response(a, "INSUFFICIENT")
    iid = next(iter(a.issue_map))
    v["next_queries"] = [
        {"text": " PREVIOUS   SEARCH ", "target_issue_id": iid},
        {"text": "new query", "target_issue_id": iid},
        {"text": "NEW QUERY", "target_issue_id": iid},
    ]
    before = deepcopy(v)
    info = {}
    result = JudgeAgent(FixtureJudgeProvider(v)).evaluate(a.judge_input, telemetry=info)
    assert result["status"] == "INSUFFICIENT" and result["next_queries"] == [v["next_queries"][1]]
    for key in v:
        if key != "next_queries":
            assert result[key] == v[key]
    assert v == before and info["query_proposal_policy"]["removed_indices"] == [0, 2]
    with pytest.raises(JudgeError, match="INVALID_OUTPUT_REPEATED_QUERY"):
        validate_output(v, a.judge_input)


def test_all_repeated_empty_and_invalid_reference_still_rejected():
    a = adapt_search(state(), **args())
    v = response(a, "INSUFFICIENT")
    iid = next(iter(a.issue_map))
    v["next_queries"] = [{"text": "previous search", "target_issue_id": iid}]
    result, policy = accept_generated_output(v, a.judge_input)
    assert result["next_queries"] == [] and result["status"] == "INSUFFICIENT"
    v["usable_evidence_ids"].append("foreign")
    with pytest.raises(JudgeError, match="INVALID_OUTPUT_REFERENCE"):
        accept_generated_output(v, a.judge_input)
