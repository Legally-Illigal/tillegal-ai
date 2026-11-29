"""Bound revision contract tests; explicit fixtures only."""

from copy import deepcopy

import pytest

from examples.orchestrator_verify_offline import fixture_verified_workflow
from src.applications.tillegal.agents.response.agent import FixtureSummaryProvider, SummaryAgent
from src.applications.tillegal.agents.response.revision import revise, units
from src.applications.tillegal.agents.verify.adapter import bind_native, restore_carrier
from src.applications.tillegal.agents.verify.agent import VerifyAgent
from src.applications.tillegal.agents.verify.integration import check_report
from src.applications.tillegal.agents.verify.semantic import FixtureSemanticVerifier
from tests.graph.test_multi_round_workflow import run
from tests.unit.applications.tillegal.test_verify_agent import replies


@pytest.fixture
def previous():
    result = run(fixture_verified_workflow())
    summary, carrier = result.summary_output, result.judge_carrier
    report = VerifyAgent(FixtureSemanticVerifier(replies(summary, "NOT_SUPPORTED")), mode="fixture").verify(
        summary, restore_carrier(carrier)
    )
    check_report(summary, carrier, report)
    return summary, carrier, report


def test_revision_version_ids_binding_and_immutable(previous):
    summary, carrier, report = previous
    before = deepcopy(previous)
    revised_units = units(summary)
    revised_units[0]["text"] = "Nội dung đã thu hẹp trong fixture."
    agent = SummaryAgent(FixtureSummaryProvider({"units": revised_units, "limitations": [], "abstain": False}))
    result = revise(agent, summary, carrier, report, [summary["claims"][0]["claim_id"]])
    assert result["status"] == "READY", result
    draft = result["draft"]
    assert draft["draft_version"] == 2 and draft["schema_version"] == "3"
    assert draft["claims"][0]["claim_id"].startswith("C2_")
    assert draft["claims"][1]["text"] == summary["claims"][1]["text"]
    bound = bind_native(draft, restore_carrier(carrier))
    assert bound.binding()["draft_version"] == 2
    with pytest.raises(ValueError):
        check_report(draft, carrier, report)
    assert previous == before


def test_revision_no_change_does_not_publish_new_version(previous):
    s, c, r = previous
    agent = SummaryAgent(FixtureSummaryProvider({"units": units(s), "limitations": [], "abstain": False}))
    result = revise(agent, s, c, r, [s["claims"][0]["claim_id"]])
    assert result["status"] == "NO_CHANGE" and result["draft"] is None


def test_revision_rejects_untargeted_change(previous):
    s, c, r = previous
    output = units(s)
    output[1]["text"] = "Changed untargeted claim"
    agent = SummaryAgent(FixtureSummaryProvider({"units": output, "limitations": [], "abstain": False}))
    result = revise(agent, s, c, r, [s["claims"][0]["claim_id"]])
    assert result["status"] == "ERROR" and result["reason_code"] == "REVISION_UNTARGETED_CHANGE"


def test_revision_rejects_stale_report_before_provider(previous):
    s, c, r = previous
    r = deepcopy(r)
    r["binding"]["draft_version"] = 99
    agent = SummaryAgent(FixtureSummaryProvider({}))
    result = revise(agent, s, c, r, [s["claims"][0]["claim_id"]])
    assert result["status"] == "ERROR" and result["telemetry"]["provider_calls"] == 0


def test_reordering_units_is_not_a_revision(previous):
    s, c, r = previous
    agent = SummaryAgent(
        FixtureSummaryProvider({"units": list(reversed(units(s))), "limitations": [], "abstain": False})
    )
    result = revise(agent, s, c, r, [claim["claim_id"] for claim in s["claims"]])
    assert result["status"] == "NO_CHANGE" and result["draft"] is None


def test_versioned_generation_requires_revision_entrypoint(previous):
    from src.applications.tillegal.agents.response.adapter import adapt_judge

    _, c, _ = previous
    value = adapt_judge(restore_carrier(c), draft_version=2)
    output = SummaryAgent(FixtureSummaryProvider({})).summarize(value)
    assert output["error"]["code"] == "SUMMARY_REVISION_ENTRYPOINT_REQUIRED"
