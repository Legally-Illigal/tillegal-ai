"""Bounded correction of model contracts, never automatic verdict normalization."""

import json
from copy import deepcopy
from dataclasses import asdict

import pytest

from src.applications.tillegal.agents.judge.adapter import restore_judge_carrier
from src.applications.tillegal.agents.judge.context_pack import PackingError, digest
from src.applications.tillegal.agents.judge.related_batches import contract_feedback
from src.applications.tillegal.agents.judge.support import GenerationError
from tests.unit.applications.tillegal.test_related_judge_batches import Model, base_sources, run


class ContractModel(Model):
    def __init__(self, *, always_bad=False, mode="consistency"):
        super().__init__()
        self.always_bad, self.mode = always_bad, mode

    def generate_prepared(self, request):
        raw = super().generate_prepared(request)
        payload = json.loads(request["contents"][0]["parts"][0]["text"])
        if "batch_reports" in payload or "cross_checks" in payload:
            return raw
        if self.always_bad or "validation_feedback" not in payload:
            if self.mode == "api":
                raise GenerationError("GEMINI_RATE_LIMITED")
            if self.mode == "json":
                return "malformed-json"
            value = json.loads(raw)
            if self.mode == "schema":
                value["verdict"]["issue_checks"][0]["coverage"] = []
            else:
                # Reproduce the saved failure: none but IDs retained.
                for check in value["verdict"]["issue_checks"]:
                    check["coverage"] = "none"
            return json.dumps(value)
        return raw


@pytest.mark.parametrize("mode", ["consistency", "json", "schema"])
def test_one_retry_keeps_evidence_and_revalidates_result(mode):
    model = ContractModel(mode=mode)
    carrier, model, events = run(base_sources(count=1), model=model, local_max=1)
    assert len(model.requests) == carrier.telemetry["provider_calls"] == 2
    first, second = model.requests
    p1 = json.loads(first["contents"][0]["parts"][0]["text"])
    p2 = json.loads(second["contents"][0]["parts"][0]["text"])
    assert p1 == {k: v for k, v in p2.items() if k != "validation_feedback"}
    assert first["generationConfig"] == second["generationConfig"]
    assert len([e for e in events if e["phase"] == "batch_contract_retry"]) == 1
    receipt = carrier.adapted.native_context["manifest"]["batches"][0]["retry"]
    if mode == "consistency":
        assert receipt["feedback"]["violations"][0]["rule"] == "NONE_REQUIRES_EMPTY_EVIDENCE_IDS"
        # The model's corrected partial verdict remains partial; code did not
        # silently turn the malformed original into a valid none verdict.
        assert carrier.judge_result["issue_checks"][0]["coverage"] == "partial"
    assert restore_judge_carrier(asdict(carrier)) == carrier


def test_second_invalid_output_stops_without_third_call():
    model = ContractModel(always_bad=True)
    with pytest.raises(PackingError, match="INVALID_OUTPUT_CONSISTENCY") as error:
        run(base_sources(count=1), model=model)
    assert len(model.requests) == 2
    assert error.value.diagnostic["provider_calls"] == 2
    assert error.value.diagnostic["unassessed_evidence_ids"]
    assert error.value.diagnostic["final_verdict_available"] is False


def test_provider_error_is_not_a_contract_retry():
    model = ContractModel(mode="api")
    with pytest.raises(PackingError, match="GEMINI_RATE_LIMITED"):
        run(base_sources(count=1), model=model)
    assert len(model.requests) == 1


@pytest.mark.parametrize("change", ["feedback", "invalid_output", "digest", "tokens"])
def test_rehashed_retry_receipt_tampering_is_rejected(change):
    carrier, _, _ = run(base_sources(count=1), model=ContractModel())
    raw = asdict(carrier)
    m = raw["adapted"]["native_context"]["manifest"]
    receipt = m["batches"][0]["retry"]
    if change == "feedback":
        receipt["feedback"]["violations"] = []
    elif change == "invalid_output":
        receipt["invalid_output"] = json.dumps({"verdict": m["batches"][0]["result"], "cross_checks": []})
    elif change == "digest":
        receipt["request_digest"] = "0" * 64
    else:
        receipt["input_tokens"] = 20000
    m["manifest_digest"] = digest({k: v for k, v in m.items() if k != "manifest_digest"})
    with pytest.raises(ValueError, match="JUDGE_INVALID_NATIVE_CARRIER"):
        restore_judge_carrier(raw)


def test_contract_feedback_is_content_free_and_does_not_mutate_output():
    raw = {"verdict": {"issue_checks": [{"coverage": "none", "evidence_ids": ["untrusted text"]}]}}
    previous = deepcopy(raw)
    feedback = contract_feedback(json.dumps(raw), "INVALID_OUTPUT_CONSISTENCY")
    assert "untrusted text" not in json.dumps(feedback)
    assert raw == previous
