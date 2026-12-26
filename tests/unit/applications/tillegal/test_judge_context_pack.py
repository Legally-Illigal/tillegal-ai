"""Offline contracts: fake counters/providers only; no key, .env, DB or network."""

import asyncio
import json
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256

import pytest

from examples.evidence_multiround_offline import fixture_rounds, native_state, source
from src.applications.tillegal.agents.evidence.accumulator import accumulate_rounds, make_search_round
from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult, restore_judge_carrier
from src.applications.tillegal.agents.judge.agent import (
    FixtureJudgeProvider,
    JudgeAgent,
    build_judge_messages,
    judge_messages,
)
from src.applications.tillegal.agents.judge.context_pack import (
    ContextPacker,
    PackingConfig,
    PackingError,
    digest,
    project_context,
    request_for,
    selection_units,
)
from src.applications.tillegal.agents.judge.multiround import adapt_rounds
from src.applications.tillegal.agents.judge.schemas import JudgeError, validate_output
from src.applications.tillegal.agents.judge.support import canonical_json
from src.applications.tillegal.agents.response.adapter import adapt_judge
from src.applications.tillegal.agents.response.agent import FixtureSummaryProvider, SummaryAgent
from src.applications.tillegal.agents.verify.adapter import bind_native

PROFILE = {"model": "gemini-3.5-flash-lite", "max_output_tokens": 4096}


async def fake_counter(request, *, model):
    return max(1, (len(canonical_json(request)) + 2) // 3)


def archive(round_count=3, per_round=10, size=1500, conflict=False, unknown=False):
    plan, options, _ = fixture_rounds()
    options = options.model_copy(update={"top_k": 10})
    rounds = []
    for index in range(round_count):
        p = deepcopy(plan)
        p["subqueries"][0]["text"] += " " + str(index)
        if unknown:
            p["search_objectives"] = []
        evidence = []
        for n in range(per_round):
            number = index * per_round + n + 1
            text = f"Synthetic source {number}. " + ("Điều kiện và ngoại lệ tổng hợp. " * size)[:size]
            e = source(number, rank=n + 1).model_copy(
                update={
                    "content": text,
                    "content_sha256": sha256(text.encode()).hexdigest(),
                }
            )
            # Same chunk + another snapshot; never collapse by identical text.
            if conflict and index > 0 and n == 0:
                e = e.model_copy(
                    update={
                        "retrieval_chunk_id": source(1).retrieval_chunk_id,
                        "source_snapshot_id": "different-snapshot",
                    }
                )
            evidence.append(e)
        state = native_state(p, options, evidence, response_number=100 + index)
        rounds.append(
            make_search_round(
                state, round_id=f"round-{index + 1}", round_index=index, request_id="pack-test", options=options
            )
        )
    return accumulate_rounds(rounds, request_id="pack-test", canonical_plan=plan, options=options)


def pack(base, config=None, counter=fake_counter):
    return asyncio.run(
        ContextPacker(counter, profile=PROFILE, config=config, count_method="deterministic-fake-test-only").pack(base)
    )


def verdict(value, full=True):
    ids = [e["evidence_id"] for e in value["evidence"]]
    blocked = value.get("context", {}).get("packing_scope", {}).get("blocked_full_issue_ids", [])
    checks = [
        {
            "issue_id": i["issue_id"],
            "evidence_ids": ids,
            "coverage": "full" if full and i["issue_id"] not in blocked else "partial",
        }
        for i in value["query_plan"]["issues"]
    ]
    sufficient = all(c["coverage"] == "full" for c in checks)
    return {
        "status": "SUFFICIENT" if sufficient else "INSUFFICIENT",
        "issue_checks": checks,
        "usable_evidence_ids": ids,
        "missing_items": [] if sufficient else ["Synthetic scope gap"],
        "next_queries": [],
        "explanation": "Synthetic replay only, no legal assessment.",
        "error_code": None,
    }


def test_archive_sources_partition_stability_budget_roundtrip_and_old_carrier():
    original = archive()
    before = original.model_dump(mode="json")
    base = adapt_rounds(original, for_packing=True)
    packed, request = pack(base)
    again, again_request = pack(base)
    assert asdict(packed) == asdict(again) and request == again_request
    assert original.model_dump(mode="json") == before
    assert packed.evidence_map == base.evidence_map
    assert packed.native_context["aggregate"] == before
    m = packed.native_context["manifest"]
    selected = set(m["selected_evidence_ids"])
    omitted = {o["evidence_id"] for o in m["omitted_evidence_ids"]}
    assert selected and omitted and not selected & omitted
    assert selected | omitted == set(base.evidence_map)
    assert all(x["evidence_ids"] for x in m["issue_selected"])
    for e in packed.judge_input["evidence"]:
        assert e["content"] == base.evidence_map[e["evidence_id"]]["native"]["content"]
    assert asyncio.run(fake_counter(request, model=PROFILE["model"])) == m["actual_input_tokens"]
    assert m["actual_input_tokens"] <= 16000 - 512
    assert len(canonical_json(judge_messages(packed.judge_input))) < len(
        canonical_json(build_judge_messages(base.judge_input))
    )
    carrier = NativeJudgeResult(packed, verdict(packed.judge_input), {})
    assert restore_judge_carrier(asdict(carrier)) == carrier
    small = adapt_rounds(archive(1, 2))
    old = NativeJudgeResult(small, verdict(small.judge_input), {})
    assert restore_judge_carrier(asdict(old)) == old


@pytest.mark.parametrize("mutation", ["selected", "omitted", "content", "payload", "request", "archive", "tokens"])
def test_tampered_manifest_source_and_digest_rejected(mutation):
    packed, _ = pack(adapt_rounds(archive(), for_packing=True))
    raw = asdict(NativeJudgeResult(packed, verdict(packed.judge_input), {}))
    m = raw["adapted"]["native_context"]["manifest"]
    if mutation == "selected":
        m["selected_evidence_ids"].append(m["omitted_evidence_ids"][0]["evidence_id"])
    elif mutation == "omitted":
        m["omitted_evidence_ids"].pop()
    elif mutation == "content":
        raw["adapted"]["judge_input"]["evidence"][0]["content"] += "changed"
    elif mutation == "archive":
        raw["adapted"]["native_context"]["aggregate"]["evidence_store"].clear()
    elif mutation == "tokens":
        m["actual_input_tokens"] = 1
    else:
        m[mutation + "_digest"] = "0" * 64
    with pytest.raises(JudgeError):
        restore_judge_carrier(raw)


def test_omitted_output_rejected_and_summary_verify_bind_selected_sources():
    packed, _ = pack(adapt_rounds(archive(), for_packing=True))
    output = verdict(packed.judge_input)
    omitted = packed.native_context["manifest"]["omitted_evidence_ids"][0]["evidence_id"]
    bad = deepcopy(output)
    bad["usable_evidence_ids"].append(omitted)
    with pytest.raises(JudgeError, match="INVALID_OUTPUT_REFERENCE"):
        validate_output(bad, packed.judge_input)
    carrier = NativeJudgeResult(packed, output, {})
    iid = next(iter(packed.issue_map))
    eid = output["usable_evidence_ids"][0]
    response = {
        "units": [
            {
                "text": "Synthetic claim.",
                "issue_ids": [iid],
                "evidence_ids": [eid],
                "statement_type": "source_statement",
            }
        ],
        "limitations": [],
        "abstain": False,
    }
    summary = SummaryAgent(FixtureSummaryProvider(response)).summarize(adapt_judge(carrier))
    assert summary["status"] == "DRAFT_UNVERIFIED"
    assert any("Judge chỉ đánh giá" in t for t in summary["limitations"])
    bound = bind_native(summary, carrier)
    bound.recheck()
    assert bound.carrier()["adapted"]["native_context"]["manifest"] == packed.native_context["manifest"]
    response["units"][0]["evidence_ids"] = [omitted]
    bad_summary = SummaryAgent(FixtureSummaryProvider(response)).summarize(adapt_judge(carrier))
    assert bad_summary["status"] == "ABSTAINED_UNVERIFIED"


def test_conflicts_atomic_fit_omitted_and_unknown_scope():
    base = adapt_rounds(archive(2, 4, conflict=True), for_packing=True)
    units = selection_units(base)
    conflict = base.native_context["aggregate"]["diagnostics"][0]["evidence_ids"]
    assert any(set(unit) == set(conflict) for unit in units)
    with pytest.raises(PackingError, match="JUDGE_PACK_CONFLICT_SPLIT"):
        project_context(base, [conflict[0]])
    selected = [eid for unit in units for eid in unit]
    value, scope = project_context(base, selected)
    assert scope["conflicts"][0]["status"] == "KEPT"
    assert validate_output(verdict(value), value)["status"] == "SUFFICIENT"
    kept = [eid for eid in selected if eid not in conflict]
    value, scope = project_context(base, kept)
    assert scope["conflicts"][0]["status"] == "OMITTED_UNRESOLVED"
    bad = verdict(value)
    for check in bad["issue_checks"]:
        check["coverage"] = "full"
    bad.update(status="SUFFICIENT", missing_items=[])
    with pytest.raises(JudgeError, match="JUDGE_PACK_SCOPE_VIOLATION"):
        validate_output(bad, value)
    unknown = adapt_rounds(archive(2, 4, conflict=True, unknown=True), for_packing=True)
    conflict_ids = unknown.native_context["aggregate"]["diagnostics"][0]["evidence_ids"]
    v, s = project_context(unknown, [eid for eid in unknown.evidence_map if eid not in conflict_ids])
    assert not s["conflicts"][0]["issue_ids"]
    assert set(s["blocked_full_issue_ids"]) == set(unknown.issue_map)
    packed, _ = pack(base)
    assert set(conflict) <= set(packed.native_context["manifest"]["selected_evidence_ids"])


def test_same_text_different_versions_never_deduped_by_packer():
    plan, options, rounds = fixture_rounds()
    identical = source(1).model_copy(update={"source_snapshot_id": "different-snapshot"})
    rounds[1] = make_search_round(
        native_state(rounds[1].native_state["plan"], options, [identical], response_number=101),
        round_id="round-2",
        round_index=1,
        request_id=rounds[0].request_id,
        options=options,
    )
    a = accumulate_rounds(rounds, request_id=rounds[0].request_id, canonical_plan=plan, options=options)
    base = adapt_rounds(a, for_packing=True)
    assert len(base.evidence_map) == 2
    assert len({e["native"]["content"] for e in base.evidence_map.values()}) == 1
    p, _ = pack(base)
    assert len(p.judge_input["evidence"]) == 2


def test_budget_omits_whole_late_conflict_group():
    plan, options, rounds = fixture_rounds()
    options = options.model_copy(update={"top_k": 10})
    # Two conflicting snapshots, ranked last behind independently usable sources.
    first = source(1, rank=4)
    second = first.model_copy(update={"source_snapshot_id": "another-snapshot", "rank": 4})
    states = [
        native_state(plan, options, [source(2), source(3, rank=2), source(4, rank=3), first]),
        native_state(
            rounds[1].native_state["plan"],
            options,
            [source(5), source(6, rank=2), source(7, rank=3), second],
            response_number=102,
        ),
    ]
    rebuilt = [
        make_search_round(s, round_id=f"round-{i + 1}", round_index=i, request_id=rounds[0].request_id, options=options)
        for i, s in enumerate(states)
    ]
    base = adapt_rounds(
        accumulate_rounds(rebuilt, request_id=rounds[0].request_id, canonical_plan=plan, options=options),
        for_packing=True,
    )

    async def counter(request, *, model):
        value = json.loads(request["contents"][0]["parts"][0]["text"])
        return 1000 + 2000 * len(value["evidence"])

    p, _ = pack(base, config=PackingConfig(max_input_tokens=8000, reserve_tokens=0), counter=counter)
    conflicts = p.native_context["manifest"]["conflicts"]
    assert len(conflicts) == 1 and conflicts[0]["status"] == "OMITTED_UNRESOLVED"
    assert not set(conflicts[0]["evidence_ids"]) & set(p.native_context["manifest"]["selected_evidence_ids"])
    assert p.judge_input["context"]["packing_scope"]["blocked_full_issue_ids"]


def test_omission_limitations_cannot_be_removed_at_verify_intake():
    from src.applications.tillegal.agents.response.renderer import render_display_response
    from src.applications.tillegal.agents.verify.contracts import VerifyError

    p, _ = pack(adapt_rounds(archive(), for_packing=True))
    carrier = NativeJudgeResult(p, verdict(p.judge_input), {})
    summary = SummaryAgent(
        FixtureSummaryProvider(
            {
                "units": [],
                "limitations": ["Synthetic abstention"],
                "abstain": True,
            }
        )
    ).summarize(adapt_judge(carrier))
    bind_native(summary, carrier)
    summary["limitations"] = [x for x in summary["limitations"] if "Judge chỉ đánh giá" not in x]
    summary["display_response"] = render_display_response(summary)
    with pytest.raises(VerifyError):
        bind_native(summary, carrier)


def test_verify_report_binding_changes_when_manifest_or_draft_changes():
    from src.applications.tillegal.agents.verify.agent import VerifyAgent
    from src.applications.tillegal.agents.verify.integration import check_report

    p, _ = pack(adapt_rounds(archive(), for_packing=True))
    carrier = NativeJudgeResult(p, verdict(p.judge_input), {})
    summary = SummaryAgent(
        FixtureSummaryProvider(
            {
                "units": [],
                "limitations": ["Synthetic abstention"],
                "abstain": True,
            }
        )
    ).summarize(adapt_judge(carrier))
    report = VerifyAgent().verify(summary, carrier)
    assert report["run_status"] == "SKIPPED"
    assert check_report(summary, asdict(carrier), report) == report["binding"]
    changed = deepcopy(report)
    changed["binding"]["carrier_sha256"] = "0" * 64
    with pytest.raises(ValueError):
        check_report(summary, asdict(carrier), changed)
    bad_carrier = asdict(carrier)
    bad_carrier["adapted"]["native_context"]["manifest"]["actual_input_tokens"] += 1
    with pytest.raises(ValueError):
        check_report(summary, bad_carrier, report)
    summary["draft_version"] += 1
    with pytest.raises(ValueError):
        check_report(summary, asdict(carrier), report)


def test_scope_violation_is_error_with_explicit_policy_outcome():
    base = adapt_rounds(archive(2, 4, conflict=True), for_packing=True)
    conflicts = base.native_context["aggregate"]["diagnostics"][0]["evidence_ids"]
    value, scope = project_context(base, [eid for eid in base.evidence_map if eid not in conflicts])
    bad = verdict(value)
    for c in bad["issue_checks"]:
        c["coverage"] = "full"
    bad.update(status="SUFFICIENT", missing_items=[])
    telemetry = {}
    output = JudgeAgent(FixtureJudgeProvider(bad)).evaluate(value, telemetry=telemetry)
    assert output["error_code"] == "JUDGE_PACK_SCOPE_VIOLATION"
    assert telemetry["policy_outcome"] == "REJECTED_MODEL_SCOPE_VERDICT;NO_LABEL_REPAIR"


def test_round_robin_two_separate_issue_queues_and_stable_ties():
    base = adapt_rounds(archive(1, 10), for_packing=True)
    # Pure-policy unit fixture: split associations, retain original archive for other tests.
    ids = list(base.evidence_map)
    issues = list(base.issue_map)
    for index, eid in enumerate(ids):
        for o in base.evidence_map[eid]["occurrences"]:
            o["issue_ids"] = [issues[index % 2]]
            o["rank"] = 1
    units = selection_units(base)
    a, b = units[:2]
    assert a != b
    assert (
        base.evidence_map[a[0]]["occurrences"][0]["issue_ids"] != base.evidence_map[b[0]]["occurrences"][0]["issue_ids"]
    )
    assert units == selection_units(deepcopy(base))


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("error", "JUDGE_PACK_COUNTER_ERROR"),
        ("invalid", "JUDGE_PACK_COUNTER_INVALID"),
        ("timeout", "JUDGE_PACK_COUNTER_TIMEOUT"),
        ("exhausted", "JUDGE_PACK_COUNT_BUDGET_EXHAUSTED"),
        ("system", "JUDGE_PACK_SYSTEM_SCOPE_TOO_LARGE"),
        ("unit", "JUDGE_PACK_ATOMIC_UNIT_TOO_LARGE"),
    ],
)
def test_counter_errors_limits_and_oversize_fail_closed(mode, expected):
    base = adapt_rounds(archive(1, 10), for_packing=True)

    async def counter(request, *, model):
        if mode == "error":
            raise RuntimeError("private detail must not leak")
        if mode == "invalid":
            return True
        if mode == "timeout":
            await asyncio.sleep(10)
        value = json.loads(request["contents"][0]["parts"][0]["text"])
        if mode == "system":
            return 20000
        if mode == "unit":
            return 20000 if value["evidence"] else 100
        return await fake_counter(request, model=model)

    config = PackingConfig(
        max_input_tokens=6000,
        reserve_tokens=0,
        max_counts=2 if mode == "exhausted" else 12,
        timeout_seconds=0.01 if mode == "timeout" else 30,
    )
    with pytest.raises(PackingError, match=expected):
        pack(base, config=config, counter=counter)


def test_oversize_system_bytes_does_not_increase_limit(monkeypatch):
    from src.applications.tillegal.agents.judge import agent

    monkeypatch.setattr(agent, "SYSTEM_PROMPT", "x" * 100001)
    with pytest.raises(PackingError, match="JUDGE_PACK_SYSTEM_SCOPE_TOO_LARGE"):
        pack(adapt_rounds(archive(1, 1), for_packing=True))


def test_oversize_schema_bytes_returns_system_scope_error(monkeypatch):
    from src.applications.tillegal.agents.judge import agent

    monkeypatch.setattr(agent, "OUTPUT_SCHEMA", {"type": "object", "description": "x" * 100001})
    with pytest.raises(PackingError, match="JUDGE_PACK_SYSTEM_SCOPE_TOO_LARGE"):
        pack(adapt_rounds(archive(1, 1), for_packing=True))


def test_actual_oversized_source_is_not_truncated():
    base = adapt_rounds(archive(1, 1, size=99000), for_packing=True)
    before = canonical_json(asdict(base))
    with pytest.raises(PackingError, match="JUDGE_PACK_ATOMIC_UNIT_TOO_LARGE"):
        pack(base)
    assert canonical_json(asdict(base)) == before


def test_all_omissions_are_not_automatically_insufficient():
    packed, _ = pack(adapt_rounds(archive(), for_packing=True))
    assert packed.native_context["manifest"]["omitted_evidence_ids"]
    assert validate_output(verdict(packed.judge_input), packed.judge_input)["status"] == "SUFFICIENT"


def test_restore_never_calls_counter(monkeypatch):
    p, _ = pack(adapt_rounds(archive(1, 3), for_packing=True))
    monkeypatch.setattr(ContextPacker, "pack", lambda *args: pytest.fail("restore called packing/API"))
    restore_judge_carrier(asdict(NativeJudgeResult(p, verdict(p.judge_input), {})))


def test_provider_generation_receives_exact_counted_request():
    base = adapt_rounds(archive(1, 3), for_packing=True)
    packed, request = pack(base)

    class Provider:
        mode = "mock"

        def prepare_request(self, messages):
            return request_for(messages, PROFILE)

        def generate_prepared(self, body):
            assert digest(body) == packed.native_context["manifest"]["request_digest"]
            assert body == request
            return json.dumps(verdict(packed.judge_input))

    result = JudgeAgent(Provider()).evaluate(packed.judge_input, prepared_request=request)
    assert result["status"] == "SUFFICIENT"
    wrong = deepcopy(request)
    wrong["generationConfig"]["maxOutputTokens"] -= 1
    assert (
        JudgeAgent(Provider()).evaluate(packed.judge_input, prepared_request=wrong)["error_code"]
        == "JUDGE_PACK_GENERATION_REQUEST_MISMATCH"
    )
