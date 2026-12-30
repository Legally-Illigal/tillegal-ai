"""503 is an execution failure, not evidence insufficiency; no live I/O."""

import json
from copy import deepcopy

import pytest

from examples.orchestrator_multiround_offline import FixtureJudge, FixtureSummary
from examples.orchestrator_recovery_offline import fixture_recovery_workflow
from examples.orchestrator_verify_offline import FixtureVerifier
from src.applications.tillegal.agents.verify.agent import VerifyAgent
from src.applications.tillegal.agents.verify.contracts import VerifyError, VerifyLimits
from src.applications.tillegal.agents.verify.integration import check_report, display_report
from src.applications.tillegal.agents.verify.recovery_policy import propose_recovery
from src.applications.tillegal.graphs.display import verification_summary
from tests.graph.test_multi_round_workflow import run


class FailingVerifier(FixtureVerifier):
    def __init__(self, *, code="GEMINI_HTTP_503", recover=True, initial_success=False):
        self.calls = []
        self.code, self.recover, self.initial_success = code, recover, initial_success

    def assess(self, claim, *args):
        self.calls.append(claim["claim_id"])
        count = len(self.calls)
        first = 2 if self.initial_success else 1
        if (first <= count < first + 2) or (not self.recover and count >= first):
            raise VerifyError(self.code)
        return super().assess(claim, *args)


def setup(verifier, *, agent_type=VerifyAgent, limits=None, recovery=None):
    class FourClaims(FixtureSummary):
        def generate(self, messages):
            result = json.loads(super().generate(messages))
            unit = result["units"][0]
            result["units"] = [{**deepcopy(unit), "text": f"Ý fixture thứ {i}."} for i in range(1, 5)]
            return json.dumps(result)

    return fixture_recovery_workflow(
        judge=FixtureJudge(1),
        summary_provider=FourClaims(),
        verify_agent=agent_type(verifier, mode="fixture", limits=limits),
        recovery_config=recovery,
    )


@pytest.mark.parametrize("wrapped", [False, True])
def test_two_503_then_skipped_claims_retry_same_snapshot(wrapped):
    from src.applications.tillegal.agents.verify.temporal_report import TemporalAccumulatedVerifyAgent

    verifier = FailingVerifier()
    output = run(setup(verifier, agent_type=TemporalAccumulatedVerifyAgent if wrapped else VerifyAgent))
    info = output.recovery_info
    assert output.workflow_status == "COMPLETED"
    assert info["counters"]["verify_retries"] == 1
    assert output.counters.search_rounds_completed == output.counters.judge_attempts == 1
    assert len(verifier.calls) == 6
    first, last = info["history"]
    assert first["summary"] == last["summary"] and first["carrier"] == last["carrier"]
    assert output.summary_output == first["summary"]
    errors = [c["errors"][0]["code"] for c in first["report"]["claim_reports"]]
    assert errors == ["GEMINI_HTTP_503"] * 2 + ["VERIFY_SKIPPED_AFTER_CONSECUTIVE_ERRORS"] * 2
    assert [c["execution"]["execution_state"] for c in first["report"]["claim_reports"]] == [
        "ERROR",
        "ERROR",
        "SKIPPED",
        "SKIPPED",
    ]
    assert all(c["content_supported"] is None for c in first["report"]["claim_reports"])
    assert all(c["content_supported"] is True for c in last["report"]["claim_reports"])
    for snapshot in info["history"]:
        check_report(snapshot["summary"], snapshot["carrier"], snapshot["report"])
    readable = verification_summary(first["report"])
    assert "dịch vụ kiểm chứng tạm lỗi" in readable
    assert "chưa được kiểm tra vì lượt Verify dừng" in readable
    assert "chưa đủ dữ liệu để xác nhận mức hỗ trợ" not in readable
    assert "dịch vụ kiểm chứng tạm lỗi" in display_report(first["report"])


def test_repeated_503_exhausts_retry_without_search_or_fake_success():
    verifier = FailingVerifier(recover=False)
    output = run(setup(verifier))
    assert output.workflow_status == "ERROR"
    assert output.verification_status == "PARTIAL"
    assert output.recovery_info["stop_reason"] == "VERIFY_RETRY_BUDGET"
    assert output.recovery_info["counters"]["verify_retries"] == 1
    assert len(verifier.calls) == 4
    assert output.counters.search_rounds_completed == 1


@pytest.mark.parametrize("code", ["GEMINI_AUTHENTICATION_FAILED", "GEMINI_TIMEOUT", "VERIFY_INTERNAL_ERROR"])
def test_nontransient_root_with_skipped_claims_does_not_retry(code):
    verifier = FailingVerifier(code=code, recover=False)
    output = run(setup(verifier))
    assert len(verifier.calls) == 2
    assert output.recovery_info["counters"]["verify_retries"] == 0
    assert output.recovery_info["stop_reason"] == "NON_RETRYABLE_VERIFY_ERROR"


def test_claim_scoped_internal_error_completes_instead_of_error():
    """A claim-scoped transient internal failure (agent.py boundary) degrades that
    claim to UNVERIFIED with the execution gate disclosed; the completed draft must
    not be voided as QA_INTERNAL_ERROR (run 2026-12-30: 1/11 claims hiccuped and the
    whole answer was lost)."""
    import json

    class OneClaimFails(FixtureVerifier):
        def __init__(self):
            self.calls = 0

        def assess(self, claim, *args):
            self.calls += 1
            if self.calls == 2:
                raise RuntimeError("transient provider hiccup")
            return super().assess(claim, *args)

    output = run(setup(OneClaimFails()))
    report = output.verification_report
    assert output.workflow_status == "COMPLETED"
    assert report["run_status"] == "PARTIAL"
    assert output.verification_status == "PARTIAL"
    assert any(e["code"] == "VERIFY_INTERNAL_ERROR" for e in report["errors"])
    # Envelope không được chèn lỗi kỹ thuật VERIFY_PARTIAL vào workflow errors
    assert "VERIFY_PARTIAL" not in (getattr(output, "errors", None) or [])
    # Claim lỗi được công bố: report errors mang claim_id, không biến mất
    internal = [e for e in report["errors"] if e["code"] == "VERIFY_INTERNAL_ERROR"]
    assert internal and internal[0].get("claim_id")


def test_real_call_budget_not_treated_as_transient_skip():
    verifier = FailingVerifier()
    output = run(setup(verifier, limits=VerifyLimits(max_calls=2)))
    assert output.recovery_info["counters"]["verify_retries"] == 0
    assert "VERIFY_BUDGET_EXHAUSTED" in {e["code"] for e in output.verification_report["errors"]}
    assert "hết ngân sách" in verification_summary(output.verification_report)


def test_first_success_is_retained_in_history_after_later_failures():
    output = run(setup(FailingVerifier(initial_success=True)))
    first, last = output.recovery_info["history"]
    assert first["report"]["claim_reports"][0]["content_supported"] is True
    assert first["summary"] == last["summary"]
    assert output.workflow_status == "COMPLETED"


@pytest.mark.parametrize(
    "codes",
    [
        ["VERIFY_SKIPPED_AFTER_CONSECUTIVE_ERRORS"],
        ["GEMINI_HTTP_503", "VERIFY_BUDGET_EXHAUSTED"],
        ["GEMINI_HTTP_503", "VERIFY_MODEL_TIMEOUT", "VERIFY_SKIPPED_AFTER_CONSECUTIVE_ERRORS"],
    ],
)
def test_skip_marker_never_hides_nontransient_root(codes):
    report = {"errors": [{"code": c} for c in codes], "claim_reports": []}
    before = deepcopy(report)
    assert propose_recovery(report).action == "STOP"
    assert report == before
