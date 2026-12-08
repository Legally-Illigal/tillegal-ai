"""Contract diagnostics and repair use offline fixtures only."""

import json
from copy import deepcopy

import pytest

from src.applications.tillegal.agents.response.agent import FixtureSummaryProvider, SummaryAgent
from src.applications.tillegal.agents.response.schemas import SummaryError, validate_llm_output
from tests.unit.applications.tillegal.test_summary_native import output, value


def test_all_units_diagnosed_without_accepting_invalid_ids():
    v = value()
    o = output(v)
    o["units"].append(deepcopy(o["units"][0]))
    o["units"][0]["issue_ids"] = ["foreign-issue"]
    o["units"][1]["evidence_ids"] = ["foreign-evidence"]
    original = deepcopy(o)
    with pytest.raises(SummaryError) as caught:
        validate_llm_output(o, v, v["judge_result"]["usable_evidence_ids"])
    failures = caught.value.diagnostic["violations"]
    assert {d["unit_index"] for d in failures} == {0, 1}
    assert {d["code"] for d in failures} >= {
        "SUMMARY_INVALID_OUTPUT_REFERENCE",
        "SUMMARY_ISSUE_EVIDENCE_MAPPING_MISMATCH",
    }
    assert o == original


def test_repair_prompt_preserves_sources_and_explicit_mapping():
    v = value()

    class Capture(FixtureSummaryProvider):
        def generate(self, messages):
            self.payload = json.loads(messages[1]["content"])
            return super().generate(messages)

    provider = Capture(output(v))
    agent = SummaryAgent(provider)
    before = deepcopy(v)
    feedback = {"error_code": "SUMMARY_CONTEXT_SCOPE_REQUIRED", "diagnostic": {"unit_index": 0}}
    result = agent.summarize(v, correction_feedback=feedback)
    assert result["status"] == "DRAFT_UNVERIFIED"
    assert provider.payload["correction_feedback"] == feedback
    selected = set(provider.payload["allowed_references"]["evidence_ids"])
    assert provider.payload["allowed_issue_evidence"] == {
        c["issue_id"]: [e for e in c["evidence_ids"] if e in selected] for c in v["judge_result"]["issue_checks"]
    }
    assert v == before
