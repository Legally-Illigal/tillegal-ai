"""Portable real Case 1 contracts; no runtime artifacts or provider calls."""

import asyncio
import json
from copy import deepcopy
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from examples.orchestrator_recovery_offline import fixture_recovery_workflow
from examples.orchestrator_verify_offline import FixtureVerifier
from src.applications.tillegal.agents.judge.adapter import restore_judge_carrier
from src.applications.tillegal.agents.response.adapter import adapt_judge, select_context
from src.applications.tillegal.agents.response.agent import SummaryAgent
from src.applications.tillegal.agents.response.prompts import summary_messages
from src.applications.tillegal.agents.response.revision import revise
from src.applications.tillegal.agents.response.revision_projection import revision_feedback
from src.applications.tillegal.agents.response.schemas import SummaryLimits, validate_input
from src.applications.tillegal.agents.verify.adapter import restore_carrier
from src.applications.tillegal.agents.verify.agent import VerifyAgent
from src.applications.tillegal.agents.verify.integration import check_report
from src.framework.llm.providers.gemini_adapter import GeminiProviderError
from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget
from tests.graph.test_multi_round_workflow import run


@pytest.fixture
def case():
    return json.loads(
        (Path(__file__).parents[1] / "fixtures/shared_supabase/revision_case1.json").read_text(encoding="utf-8")
    )


def inputs(case):
    previous, carrier, report = (case[k] for k in ("summary_output", "judge_carrier", "verification_report"))
    value = adapt_judge(restore_judge_carrier(carrier), stop_reason=previous["stop_reason"], draft_version=2)
    value.update(previous_draft=previous, verification_report=report)
    value, projected = validate_input(value, SummaryLimits())
    selected, context, _ = select_context(value, projected)
    return previous, carrier, report, value, selected, context


class RecordingSummary:
    mode = "mock"
    messages = None

    def generate(self, messages):
        self.messages = deepcopy(messages)
        value = json.loads(messages[-1]["content"])
        old = value["previous_draft"]
        claim = old["claims"][0]
        # Controlled fixture revision: only the indicated claim is narrowed.
        return json.dumps(
            {
                "units": [
                    {
                        "text": value["evidence"][0]["content"].split(" > ")[-1],
                        "issue_ids": claim["issue_ids"],
                        "evidence_ids": [value["evidence"][0]["evidence_id"]],
                        "statement_type": "source_statement",
                    }
                ],
                "limitations": [],
                "abstain": False,
            }
        )


def test_real_case_revision_projection_and_reverify(case):
    before = deepcopy(case)
    previous, carrier, report, value, selected, context = inputs(case)
    original = summary_messages(value, selected, context, SummaryLimits())
    provider = RecordingSummary()
    result = revise(SummaryAgent(provider), previous, carrier, report, ["C1"])
    assert result["status"] == "READY", result
    assert case == before
    check_report(previous, carrier, report)
    payload = json.loads(provider.messages[-1]["content"])
    feedback = payload["verification_report"]
    assert len(provider.messages[-1]["content"]) < len(original[-1]["content"]) * 0.5
    assert not {"base_report", "cited_report", "context_pack", "context_manifest", "claim_reports"} & set(feedback)
    assert feedback["target_claim_ids"] == ["C1"] and feedback["binding"] == report["binding"]
    assert feedback["citation_mapping"][0]["citation_id"] == "R1"
    assessment = next(iter(feedback["assessments"].values()))[0]
    assert assessment["pairs"]["R1"]["semantic"] == report["claim_reports"][0]["pairs"]["R1"]["semantic"]
    assert feedback["temporal_assessments"] == report["temporal_assessments"]
    content = selected[0]["content"]
    assert provider.messages[-1]["content"].count(content) == 1
    assert original[-1]["content"].count(content) == 7
    claim = previous["claims"][0]["text"]
    assert provider.messages[-1]["content"].count(claim) == 2
    assert original[-1]["content"].count(claim) == 6
    for ctx in feedback["contexts"].values():
        ref = ctx["text_ref"]
        actual = (
            next(e["content"] for e in selected if e["evidence_id"] == ref["evidence_id"])
            if "evidence_id" in ref
            else feedback["legal_texts"][ref["legal_text_id"]]
        )
        assert actual == content
    draft = result["draft"]
    new_report = VerifyAgent(FixtureVerifier(), mode="fixture").verify(draft, restore_carrier(carrier))
    check_report(draft, carrier, new_report)
    with pytest.raises(ValueError):
        check_report(draft, carrier, report)
    assert draft["draft_version"] == 2 and new_report["run_status"] == "COMPLETE"
    assert new_report["overall_status"] != "VERIFIED"  # Mock semantic support does not create legal proof.


@pytest.mark.parametrize(
    "field,value",
    [
        ("source_document_id", "other-source"),
        ("snapshot_id", "other-snapshot"),
        ("document_version_id", "other-version"),
        ("representation", "parsed_block"),
        ("source_metadata_json", '{"source":"different"}'),
    ],
)
def test_context_provenance_is_not_merged(case, field, value):
    previous, carrier, report, _, selected, _ = inputs(case)
    block = deepcopy(report["context_pack"]["cited_contexts"][0])
    block[field] = value
    block["context_id"] = "distinct-context"
    report["context_manifest"].append(block)
    projection = revision_feedback(previous, carrier, report, selected, ["C1"])
    matches = [x for x in projection["contexts"].values() if x["context_id"] == "distinct-context"]
    assert len(matches) == 1
    if field == "source_metadata_json":
        assert projection["provenance_metadata"][matches[0]["source_metadata_json_ref"]] == value
    else:
        assert "legal_text_id" in matches[0]["text_ref"]
        assert matches[0][field] == value


def test_tampered_report_rejected_before_model(case):
    previous, carrier, report, *_ = inputs(case)
    report["claim_reports"][0]["pairs"]["R1"]["semantic"]["label"] = "SUPPORTED"
    provider = RecordingSummary()
    result = revise(SummaryAgent(provider), previous, carrier, report, ["C1"])
    assert result["status"] == "ERROR" and provider.messages is None


def test_complete_graph_revises_and_verifies_new_binding():
    result = run(fixture_recovery_workflow())
    assert result.trace.count("verify") == 2 and "revise_draft" in result.trace
    old, new = result.recovery_info["history"]
    check_report(old["summary"], old["carrier"], old["report"])
    check_report(new["summary"], new["carrier"], new["report"])
    assert old["binding"]["draft_sha256"] != new["binding"]["draft_sha256"]
    assert result.recovery_info["counters"]["revisions_created"] == 1


@pytest.mark.parametrize(
    "count,code,reason",
    [
        (8203, "GEMINI_INPUT_TOKEN_LIMIT", "INPUT_TOKEN_LIMIT_EXCEEDED"),
        (None, "GEMINI_TOKEN_PREFLIGHT_FAILED", "INVALID_TOKEN_COUNT"),
        (True, "GEMINI_TOKEN_PREFLIGHT_FAILED", "INVALID_TOKEN_COUNT"),
        (0, "GEMINI_TOKEN_PREFLIGHT_FAILED", "INVALID_TOKEN_COUNT"),
        ("secret-invalid", "GEMINI_TOKEN_PREFLIGHT_FAILED", "INVALID_TOKEN_COUNT"),
    ],
)
@pytest.mark.parametrize("existing_ledger", [False, True])
def test_failed_preflight_persists_diagnostics_without_reservation(
    monkeypatch, tmp_path, count, code, reason, existing_ledger
):
    calls = []
    real_client = httpx.AsyncClient

    def handler(request):
        calls.append(request.url.path)
        if request.method == "GET":
            return httpx.Response(200, json={"supportedGenerationMethods": ["generateContent", "countTokens"]})
        assert request.url.path.endswith(":countTokens")
        return httpx.Response(200, json={"totalTokens": count})

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(handler)))
    budget = GenerationBudget(tmp_path / "ledger.json")
    if existing_ledger:
        attempt = budget.reserve("gemini-3.5-flash-lite", "summary", 8000, 4096)
        budget.finish(attempt, {"state": "FINISHED"})
    before = budget.path.read_bytes() if budget.path.exists() else None
    completion = BudgetedGeminiCompletion(SecretStr("secret"), budget, max_input_tokens=8000, stage="summary")
    with pytest.raises(GeminiProviderError) as exc:
        asyncio.run(completion(model="gemini-3.5-flash-lite", system="s", user="u", schema={"type": "object"}))
    assert exc.value.code == code
    assert (budget.path.read_bytes() if budget.path.exists() else None) == before
    assert not any(x.endswith(":generateContent") for x in calls)
    diagnostic = json.loads(budget.path.with_suffix(".preflight.jsonl").read_text())
    assert diagnostic["configured_input_token_limit"] == 8000 and diagnostic["reason"] == reason
    assert diagnostic["input_token_count"] == (count if type(count) is int else None)
    assert diagnostic["request_sha256"] and "secret" not in json.dumps(diagnostic)


def test_revision_failure_keeps_safe_preflight_diagnostics(case):
    from src.applications.tillegal.agents.judge.support import GenerationError

    previous, carrier, report, *_ = inputs(case)
    diagnostic = {
        "input_token_count": 8203,
        "configured_input_token_limit": 8000,
        "reason": "INPUT_TOKEN_LIMIT_EXCEEDED",
    }

    class BlockedProvider:
        mode = "mock"

        def generate(self, messages):
            error = GenerationError("GEMINI_INPUT_TOKEN_LIMIT")
            error.metadata = {"preflight": diagnostic}
            raise error

    result = revise(SummaryAgent(BlockedProvider()), previous, carrier, report, ["C1"])
    assert result["status"] == "ERROR" and result["reason_code"] == "GEMINI_INPUT_TOKEN_LIMIT"
    assert result["telemetry"]["provider"]["preflight"] == diagnostic
    check_report(previous, carrier, report)


def test_owner_loop_preserves_preflight_diagnostics():
    from src.applications.tillegal.agents.judge.support import GenerationError
    from src.applications.tillegal.agents.response.schemas import LLM_OUTPUT_SCHEMA
    from src.applications.tillegal.owner_loop_provider import OwnerLoopProvider

    diagnostic = {"input_token_count": 8203, "configured_input_token_limit": 8000}

    async def scenario():
        async def complete(**kwargs):
            error = GeminiProviderError("GEMINI_INPUT_TOKEN_LIMIT")
            error.diagnostics = {**diagnostic, "raw_response": "must-not-leak", "headers": {"key": "secret"}}
            raise error

        provider = OwnerLoopProvider(
            complete, "fixture", asyncio.get_running_loop(), LLM_OUTPUT_SCHEMA, LLM_OUTPUT_SCHEMA
        )
        with pytest.raises(GenerationError) as exc:
            await asyncio.to_thread(provider.generate, [{"content": "s"}, {"content": "u"}])
        assert exc.value.metadata == {"preflight": diagnostic}

    asyncio.run(scenario())


def test_candidate_exclusion_reason_and_context_survive_projection(case):
    previous, carrier, report, _, selected, _ = inputs(case)
    block = deepcopy(report["context_pack"]["cited_contexts"][0])
    report["context_pack"]["candidates"] = [
        {"claim_id": "C1", "eligible": False, "reason_codes": ["VERSION_UNCONFIRMED"], "context": block}
    ]
    result = revision_feedback(previous, carrier, report, selected, ["C1"])
    (selection,) = result["context_selection"].values()
    assert selection["eligible"] is False and selection["reason_codes"] == ["VERSION_UNCONFIRMED"]
    assert result["contexts"][selection["context_ref"]]["sha256"] == block["sha256"]
