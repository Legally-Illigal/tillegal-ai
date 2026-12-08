import json
from copy import deepcopy
from dataclasses import asdict

from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult, restore_judge_carrier
from src.applications.tillegal.agents.judge.agent import JudgeAgent
from src.applications.tillegal.agents.judge.incremental import project
from src.applications.tillegal.agents.judge.multiround import adapt_rounds
from src.applications.tillegal.agents.judge.support import canonical_json
from tests.unit.applications.tillegal.test_judge_context_pack import archive, verdict


def pair():
    old = adapt_rounds(archive(round_count=1, per_round=2, size=2000))
    current = adapt_rounds(archive(round_count=2, per_round=2, size=2000))
    return NativeJudgeResult(old, verdict(old.judge_input, full=False), {}), current


def test_projection_saves_text_keeps_report_and_original_carrier():
    previous, current = pair()
    before = canonical_json(asdict(current))
    payload, manifest = project(current, previous)
    assert payload["previous_assessment"] == previous.judge_result
    assert manifest["report_only_evidence_ids"]
    assert all(
        "content" not in e for e in payload["evidence"] if e["evidence_id"] in manifest["report_only_evidence_ids"]
    )
    assert len(canonical_json(payload)) < len(canonical_json(current.judge_input))
    assert before == canonical_json(asdict(current))


def test_structurally_related_old_sources_are_reread(monkeypatch):
    previous, current = pair()
    old_id = next(iter(previous.adapted.evidence_map))
    new_id = next(iter(set(current.evidence_map) - set(previous.adapted.evidence_map)))
    monkeypatch.setattr(
        "src.applications.tillegal.agents.judge.evidence_relations.relations",
        lambda base: [{"evidence_ids": [old_id, new_id]}],
    )
    payload, manifest = project(current, previous)
    assert old_id in manifest["reread_evidence_ids"]
    assert "content" in next(e for e in payload["evidence"] if e["evidence_id"] == old_id)


def test_incompatible_or_same_archive_does_not_reuse():
    previous, current = pair()
    assert project(previous.adapted, previous) is None
    changed = deepcopy(current)
    changed.judge_input["as_of_date"] = "2027-01-01"
    assert project(changed, previous) is None
    changed = deepcopy(current)
    changed.evidence_map[next(iter(previous.adapted.evidence_map))]["native"]["content"] += "changed"
    assert project(changed, previous) is None


def test_agent_sends_compact_context_but_returns_restorable_full_carrier():
    previous, current = pair()

    class Provider:
        mode = "fixture"
        model = "fixture"

        def generate(self, messages):
            self.payload = json.loads(messages[1]["content"])
            return json.dumps(verdict(current.judge_input, full=False))

    provider = Provider()
    telemetry = {}
    result = JudgeAgent(provider).evaluate(
        current.judge_input, telemetry=telemetry, previous_assessment=previous, current_adapted=current
    )
    assert result["status"] == "INSUFFICIENT"
    assert "previous_assessment" in provider.payload
    assert telemetry["incremental_context"]["report_only_evidence_ids"]
    carrier = NativeJudgeResult(current, result, telemetry)
    assert restore_judge_carrier(asdict(carrier)) == carrier


def test_old_unread_source_cannot_be_assigned_to_new_issue():
    previous, current = pair()
    prior_result = deepcopy(previous.judge_result)
    prior_result["issue_checks"][0]["evidence_ids"] = []
    prior_result["issue_checks"][0]["coverage"] = "none"
    previous = NativeJudgeResult(previous.adapted, prior_result, {})

    class Provider:
        def generate(self, messages):
            return json.dumps(verdict(current.judge_input, full=False))

    result = JudgeAgent(Provider()).evaluate(current.judge_input, previous_assessment=previous, current_adapted=current)
    assert result["error_code"] == "JUDGE_INCREMENTAL_UNREAD_REFERENCE"
