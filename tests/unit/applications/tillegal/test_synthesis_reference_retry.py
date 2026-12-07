import json
from copy import deepcopy
from dataclasses import asdict

import pytest

from src.applications.tillegal.agents.judge.adapter import restore_judge_carrier
from src.applications.tillegal.agents.judge.context_pack import PackingError, digest
from tests.unit.applications.tillegal.test_related_judge_batches import Model, base_sources, run


class WrongSynthesisReference(Model):
    def __init__(self, banned, repeat=False):
        super().__init__()
        self.banned = banned
        self.repeat = repeat
        self.finals = 0

    def generate_prepared(self, request):
        result = json.loads(super().generate_prepared(request))
        payload = json.loads(request["contents"][0]["parts"][0]["text"])
        final = "batch_reports" in payload
        verdict = result if final else result["verdict"]
        if final:
            self.finals += 1
            assert "allowed_issue_evidence" in payload
            if self.finals == 1 or self.repeat:
                verdict["issue_checks"][0]["evidence_ids"].append(self.banned)
                verdict["issue_checks"][0]["evidence_ids"] = list(
                    dict.fromkeys(verdict["issue_checks"][0]["evidence_ids"])
                )
                verdict["usable_evidence_ids"] = verdict["issue_checks"][0]["evidence_ids"]
                return json.dumps(verdict)
        for check in verdict["issue_checks"]:
            check["evidence_ids"] = [eid for eid in check["evidence_ids"] if eid != self.banned]
            if not check["evidence_ids"]:
                check["coverage"] = "none"
        verdict["usable_evidence_ids"] = [eid for eid in verdict["usable_evidence_ids"] if eid != self.banned]
        return json.dumps(result)


def test_wrong_synthesis_reference_retries_once_without_repeating_batches_and_restores():
    base = base_sources(count=3)
    banned = next(iter(base.evidence_map))
    carrier, model, events = run(base, model=WrongSynthesisReference(banned))
    assert model.finals == 2
    assert len([e for e in events if e["phase"] == "batch_finished"]) == 3
    retry = next(e for e in events if e["phase"] == "synthesis_contract_retry")
    assert retry["feedback"]["violations"][0]["invalid_evidence_ids"] == [banned]
    assert banned not in carrier.judge_result["usable_evidence_ids"]
    assert restore_judge_carrier(asdict(carrier)) == carrier
    raw = deepcopy(asdict(carrier))
    manifest = raw["adapted"]["native_context"]["manifest"]
    manifest["synthesis"]["retry"]["feedback"]["violations"] = []
    manifest["manifest_digest"] = digest({k: v for k, v in manifest.items() if k != "manifest_digest"})
    with pytest.raises(ValueError):
        restore_judge_carrier(raw)


def test_repeated_invalid_reference_is_not_silently_accepted():
    base = base_sources(count=3)
    model = WrongSynthesisReference(next(iter(base.evidence_map)), repeat=True)
    with pytest.raises(PackingError, match="SYNTHESIS_REFERENCE_INVALID"):
        run(base, model=model)
    assert model.finals == 2
