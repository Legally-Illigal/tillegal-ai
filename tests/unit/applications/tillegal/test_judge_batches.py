"""Full source coverage and cross-batch synthesis; no network or database."""

import asyncio
import json
from copy import deepcopy
from dataclasses import asdict

import pytest

from src.applications.tillegal.agents.judge.adapter import restore_judge_carrier
from src.applications.tillegal.agents.judge.agent import JudgeAgent
from src.applications.tillegal.agents.judge.batches import assess_batches
from src.applications.tillegal.agents.judge.context_pack import ContextPacker, PackingConfig, PackingError, digest
from src.applications.tillegal.agents.judge.multiround import adapt_rounds
from src.applications.tillegal.agents.judge.support import canonical_json
from src.applications.tillegal.agents.response.adapter import adapt_judge, collect_limitations, select_context
from src.applications.tillegal.agents.response.agent import FixtureSummaryProvider, SummaryAgent
from src.applications.tillegal.agents.verify.adapter import bind_native
from tests.unit.applications.tillegal.test_judge_context_pack import PROFILE, archive, fake_counter


class Provider:
    mode = "mock"
    model = PROFILE["model"]

    def __init__(self, *, fail_batch=None, all_relevant=False, no_relevant=False, final_bad=False):
        self.requests = []
        self.fail_batch = fail_batch
        self.all_relevant = all_relevant
        self.no_relevant = no_relevant
        self.final_bad = final_bad

    def prepare_request(self, messages):
        from src.applications.tillegal.agents.judge.context_pack import request_for

        return request_for(messages, PROFILE)

    def generate_prepared(self, request):
        self.requests.append(deepcopy(request))
        value = json.loads(request["contents"][0]["parts"][0]["text"])
        final = "batch_reports" in value
        if not final and len(self.requests) == self.fail_batch:
            return "invalid json"
        evidence = value["evidence"] if final or self.all_relevant else value["evidence"][:1]
        ids = [] if self.no_relevant else [e["evidence_id"] for e in evidence]
        if final and self.final_bad:
            ids = ["E:not-in-request"]
        result = {
            "status": "SUFFICIENT" if final and ids else "INSUFFICIENT",
            "issue_checks": [
                {
                    "issue_id": i["issue_id"],
                    "evidence_ids": ids,
                    "coverage": "full" if final and ids else "partial" if ids else "none",
                }
                for i in value["query_plan"]["issues"]
            ],
            "usable_evidence_ids": ids,
            "missing_items": [] if final and ids else ["Synthetic gap, not a legal finding"],
            "next_queries": [],
            "explanation": "Synthetic fixture; no semantic evaluation.",
            "error_code": None,
        }
        props = request["generationConfig"]["responseJsonSchema"]["properties"]
        if "verdict" in props:
            if "resolutions" in props:
                return json.dumps(
                    {
                        "verdict": result,
                        "resolutions": [
                            {"check_id": c["check_id"], "status": "UNRESOLVED", "reason": "fixture"}
                            for c in value["cross_checks"]
                        ],
                    }
                )
            return json.dumps({"verdict": result, "cross_checks": []})
        return json.dumps(result)


def execute(base=None, provider=None, counter=fake_counter):
    base = base or adapt_rounds(archive(size=1800), for_packing=True)
    provider = provider or Provider()
    packer = ContextPacker(counter, profile=PROFILE, config=PackingConfig(), count_method="fake-offline")
    events = []

    async def emit(phase, **values):
        events.append({"phase": phase, **deepcopy(values)})

    carrier = asyncio.run(assess_batches(base, JudgeAgent(provider), packer, emit))
    return carrier, provider, events


def test_full_coverage_source_hashes_and_final_carrier_roundtrip():
    base = adapt_rounds(archive(size=1800), for_packing=True)
    before = canonical_json(asdict(base))
    carrier, provider, events = execute(base)
    m = carrier.adapted.native_context["manifest"]
    assert len(m["batches"]) > 1
    flat = [eid for b in m["batches"] for eid in b["evidence_ids"]]
    assert len(flat) == len(set(flat)) == len(base.evidence_map)
    assert set(flat) == set(base.evidence_map)
    assert before == canonical_json(asdict(base))
    for request in provider.requests:
        assert (len(canonical_json(request)) + 2) // 3 <= 16000 - 512
        value = json.loads(request["contents"][0]["parts"][0]["text"])
        for e in value["evidence"]:
            assert e["content"] == base.evidence_map[e["evidence_id"]]["native"]["content"]
    assert events[-1]["phase"] == "synthesis_finished"
    assert restore_judge_carrier(asdict(carrier)) == carrier


def test_summary_and_verify_bind_final_usable_sources():
    carrier, _, _ = execute()
    value = adapt_judge(carrier)
    selected, _, _ = select_context(value, carrier.adapted.judge_input)
    eid = selected[0]["evidence_id"]
    unit = {
        "text": "Synthetic claim.",
        "issue_ids": [value["query_plan"]["issues"][0]["issue_id"]],
        "evidence_ids": [eid],
        "statement_type": "source_statement",
    }
    summary = SummaryAgent(FixtureSummaryProvider({"units": [unit], "limitations": [], "abstain": False})).summarize(
        value
    )
    assert summary["status"] == "DRAFT_UNVERIFIED", summary
    bind_native(summary, carrier).recheck()
    assert any("batch" in x for x in collect_limitations(value, selected))
    assert {e["evidence_id"] for e in selected} == set(carrier.judge_result["usable_evidence_ids"])


def test_local_failure_records_unassessed_and_no_synthesis():
    provider = Provider(fail_batch=2)
    with pytest.raises(PackingError, match="JUDGE_BATCH_LOCAL_ERROR") as caught:
        execute(provider=provider)
    assert len(provider.requests) == 2
    assert caught.value.diagnostic["unassessed_evidence_ids"]
    assert caught.value.diagnostic["final_verdict_available"] is False


def test_source_backed_synthesis_overflow_never_drops_relevant_sources():
    with pytest.raises(PackingError, match="JUDGE_BATCH_SYNTHESIS"):
        execute(provider=Provider(all_relevant=True))


def test_synthesis_invalid_id_is_rejected():
    with pytest.raises(PackingError, match="INVALID_OUTPUT_REFERENCE"):
        execute(provider=Provider(final_bad=True))


@pytest.mark.parametrize("mutation", ["coverage", "request", "verdict", "status", "round", "source"])
def test_tampering_rejected_even_with_rehashed_manifest(mutation):
    carrier, _, _ = execute()
    raw = asdict(carrier)
    m = raw["adapted"]["native_context"]["manifest"]
    if mutation == "coverage":
        m["batches"][1]["evidence_ids"] = m["batches"][0]["evidence_ids"]
    elif mutation == "request":
        m["batches"][0]["request_digest"] = "0" * 64
    elif mutation == "verdict":
        raw["judge_result"]["explanation"] = "other final verdict"
    elif mutation == "status":
        m["batches"][0]["status"] = "ERROR"
    elif mutation == "round":
        m["round"] = 1
    else:
        next(iter(raw["adapted"]["evidence_map"].values()))["native"]["content"] = "changed"
    m["manifest_digest"] = digest({k: v for k, v in m.items() if k != "manifest_digest"})
    with pytest.raises(ValueError, match="JUDGE_INVALID_NATIVE_CARRIER"):
        restore_judge_carrier(raw)


def test_conflict_group_stays_atomic():
    base = adapt_rounds(archive(size=1000, conflict=True), for_packing=True)
    carrier, _, _ = execute(base)
    for conflict in base.native_context["aggregate"]["diagnostics"]:
        ids = set(conflict["evidence_ids"])
        assert any(ids <= set(b["evidence_ids"]) for b in carrier.adapted.native_context["manifest"]["batches"])


def test_counter_error_and_oversized_unit_fail_closed():
    async def broken(request, *, model):
        raise RuntimeError("must not leak")

    with pytest.raises(PackingError, match="JUDGE_BATCH_COUNTER_ERROR"):
        execute(counter=broken)

    async def huge(request, *, model):
        return 20000

    with pytest.raises(PackingError, match="JUDGE_BATCH_ATOMIC_UNIT_TOO_LARGE"):
        execute(counter=huge)


def test_single_fitting_request_needs_no_second_generation():
    base = adapt_rounds(archive(round_count=1, per_round=2, size=100), for_packing=True)
    carrier, provider, _ = execute(base)
    assert len(provider.requests) == carrier.telemetry["provider_calls"] == 1
    assert restore_judge_carrier(asdict(carrier)) == carrier


def test_orchestrator_three_rounds_never_starves_new_evidence():
    from tests.graph.test_judge_context_pack_workflow import execute as run_graph
    from tests.graph.test_judge_context_pack_workflow import workflow

    configured = workflow(mode="batch")
    delegate = Provider(no_relevant=True)
    configured[4].generate_prepared = delegate.generate_prepared
    output = run_graph(configured)
    assert output.workflow_status == "COMPLETED", output.errors
    assert output.counters.search_rounds_completed == 3
    assert output.summary_telemetry["provider_calls"] == 0
    for event in [e for e in output.events if e["stage"] == "judge" and e["phase"] == "finished"]:
        adapted = event["output"]["adapted"]
        m = adapted["native_context"]["manifest"]
        expected = set(adapted["evidence_map"])
        flat = [eid for b in m["batches"] for eid in b["evidence_ids"]]
        assert len(flat) == len(set(flat)) == len(expected)
        assert set(flat) == expected
    assert len(output.judge_carrier["adapted"]["evidence_map"]) == 30


def test_orchestrator_batch_failure_does_not_reuse_prior_round():
    from tests.graph.test_judge_context_pack_workflow import execute as run_graph
    from tests.graph.test_judge_context_pack_workflow import workflow

    configured = workflow(mode="batch", fail_round=2)
    delegate = Provider(no_relevant=True)
    configured[4].generate_prepared = delegate.generate_prepared
    output = run_graph(configured)
    assert output.workflow_status == "ERROR"
    assert output.errors == ["JUDGE_BATCH_COUNTER_ERROR"]
    assert output.judge_carrier is None and output.summary_output is None
    assert output.counters.search_rounds_completed == 2


def test_empty_archive_does_not_invent_assessment_or_call_model():
    base = adapt_rounds(archive(round_count=1, per_round=0, size=100), for_packing=True)
    carrier, provider, _ = execute(base)
    assert carrier.judge_result["status"] == "INSUFFICIENT"
    assert not provider.requests
    assert restore_judge_carrier(asdict(carrier)) == carrier


def test_batch_limit_never_generates_partial_plan():
    base = adapt_rounds(archive(round_count=1, per_round=10, size=100), for_packing=True)
    provider = Provider()

    async def one_at_a_time(request, *, model):
        value = json.loads(request["contents"][0]["parts"][0]["text"])
        return 1000 if len(value["evidence"]) <= 1 else 20000

    with pytest.raises(PackingError, match="JUDGE_BATCH_PLAN_LIMIT"):
        execute(base, provider, counter=one_at_a_time)
    assert not provider.requests


def test_invalid_token_receipt_is_rejected():
    async def invalid(request, *, model):
        return True

    with pytest.raises(PackingError, match="JUDGE_BATCH_COUNTER_INVALID"):
        execute(counter=invalid)
