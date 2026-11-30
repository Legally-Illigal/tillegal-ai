"""Bound context expansion uses the production graph and actual provider payloads."""

import asyncio
from copy import deepcopy

import pytest

from examples.orchestrator_context_offline import fixture_context_workflow
from src.applications.tillegal.agents.verify.context_pack import build_context_pack, relation
from src.applications.tillegal.agents.verify.expanded import AccumulatedVerifyAgent
from src.applications.tillegal.agents.verify.integration import check_report
from src.applications.tillegal.graphs.multi_round import MultiRoundOutput
from src.framework.runtime.execution_context import ExecutionContext


async def run(**kwargs):
    workflow, question, retrieval, verifier = fixture_context_workflow(**kwargs)
    output = await workflow.execute(question, ExecutionContext(request_id="context-test", run_id="context-test"))
    return output, retrieval, verifier


@pytest.fixture(scope="module")
def expanded():
    return asyncio.run(run())


def test_real_graph_reads_old_and_new_evidence_without_rewriting_draft(expanded):
    output, retrieval, verifier = expanded
    assert output.workflow_status == "COMPLETED"
    assert output.draft_version == 1
    assert output.counters.search_rounds_completed == 2
    assert len(retrieval.calls) == 2
    history = output.recovery_info["history"]
    assert len(history) == 2
    before, after = history
    assert before["summary"]["claims"] == after["summary"]["claims"]
    assert before["summary"]["citations"] == after["summary"]["citations"]
    assert before["binding"] != after["binding"]
    report = after["report"]
    assert report["claim_reports"][0]["content_supported"] is False
    assert report["expanded_claim_reports"][0]["content_supported"] is True
    assert report["overall_status"] != "VERIFIED"
    assert report["whole_response_verified"] is False
    assert output.recovery_info["stop_reason"] == "EXPANDED_SUPPORT_CITATION_ATTRIBUTION_UNRESOLVED"
    contexts = verifier.inputs[-1][1]
    assert {c.origin for c in contexts} == {"cited", "expanded"}
    assert len({c.evidence_id for c in contexts}) == 2
    candidate = next(c for c in report["context_pack"]["candidates"] if c["context"])
    assert candidate["provenance"]
    assert candidate["context"]["representation"] == "retrieval_chunk_content"
    quote = report["expanded_claim_reports"][0]["joint"]["quotes"][0]
    assert quote["evidence_id"] == candidate["evidence_id"]
    assert quote["context_sha256"] == candidate["context"]["sha256"]
    MultiRoundOutput.model_validate(output.model_dump(mode="json"))


@pytest.mark.parametrize("kind", ["alternative", "snapshot", "unknown"])
def test_unproven_context_stops_without_extra_verify(kind):
    output, retrieval, verifier = asyncio.run(run(relation=kind))
    assert output.recovery_info["stop_reason"] == "NO_NEW_ELIGIBLE_VERIFY_CONTEXT"
    assert len(retrieval.calls) == 2
    assert len(output.recovery_info["history"]) == 1
    assert not any(any(c.origin == "expanded" for c in contexts) for _, contexts in verifier.inputs)


@pytest.mark.parametrize(
    "change",
    [
        "quote",
        "evidence",
        "hash",
        "provenance",
        "relation",
        "request",
        "verdict",
        "legal_gate",
        "skip",
        "manifest",
        "owner",
    ],
)
def test_expanded_report_tamper_rejected(expanded, change):
    output = expanded[0]
    snap = deepcopy(output.recovery_info["history"][-1])
    report = snap["report"]
    entry = report["expanded_claim_reports"][0]
    context = next(x for x in report["context_pack"]["candidates"] if x["context"])
    if change == "quote":
        entry["joint"]["quotes"][0]["quote"] = "fabricated"
    elif change == "evidence":
        entry["joint"]["quotes"][0]["evidence_id"] = "foreign"
    elif change == "hash":
        context["context"]["sha256"] = "0" * 64
    elif change == "provenance":
        context["provenance"] = []
    elif change == "relation":
        context["classification"] = "ALTERNATIVE_SOURCE"
    elif change == "request":
        report["binding"]["request_id"] = "foreign"
    elif change == "verdict":
        entry["content_supported"] = False
    elif change == "legal_gate":
        report["claim_reports"][0]["dimensions"]["legal_version"]["outcome"] = "PASS"
    elif change == "skip":
        entry.update(
            status="NOT_EVALUATED", reason_code="NO_ELIGIBLE_CONTEXT", pairs={}, joint=None, content_supported=None
        )
        entry["execution"]["semantic_invocations"] = 0
    elif change == "manifest":
        report["context_manifest"][-1]["text"] = "foreign"
    else:
        entry["execution"]["verification_id"] = "foreign"
    with pytest.raises(ValueError):
        check_report(snap["summary"], snap["carrier"], report)


def test_stale_report_and_changed_context_configuration(expanded):
    before, after = expanded[0].recovery_info["history"]
    with pytest.raises(ValueError):
        check_report(after["summary"], after["carrier"], before["report"])
    pack = build_context_pack(after["summary"], after["carrier"], config={"max_expansions_per_citation": 0})
    with pytest.raises(ValueError):
        check_report(after["summary"], after["carrier"], after["report"], context_pack=pack)


def test_context_caps_prioritize_cited_and_never_prove_completeness(expanded):
    snap = expanded[0].recovery_info["history"][-1]
    pack = build_context_pack(snap["summary"], snap["carrier"], config={"max_expansions_per_citation": 0})
    assert pack.cited_contexts
    assert all(x.context is None and x.omitted_reason == "EXPANSION_ITEM_CAP" for x in pack.candidates)
    from src.applications.tillegal.agents.verify.context_pack import selection_complete

    assert not selection_complete(pack, "C1")


def test_calls_share_one_budget(expanded):
    from examples.orchestrator_context_offline import ContextVerifier
    from src.applications.tillegal.agents.verify.adapter import restore_carrier

    snap = expanded[0].recovery_info["history"][-1]
    provider = ContextVerifier()
    agent = AccumulatedVerifyAgent(provider, mode="fixture", expansion_config={"max_semantic_calls": 1})
    report = agent.verify(snap["summary"], restore_carrier(snap["carrier"]))
    assert len(provider.inputs) == 1
    assert report["expanded_claim_reports"][0]["reason_code"] == "VERIFY_EXPANSION_CALL_BUDGET"
    assert report["run_status"] == "PARTIAL"


def test_explicit_structure_links_only():
    original = {"source_document_id": "d", "source_snapshot_id": "s", "document_structure_id": "t", "block_id": "b1"}
    candidate = {**original, "block_id": "b2", "chunk_metadata": {"context_block_ids": ["b1"]}}
    assert relation(original, candidate)[0] == "ELIGIBLE_EXPANSION"
    candidate["chunk_metadata"] = {}
    assert relation(original, candidate)[0] == "UNKNOWN_RELATION"
    candidate["source_snapshot_id"] = None
    assert relation(original, candidate)[0] == "UNKNOWN_RELATION"


def test_concurrent_context_history_isolation():
    async def isolated():
        async def one(i):
            workflow, question, *_ = fixture_context_workflow()
            return await workflow.execute(question, ExecutionContext(request_id=f"req-{i}", run_id=f"run-{i}"))

        return await asyncio.gather(one(0), one(1))

    outputs = asyncio.run(isolated())
    ids = []
    for i, output in enumerate(outputs):
        for item in output.recovery_info["history"]:
            assert item["report"]["binding"]["request_id"] == f"req-{i}"
            ids.append(item["report"]["execution"]["expanded_verification_id"])
    assert len(ids) == len(set(ids))


@pytest.mark.parametrize("revised", [False, True])
def test_single_round_and_revised_draft_compatibility(revised):
    from dataclasses import asdict

    from examples.orchestrator_context_offline import ContextVerifier
    from src.applications.tillegal.agents.response.adapter import adapt_judge
    from src.applications.tillegal.agents.response.renderer import render_draft
    from src.applications.tillegal.agents.response.revision import units
    from tests.unit.applications.tillegal.test_verify_native import bundle

    summary, carrier = bundle()
    if revised:
        summary = render_draft(
            adapt_judge(carrier, draft_version=2), {"units": units(summary), "limitations": [], "abstain": False}, []
        )
    report = AccumulatedVerifyAgent(ContextVerifier(), mode="fixture").verify(summary, carrier)
    check_report(summary, asdict(carrier), report)
    assert summary["draft_version"] == (2 if revised else 1)
    assert not any(x["context"] for x in report["context_pack"]["candidates"])


def test_truncation_keeps_citation_first_and_marks_omission():
    from hashlib import sha256

    async def execute():
        workflow, question, retrieval, verifier = fixture_context_workflow(expansion_config={"max_context_chars": 128})
        search = retrieval.search

        async def long_text(request):
            response = await search(request)
            items = []
            for item in response.evidence:
                text = item.content * 20
                items.append(
                    item.model_copy(update={"content": text, "content_sha256": sha256(text.encode()).hexdigest()})
                )
            return response.model_copy(update={"evidence": tuple(items)})

        retrieval.search = long_text
        return await workflow.execute(question, ExecutionContext(request_id="cap", run_id="cap"))

    output = asyncio.run(execute())
    pack = output.verification_report["context_pack"]
    assert pack["cited_contexts"][0]["truncated"]
    assert len(pack["cited_contexts"][0]["text"]) == 128
    assert output.verification_report["claim_reports"][0]["dimensions"]["evidence_completeness"]["outcome"] == "FAIL"
    assert output.recovery_info["stop_reason"] == "NO_NEW_ELIGIBLE_VERIFY_CONTEXT"


def test_concurrent_expanded_ledger_ownership(expanded, tmp_path):
    import threading
    from types import SimpleNamespace

    from examples.orchestrator_context_offline import ContextVerifier
    from src.applications.tillegal.agents.verify.adapter import restore_carrier
    from src.framework.llm.attempt_scope import current_attempt_scope
    from src.framework.llm.providers.gemini_budgeted import GenerationBudget

    snap = expanded[0].recovery_info["history"][-1]
    budget = GenerationBudget(tmp_path / "ledger.json")
    barrier = threading.Barrier(2)

    async def execute():
        loop = asyncio.get_running_loop()

        class PaidFixture(ContextVerifier):
            completion = SimpleNamespace(budget=budget)

            def assess(self, *args):
                async def reserve():
                    scope = current_attempt_scope()
                    assert scope["request_id"] == snap["summary"]["request_id"]
                    attempt = budget.reserve("gemini-3.5-flash-lite", "verify", 128, 128)
                    budget.finish(
                        attempt,
                        {
                            "state": "FINISHED",
                            "error_code": None,
                            "usage": {},
                            "estimated_cost_usd": 0.0001,
                            "latency_seconds": 0.001,
                        },
                    )

                asyncio.run_coroutine_threadsafe(reserve(), loop).result(timeout=3)
                barrier.wait(timeout=3)
                return super().assess(*args)

        agent = AccumulatedVerifyAgent(PaidFixture(), mode="fixture")
        return await asyncio.gather(
            *(
                asyncio.to_thread(agent.verify, deepcopy(snap["summary"]), restore_carrier(snap["carrier"]))
                for _ in range(2)
            )
        )

    reports = asyncio.run(execute())
    ownership = []
    for report in reports:
        check_report(snap["summary"], snap["carrier"], report)
        assert report["execution"]["attempt_count"] == 2
        entry = report["expanded_claim_reports"][0]
        assert entry["execution"]["attempt_count"] == 1
        owned = [e for e in budget.entries() if e["verification_id"] == entry["execution"]["verification_id"]]
        assert [e["attempt"] for e in owned] == entry["execution"]["attempt_ids"]
        ownership.extend(entry["execution"]["attempt_ids"])
    assert len(set(ownership)) == 2


def test_cancel_during_expansion_does_not_publish_late_report():
    import threading

    from examples.orchestrator_context_offline import ContextVerifier

    started, release = threading.Event(), threading.Event()
    events = []

    class Slow(ContextVerifier):
        def assess(self, claim, citations, contexts):
            if claim.get("assessment_scope"):
                started.set()
                release.wait(timeout=5)
            return super().assess(claim, citations, contexts)

    async def execute():
        async def audit(event):
            events.append(event)

        workflow, question, *_ = fixture_context_workflow(verifier=Slow(), audit_sink=audit)
        task = asyncio.create_task(workflow.execute(question, ExecutionContext(request_id="cancel", run_id="cancel")))
        assert await asyncio.to_thread(started.wait, 5)
        task.cancel()
        release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        await asyncio.sleep(0.03)

    asyncio.run(execute())
    assert not any(e["stage"] == "finalize" for e in events)
    completed = [e for e in events if e["stage"] == "verify" and e["phase"] == "completed"]
    assert len(completed) <= 1


def test_search_budget_not_reset():
    output, retrieval, verifier = asyncio.run(run(config={"max_search_rounds": 1}))
    assert output.counters.search_rounds_completed == 1
    assert len(retrieval.calls) == 1
    assert output.recovery_info["stop_reason"] == "TOTAL_SEARCH_BUDGET"
    assert len(verifier.inputs) == 1


def test_expansion_cli_artifacts_and_opt_in(tmp_path, monkeypatch, capsys):
    from scripts import run_multiround as cli

    monkeypatch.setattr(cli, "build_live", lambda *args: pytest.fail("offline must not configure live"))
    with pytest.raises(SystemExit):
        cli.main(["--expand-verify-context", "--output-root", str(tmp_path)])
    assert not list(tmp_path.iterdir())
    assert cli.main(["--with-verify", "--repair-mode", "--expand-verify-context", "--output-root", str(tmp_path)]) == 0
    import json

    folder = next(tmp_path.iterdir())
    pack = json.loads((folder / "verify/context_pack.json").read_text(encoding="utf-8"))
    report = json.loads((folder / "verify/report.json").read_text(encoding="utf-8"))
    actual = json.loads((folder / "verify/input.json").read_text(encoding="utf-8"))
    assert pack == report["context_pack"] == actual["context_pack"]
    assert (folder / "recovery/01/report.json").exists()
    assert (folder / "recovery/02/report.json").exists()
    readable = (folder / "display.txt").read_text(encoding="utf-8")
    assert "có hỗ trợ khi đọc thêm ngữ cảnh" in readable
    assert "trích dẫn gốc vẫn chưa hỗ trợ đầy đủ" in readable


def test_abstain_remains_skipped():
    from dataclasses import asdict

    from examples.orchestrator_context_offline import ContextVerifier
    from src.applications.tillegal.agents.response.adapter import adapt_judge
    from src.applications.tillegal.agents.response.renderer import render_draft
    from tests.unit.applications.tillegal.test_verify_native import bundle

    _, carrier = bundle()
    summary = render_draft(adapt_judge(carrier), {"units": [], "limitations": ["Fixture abstain"], "abstain": True}, [])
    report = AccumulatedVerifyAgent(ContextVerifier(), mode="fixture").verify(summary, carrier)
    assert report["run_status"] == "SKIPPED"
    assert report["execution"]["semantic_invocations"] == 0
    check_report(summary, asdict(carrier), report)


def test_remaining_deadline_prevents_expanded_provider_attempt(expanded):
    from examples.orchestrator_context_offline import ContextVerifier
    from src.applications.tillegal.agents.verify.adapter import restore_carrier

    class SlowNextCall(ContextVerifier):
        def assess(self, *args):
            result = super().assess(*args)
            self.timeout_seconds = 1000000
            return result

    snap = expanded[0].recovery_info["history"][-1]
    provider = SlowNextCall()
    report = AccumulatedVerifyAgent(provider, mode="fixture").verify(snap["summary"], restore_carrier(snap["carrier"]))
    assert len(provider.inputs) == 1
    entry = report["expanded_claim_reports"][0]
    assert entry["status"] == "ERROR"
    assert entry["reason_code"] == "VERIFY_EXPANSION_DEADLINE"
    assert entry["execution"]["semantic_invocations"] == 0
    assert report["run_status"] == "PARTIAL"
