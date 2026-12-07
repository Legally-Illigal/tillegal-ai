"""Cross-batch rule/exception contracts with synthetic, nonlegal providers."""

import asyncio
import json
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256

import pytest

from examples.evidence_multiround_offline import fixture_rounds, native_state, source
from src.applications.tillegal.agents.evidence.accumulator import accumulate_rounds, make_search_round
from src.applications.tillegal.agents.judge.adapter import restore_judge_carrier
from src.applications.tillegal.agents.judge.agent import JudgeAgent
from src.applications.tillegal.agents.judge.context_pack import ContextPacker, PackingError, digest
from src.applications.tillegal.agents.judge.evidence_relations import relations
from src.applications.tillegal.agents.judge.multiround import adapt_rounds
from src.applications.tillegal.agents.judge.related_batches import RelationConfig, assess_batches
from src.applications.tillegal.agents.judge.support import canonical_json
from src.applications.tillegal.agents.response.adapter import adapt_judge
from src.applications.tillegal.agents.response.agent import FixtureSummaryProvider, SummaryAgent
from src.applications.tillegal.agents.verify.adapter import bind_native
from tests.unit.applications.tillegal.test_judge_context_pack import PROFILE


def base_sources(count=3, linked=True, different_snapshot=False):
    plan, options, _ = fixture_rounds()
    items = []
    for i in range(count):
        item = source(i + 1, rank=i + 1)
        content = [
            "Synthetic rule: action permitted.",
            "Synthetic exception: action prohibited if X.",
            "Synthetic condition: X means event Y.",
        ][i % 3]
        update = {"content": content, "content_sha256": sha256(content.encode()).hexdigest()}
        if linked:
            update.update(
                source_document_id=source(1).source_document_id,
                document_structure_id=source(1).document_structure_id,
                source_snapshot_id="different" if different_snapshot and i else "snapshot-one",
                node_id="stored-article-one",
            )
        items.append(item.model_copy(update=update))
    state = native_state(plan, options, items)
    round_ = make_search_round(state, round_id="round-1", round_index=0, request_id="related-test", options=options)
    aggregate = accumulate_rounds([round_], request_id="related-test", canonical_plan=plan, options=options)
    return adapt_rounds(aggregate, for_packing=True)


class Model:
    model = PROFILE["model"]
    mode = "mock"

    def __init__(self, *, unresolved=False, unsafe_final=False, request_external=False, invalid_target=False):
        self.requests = []
        self.unresolved = unresolved
        self.unsafe_final = unsafe_final
        self.request_external = request_external
        self.invalid_target = invalid_target

    def generate_prepared(self, request):
        self.requests.append(deepcopy(request))
        p = json.loads(request["contents"][0]["parts"][0]["text"])
        ids = [e["evidence_id"] for e in p["evidence"]]
        final = "batch_reports" in p
        pending = p.get("pending_checks", [])
        full = final and (not pending or self.unsafe_final)
        verdict = {
            "status": "SUFFICIENT" if full else "INSUFFICIENT",
            "issue_checks": [
                {
                    "issue_id": i["issue_id"],
                    "coverage": "full" if full else "partial" if ids else "none",
                    "evidence_ids": ids,
                }
                for i in p["query_plan"]["issues"]
            ],
            "usable_evidence_ids": ids,
            "missing_items": [] if full else ["Synthetic cross-source gap"],
            "next_queries": [],
            "explanation": "Synthetic fixture only.",
            "error_code": None,
        }
        if final:
            return json.dumps(verdict)
        if "cross_checks" in p:
            return json.dumps(
                {
                    "verdict": verdict,
                    "resolutions": [
                        {
                            "check_id": c["check_id"],
                            "status": "UNRESOLVED" if self.unresolved else "RESOLVED",
                            "reason": "Synthetic rule and exception considered together",
                        }
                        for c in p["cross_checks"]
                    ],
                }
            )
        checks = []
        if self.request_external:
            outside = [e["evidence_id"] for e in p["related_evidence_catalog"] if e["evidence_id"] not in ids]
            if outside and ids:
                checks.append(
                    {
                        "issue_id": p["query_plan"]["issues"][0]["issue_id"],
                        "source_evidence_ids": ids[:1],
                        "target_evidence_ids": ["E:invented"] if self.invalid_target else outside[:1],
                        "unresolved_reference": None,
                        "reason": "Need the other source",
                    }
                )
        return json.dumps({"verdict": verdict, "cross_checks": checks})


def run(base=None, *, model=None, config=None, local_max=1):
    base = base or base_sources()
    model = model or Model()
    events = []

    async def counter(body, *, model):
        p = json.loads(body["contents"][0]["parts"][0]["text"])
        if "batch_reports" in p or "cross_checks" in p:
            return 7000
        return 2000 + len(p["evidence"]) * 1000 if len(p["evidence"]) <= local_max else 20000

    async def emit(phase, **fields):
        events.append({"phase": phase, **deepcopy(fields)})

    carrier = asyncio.run(
        assess_batches(base, JudgeAgent(model), ContextPacker(counter, profile=PROFILE), emit, relation_config=config)
    )
    return carrier, model, events


def test_split_rule_exception_are_reread_together_before_final():
    base = base_sources(count=2)
    before = canonical_json(asdict(base))
    carrier, model, events = run(base, config=RelationConfig(max_overlap_tokens=0))
    m = carrier.adapted.native_context["manifest"]
    assert len(m["batches"]) == 2 and m["cross_records"]
    assert all(set(c["evidence_ids"]) == set(base.evidence_map) for c in m["cross_records"])
    cross_payload = next(
        json.loads(r["contents"][0]["parts"][0]["text"])
        for r in model.requests
        if "cross_checks" in json.loads(r["contents"][0]["parts"][0]["text"])
    )
    assert any("exception" in e["content"] for e in cross_payload["evidence"])
    assert any("rule" in e["content"] for e in cross_payload["evidence"])
    assert carrier.judge_result["status"] == "SUFFICIENT"
    assert before == canonical_json(asdict(base))
    assert restore_judge_carrier(asdict(carrier)) == carrier
    assert any(e["phase"] == "cross_finished" for e in events)


def test_overlap_allowed_but_unique_archive_coverage_preserved():
    base = base_sources(count=3)
    carrier, _, _ = run(base, local_max=2)
    batches = carrier.adapted.native_context["manifest"]["batches"]
    flat = [eid for b in batches for eid in b["evidence_ids"]]
    assert len(flat) > len(set(flat)) == len(base.evidence_map)
    assert all(set(b["primary_ids"]) <= set(b["evidence_ids"]) for b in batches)
    assert restore_judge_carrier(asdict(carrier)) == carrier


def test_small_structural_group_stays_together():
    carrier, model, _ = run(base_sources(count=2), local_max=2)
    assert len(carrier.adapted.native_context["manifest"]["batches"]) == 1
    assert len(model.requests) == 1


def test_unknown_snapshot_is_not_structural_link():
    assert not relations(base_sources(count=2, different_snapshot=True))


def test_model_can_request_unlinked_existing_source():
    carrier, _, _ = run(base_sources(count=2, linked=False), model=Model(request_external=True))
    assert carrier.adapted.native_context["manifest"]["cross_records"]


def test_model_cannot_invent_target_id():
    with pytest.raises(PackingError, match="CROSS_REFERENCE_INVALID"):
        run(base_sources(count=2, linked=False), model=Model(request_external=True, invalid_target=True))


@pytest.mark.parametrize(
    "model,config",
    [
        (Model(unresolved=True, unsafe_final=True), RelationConfig(max_overlap_tokens=0)),
        (Model(unsafe_final=True), RelationConfig(max_overlap_tokens=0, max_cross_requests=0)),
    ],
)
def test_unresolved_or_budget_exhausted_checks_block_full(model, config):
    with pytest.raises(PackingError, match="UNRESOLVED_CROSS_CHECK"):
        run(base_sources(count=2), model=model, config=config)


def test_pending_checks_survive_summary_and_verify_binding():
    carrier, _, _ = run(
        base_sources(count=2), model=Model(unresolved=True), config=RelationConfig(max_overlap_tokens=0)
    )
    assert carrier.judge_result["status"] == "INSUFFICIENT"
    value = adapt_judge(carrier)
    eid = carrier.judge_result["usable_evidence_ids"][0]
    unit = {
        "text": "Synthetic statement only.",
        "issue_ids": [value["query_plan"]["issues"][0]["issue_id"]],
        "evidence_ids": [eid],
        "statement_type": "source_statement",
    }
    summary = SummaryAgent(FixtureSummaryProvider({"units": [unit], "limitations": [], "abstain": False})).summarize(
        value
    )
    assert summary["status"] == "DRAFT_UNVERIFIED", summary
    assert any("đối chiếu" in s for s in summary["limitations"])
    bind_native(summary, carrier).recheck()


@pytest.mark.parametrize("change", ["relation", "cross_source", "resolution", "coverage", "overlap"])
def test_rehashed_tampering_rejected(change):
    carrier, _, _ = run(base_sources(count=2), config=RelationConfig(max_overlap_tokens=0))
    raw = asdict(carrier)
    m = raw["adapted"]["native_context"]["manifest"]
    if change == "relation":
        m["relations"] = []
    elif change == "cross_source":
        m["cross_records"][0]["evidence_ids"] = []
    elif change == "resolution":
        m["cross_records"][0]["resolution"]["check_id"] = "other"
    elif change == "coverage":
        m["batches"][0]["primary_ids"] = []
    else:
        m["batches"][0]["evidence_ids"].append("E:invented")
    m["manifest_digest"] = digest({k: v for k, v in m.items() if k != "manifest_digest"})
    with pytest.raises(ValueError, match="JUDGE_INVALID_NATIVE_CARRIER"):
        restore_judge_carrier(raw)


def test_explicit_parser_context_link_is_reused_without_same_node():
    base = base_sources(count=2)
    entries = list(base.evidence_map.values())
    left, right = entries[0]["native"], entries[1]["native"]
    # This unit test inspects only the pure relation policy; native integration
    # cases above construct and restore full valid archives.
    left["node_id"], right["node_id"] = "node-a", "node-b"
    left["block_id"], right["block_id"] = "block-a", "block-b"
    right["chunk_metadata"] = {"context_block_ids": ["block-a"]}
    edges = relations(base)
    assert len(edges) == 1 and edges[0]["reason"] == "EXPLICIT_CONTEXT_BLOCK_LINK"
    right["chunk_metadata"] = {}
    assert not relations(base)


def test_raw_reference_missing_from_archive_blocks_full():
    class MissingReference(Model):
        def generate_prepared(self, request):
            reply = json.loads(super().generate_prepared(request))
            payload = json.loads(request["contents"][0]["parts"][0]["text"])
            if "cross_checks" in reply and payload["evidence"]:
                reply["cross_checks"] = [
                    {
                        "issue_id": payload["query_plan"]["issues"][0]["issue_id"],
                        "source_evidence_ids": [payload["evidence"][0]["evidence_id"]],
                        "target_evidence_ids": [],
                        "unresolved_reference": "Synthetic missing exception provision",
                        "reason": "Referenced source not resolved in archive",
                    }
                ]
            return json.dumps(reply)

    with pytest.raises(PackingError, match="UNRESOLVED_CROSS_CHECK"):
        run(base_sources(count=2, linked=False), model=MissingReference(unsafe_final=True))


def test_compact_synthesis_omits_raw_sources_preserves_binding_and_cross_reports():
    base = base_sources(count=3)
    carrier, model, _ = run(base, config=RelationConfig(max_overlap_tokens=0))
    payload = next(
        json.loads(r["contents"][0]["parts"][0]["text"])
        for r in model.requests
        if "batch_reports" in json.loads(r["contents"][0]["parts"][0]["text"])
    )
    assert payload["batch_reports"] and payload["cross_reports"]
    assert all(set(e) == {"evidence_id"} for e in payload["evidence"])
    assert all(set(c) == {"check_id", "result", "resolution"} for c in payload["cross_reports"])
    wire = canonical_json(payload)
    for entry in base.evidence_map.values():
        assert entry["native"]["content"].encode() not in wire
    assert carrier.adapted.evidence_map == base.evidence_map
    assert restore_judge_carrier(asdict(carrier)) == carrier


def test_synthesis_size_does_not_grow_with_raw_source_length():
    from src.applications.tillegal.agents.judge.related_batches import final_request

    base = base_sources(count=3, linked=False)
    carrier, _, _ = run(base)
    manifest = carrier.adapted.native_context["manifest"]
    args = (manifest["batches"], manifest["cross_checks"], manifest["cross_records"], manifest["relations"], PROFILE)
    _, before = final_request(base, *args)
    enlarged = deepcopy(base)
    # Only exercise the pure wire codec, not native archive restoration.
    for entry in enlarged.evidence_map.values():
        entry["native"]["content"] += " Large raw source passage." * 10000
    _, after = final_request(enlarged, *args)
    assert canonical_json(before) == canonical_json(after)


def test_compact_synthesis_cannot_assign_source_to_unassessed_issue():
    from src.applications.tillegal.agents.judge.related_batches import validate_final

    base = base_sources(count=2, linked=False)
    carrier, _, _ = run(base)
    value = deepcopy(base.judge_input)
    issue = carrier.judge_result["issue_checks"][0]["issue_id"]
    value["context"]["synthesis_issue_evidence"] = {issue: []}
    with pytest.raises(PackingError, match="SYNTHESIS_REFERENCE_INVALID"):
        validate_final(carrier.judge_result, value, [], [])
