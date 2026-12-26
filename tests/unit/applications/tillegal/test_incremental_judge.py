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


def test_unread_accepted_sources_survive_three_rounds_and_reach_summary():
    from src.applications.tillegal.agents.response.adapter import adapt_judge

    previous, current = pair()
    accepted = set(previous.judge_result["usable_evidence_ids"])
    for count in (2, 3):
        current = adapt_rounds(archive(round_count=count, per_round=2, size=2000))
        payload, manifest = project(current, previous)
        unread_accepted = accepted & set(manifest["report_only_evidence_ids"])
        assert unread_accepted
        fresh = set(manifest["new_evidence_ids"])
        proposed = verdict(current.judge_input, full=False)
        proposed["usable_evidence_ids"] = sorted(fresh)
        for check in proposed["issue_checks"]:
            check["evidence_ids"] = sorted(fresh)

        class Provider:
            def generate(self, messages):
                return json.dumps(proposed)

        original = deepcopy(proposed)
        telemetry = {}
        result = JudgeAgent(Provider()).evaluate(
            current.judge_input, telemetry=telemetry, previous_assessment=previous, current_adapted=current
        )
        assert result["status"] == "INSUFFICIENT"
        assert accepted <= set(result["usable_evidence_ids"])
        assert result["missing_items"] == proposed["missing_items"]
        assert all(c["coverage"] == "partial" for c in result["issue_checks"])
        assert telemetry["retained_accepted_evidence"]
        assert proposed == original
        previous = NativeJudgeResult(current, result, telemetry)
    summary_input = adapt_judge(previous, stop_reason="search_budget_exhausted", draft_version=1)
    from src.applications.tillegal.agents.response.adapter import select_context, validate_native

    native, projected = validate_native(summary_input)
    selected, _, _ = select_context(native, projected)
    assert accepted <= {e["evidence_id"] for e in selected}
    assert all(e["content"] for e in selected)


def test_retention_does_not_promote_unapproved_sources_or_other_issues():
    from src.applications.tillegal.agents.judge.incremental import retain_unread_accepted

    previous, current = pair()
    prior = deepcopy(previous.judge_result)
    accepted = prior["usable_evidence_ids"][0]
    prior["usable_evidence_ids"] = [accepted]
    for check in prior["issue_checks"][1:]:
        check["evidence_ids"] = []
        check["coverage"] = "none"
    proposed = verdict(current.judge_input, full=False)
    proposed["usable_evidence_ids"] = []
    for check in proposed["issue_checks"]:
        check["evidence_ids"] = []
        check["coverage"] = "none"
    result, retained = retain_unread_accepted(
        proposed, prior, {"report_only_evidence_ids": list(previous.adapted.evidence_map)}, current.judge_input
    )
    assert result["usable_evidence_ids"] == [accepted]
    assert result["issue_checks"][0]["coverage"] == "partial"
    assert all(c["coverage"] == "none" for c in result["issue_checks"][1:])
    assert retained


def test_reread_or_error_does_not_restore_old_approval():
    from src.applications.tillegal.agents.judge.incremental import retain_unread_accepted
    from src.applications.tillegal.agents.judge.schemas import error_result

    previous, current = pair()
    proposed = verdict(current.judge_input, full=False)
    fresh = sorted(set(current.evidence_map) - set(previous.adapted.evidence_map))
    proposed["usable_evidence_ids"] = fresh
    for check in proposed["issue_checks"]:
        check["evidence_ids"] = fresh
    result, retained = retain_unread_accepted(
        proposed, previous.judge_result, {"report_only_evidence_ids": []}, current.judge_input
    )
    assert result == proposed and retained == []
    error = error_result("PROVIDER_ERROR")
    result, retained = retain_unread_accepted(error, previous.judge_result, {}, current.judge_input)
    assert result == error and retained == []
