"""Regression for bound-report tampering and concurrent ownership of paid attempts."""

import asyncio
import threading
from copy import deepcopy
from types import SimpleNamespace

import pytest

from examples.orchestrator_verify_offline import FixtureVerifier, fixture_verified_workflow
from src.applications.tillegal.agents.verify.agent import VerifyAgent
from src.applications.tillegal.agents.verify.contracts import VerifyError
from src.applications.tillegal.graphs.multi_round import MultiRoundOutput
from src.framework.llm.attempt_scope import current_attempt_scope
from src.framework.llm.providers.gemini_budgeted import GenerationBudget
from src.framework.runtime.execution_context import ExecutionContext


@pytest.fixture(scope="module")
def verified_output():
    async def execute():
        workflow, question, *_ = fixture_verified_workflow()
        return await workflow.execute(question, ExecutionContext(run_id="bound", request_id="bound"))

    return asyncio.run(execute()).model_dump(mode="json")


@pytest.mark.parametrize(
    "change",
    [
        "claim_text",
        "citation_ids",
        "missing_pair",
        "pair_source",
        "pair_status",
        "claim_status",
        "overall_status",
        "claim_dimensions",
        "content_support",
        "quote_text",
        "quote_offset",
        "context_hash",
        "context_source",
        "context_claim",
        "skip_with_draft",
        "partial_without_errors",
    ],
)
def test_tampered_report_rejected(verified_output, change):
    value = deepcopy(verified_output)
    report = value["verification_report"]
    claim = report["claim_reports"][0]
    pair = next(iter(claim["pairs"].values()))
    if change == "claim_text":
        claim["original_text"] = "Different claim never submitted"
    elif change == "citation_ids":
        claim["original_citation_ids"] = ["foreign"]
    elif change == "missing_pair":
        claim["pairs"] = {}
    elif change == "pair_source":
        pair["original_citation"]["evidence_id"] = "foreign"
    elif change == "pair_status":
        pair["verification_status"] = "VERIFIED"
    elif change == "claim_status":
        claim["verification_status"] = "VERIFIED"
    elif change == "overall_status":
        report["overall_status"] = "VERIFIED"
    elif change == "claim_dimensions":
        claim["dimensions"]["legal_version"]["outcome"] = "PASS"
    elif change == "content_support":
        claim["content_supported"] = not claim["content_supported"]
    elif change == "quote_text":
        pair["semantic"]["quotes"][0]["quote"] = "invented quotation"
    elif change == "quote_offset":
        pair["semantic"]["quotes"][0]["start"] = 9999
    elif change == "context_hash":
        report["context_manifest"][0]["sha256"] = "0" * 64
    elif change == "context_source":
        report["context_manifest"][0]["source_document_id"] = "foreign"
    elif change == "context_claim":
        report["context_manifest"][0]["claim_id"] = "foreign"
    elif change == "skip_with_draft":
        report.update(run_status="SKIPPED", claim_reports=[], context_manifest=[], overall_status=None)
        value["verification_status"] = "SKIPPED"
    else:
        report["run_status"] = "PARTIAL"
        value.update(verification_status="PARTIAL", workflow_status="ERROR")
    with pytest.raises(ValueError):
        MultiRoundOutput.model_validate(value)


def test_unchanged_report_roundtrips(verified_output):
    assert MultiRoundOutput.model_validate(verified_output).verification_report["overall_status"] == "UNVERIFIED"


@pytest.mark.parametrize("same_request", [False, True])
@pytest.mark.parametrize("semantic_failure", [False, True])
def test_concurrent_scoped_ledger_on_owner_loop(tmp_path, same_request, semantic_failure):
    async def execute():
        loop = asyncio.get_running_loop()
        budget = GenerationBudget(tmp_path / "shared-budget.json")
        barrier = threading.Barrier(2)
        scopes = []

        class ScopedVerifier(FixtureVerifier):
            completion = SimpleNamespace(budget=budget)
            first_verification = None

            def assess(self, claim, citations, contexts):
                async def paid_attempt_fixture():
                    scope = current_attempt_scope()
                    assert scope["claim_id"] == claim["claim_id"]
                    scopes.append(scope)
                    self.first_verification = self.first_verification or scope["verification_id"]
                    attempt = budget.reserve("gemini-3.5-flash-lite", "verify", 128, 128)
                    budget.finish(
                        attempt,
                        {
                            "state": "FINISHED",
                            "error_code": None,
                            "returned_model": scope["verification_id"],
                            "usage": {"owner": scope["verification_id"]},
                            "estimated_cost_usd": 0.0001,
                            "latency_seconds": 0.001,
                        },
                    )

                asyncio.run_coroutine_threadsafe(paid_attempt_fixture(), loop).result(timeout=3)
                barrier.wait(timeout=3)
                if (
                    semantic_failure
                    and claim["claim_id"] == "C1"
                    and current_attempt_scope()["verification_id"] == self.first_verification
                ):
                    raise VerifyError("VERIFY_INVALID_SEMANTIC_OUTPUT")
                return super().assess(claim, citations, contexts)

        workflow, question, *_ = fixture_verified_workflow(verify_agent=VerifyAgent(ScopedVerifier(), mode="fixture"))
        results = await asyncio.gather(
            *[
                workflow.execute(
                    question, ExecutionContext(run_id=f"run-{i}", request_id="same" if same_request else f"req-{i}")
                )
                for i in range(2)
            ]
        )
        owned_ids = []
        for result in results:
            report = result.verification_report
            vid = report["execution"]["verification_id"]
            assert report["execution"]["attempt_count"] == report["execution"]["semantic_invocations"] == 2
            attempts = []
            for claim in report["claim_reports"]:
                meta = claim["execution"]
                assert meta["attempt_count"] == 1
                assert meta["returned_model"] == vid and meta["usage"]["owner"] == vid
                attempts.extend(meta["attempt_ids"])
            owned_ids.append(set(attempts))
        assert not owned_ids[0].intersection(owned_ids[1])
        assert len(budget.entries()) == 4
        assert len({s["verification_id"] for s in scopes}) == 2
        assert all({"request_id", "verification_id", "claim_id"} <= set(row) for row in budget.entries())
        assert current_attempt_scope() == {}
        if semantic_failure:
            # A persistent model-output defect degrades the claim to UNVERIFIED
            # after the semantic retry; a transient one is absorbed silently.
            assert not any(r.verification_report["errors"] for r in results)

    asyncio.run(execute())


def test_coherent_status_rewrite_cannot_invent_legal_proofs(verified_output):
    value = deepcopy(verified_output)
    report = value["verification_report"]
    for claim in report["claim_reports"]:
        for pair in claim["pairs"].values():
            for check in pair["dimensions"].values():
                check.update(outcome="PASS", reason_codes=["FORGED_PROOF"], proof_ids=["invented"])
            pair["verification_status"] = "VERIFIED"
        claim["dimensions"] = deepcopy(next(iter(claim["pairs"].values()))["dimensions"])
        claim["verification_status"] = "VERIFIED"
    report["overall_status"] = "VERIFIED"
    with pytest.raises(ValueError, match="VERIFY_REPORT_UNPROVEN_GATE_UPGRADE"):
        MultiRoundOutput.model_validate(value)
