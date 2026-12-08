"""Temporal policy, exact binding and real Verify; synthetic offline evidence only."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import UTC, date, datetime, timedelta

import pytest

from examples.orchestrator_verify_offline import FixtureVerifier, fixture_verified_workflow
from examples.verify_temporal_offline import FixtureTemporalResolver, fixture_input
from src.applications.tillegal.agents.verify.adapter import restore_carrier
from src.applications.tillegal.agents.verify.integration import check_report, display_report
from src.applications.tillegal.agents.verify.temporal import assess_bound, assess_temporal, compare_metadata
from src.applications.tillegal.agents.verify.temporal_report import TemporalAccumulatedVerifyAgent, TemporalVerifyAgent
from tests.graph.test_multi_round_workflow import run


@pytest.fixture(scope="module")
def native():
    return asyncio.run(fixture_input())


@pytest.mark.parametrize(
    "day,expected",
    [
        (1, "BEFORE"),
        (2, "WITHIN_REPORTED_INTERVAL"),
        (3, "WITHIN_REPORTED_INTERVAL"),
        (4, "AFTER"),
        (5, "AFTER"),
    ],
)
def test_metadata_boundaries_include_start_and_exclude_end(day, expected):
    result, _ = compare_metadata({"effective_from": "2026-01-02", "effective_to": "2026-01-04"}, date(2026, 1, day))
    assert result == expected


@pytest.mark.parametrize(
    "metadata,expected",
    [
        ({}, "UNKNOWN"),
        ({"issued_on": "2020-01-01"}, "UNKNOWN"),
        ({"effective_from": "2020-01-01"}, "UNKNOWN"),
        ({"effective_from": "bad"}, "CONFLICT"),
        ({"effective_from": "2027-01-01", "effective_to": "2020-01-01"}, "CONFLICT"),
        (
            {
                "effective_from": "2020-01-01",
                "effective_to": "2021-01-01",
                "effect_status_reported": "IN_FORCE",
                "source_metadata": {"effect_status_as_of_date": "2026-01-01"},
            },
            "CONFLICT",
        ),
        ({"effect_status_reported": "EXPIRED"}, "UNKNOWN"),
    ],
)
def test_missing_or_conflicting_metadata(metadata, expected):
    assert compare_metadata(metadata, date(2026, 1, 1))[0] == expected


@pytest.mark.parametrize("outside", [False, True])
def test_trusted_pass_fail_through_real_verify(native, outside):
    summary, raw = native
    resolver = FixtureTemporalResolver(outside=outside)
    report = TemporalVerifyAgent(FixtureVerifier(), mode="fixture", temporal_resolver=resolver).verify(
        summary, restore_carrier(raw)
    )
    # Resolver retains its independently constructed immutable evidence snapshot.
    # Never create the trusted replay dependency from fields of the submitted report.
    check_report(summary, raw, report, temporal_resolver=resolver)
    assert {a["temporal_validity"]["outcome"] for a in report["temporal_assessments"]} == {
        "FAIL" if outside else "PASS"
    }
    assert all(c["dimensions"]["legal_version"]["outcome"] == "UNKNOWN" for c in report["claim_reports"])
    assert report["overall_status"] == ("INVALID" if outside else "UNVERIFIED")
    with pytest.raises(ValueError, match="TRUST_MISMATCH"):
        check_report(summary, raw, report)  # Report cannot authenticate itself.


@pytest.mark.parametrize("field", ["request_id", "as_of_date", "snapshot_id", "document_id", "content_sha256"])
def test_foreign_proof_rejected(native, field):
    summary, raw = native
    target = assess_bound(summary, raw)[0].target

    class Wrong(FixtureTemporalResolver):
        def resolve(self, t):
            proof = super().resolve(t)
            value = date(2000, 1, 1) if field == "as_of_date" else "foreign"
            return proof.model_copy(update={"target": t.model_copy(update={field: value})})

    with pytest.raises(ValueError, match="TARGET_MISMATCH"):
        assess_temporal(target, {}, resolver=Wrong())


@pytest.mark.parametrize("case", ["stale", "future", "timeline", "no_snapshot"])
def test_proof_freshness_and_scope(native, case):
    summary, raw = native
    target = assess_bound(summary, raw)[0].target
    if case == "no_snapshot":
        target = target.model_copy(update={"snapshot_id": None})
    now = datetime.now(UTC)

    class Modified(FixtureTemporalResolver):
        def resolve(self, t):
            p = super().resolve(t)
            if case == "stale":
                return p.model_copy(
                    update={"observed_at": now - timedelta(days=2), "expires_at": now - timedelta(days=1)}
                )
            if case == "future":
                return p.model_copy(update={"observed_at": now + timedelta(minutes=1)})
            if case == "timeline":
                return p.model_copy(update={"confirmed_through": t.as_of_date - timedelta(days=1)})
            return p

    if case in {"stale", "future"}:
        with pytest.raises(ValueError):
            assess_temporal(target, {}, resolver=Modified(), now=now)
    else:
        assert (
            assess_temporal(target, {}, resolver=Modified(), now=now + timedelta(seconds=2)).temporal_validity.outcome
            == "UNKNOWN"
        )


@pytest.mark.parametrize("field", ["outcome", "reason", "metadata", "proof", "binding", "claim"])
def test_tampered_metadata_report_rejected(native, field):
    summary, raw = native
    report = TemporalVerifyAgent(FixtureVerifier(), mode="fixture").verify(summary, restore_carrier(raw))
    if field == "outcome":
        report["temporal_assessments"][0]["temporal_validity"]["outcome"] = "PASS"
    elif field == "reason":
        report["temporal_assessments"][0]["diagnostics"] = ["forged"]
    elif field == "metadata":
        report["temporal_assessments"][0]["metadata"]["effective_from"] = "2000-01-01"
    elif field == "proof":
        report["temporal_assessments"][0]["proof"] = {"proof_id": "model-invented"}
    elif field == "binding":
        report["binding"]["temporal_assessments_sha256"] = "0" * 64
    else:
        report["claim_reports"][0]["dimensions"]["temporal_validity"]["outcome"] = "PASS"
    with pytest.raises(ValueError):
        check_report(summary, raw, report)


def test_metadata_comparison_does_not_upgrade_legal_verdict(native):
    summary, raw = native
    target = assess_bound(summary, raw)[0].target
    result = assess_temporal(target, {"effective_from": "2020-01-01", "effective_to": "2099-01-01"})
    assert result.metadata_comparison == "WITHIN_REPORTED_INTERVAL"
    assert result.temporal_validity.outcome == "UNKNOWN"


def test_no_mutation_and_concurrent_reports(native):
    summary, raw = native
    before = deepcopy((summary, raw))
    agent = TemporalVerifyAgent(FixtureVerifier(), mode="fixture")
    with ThreadPoolExecutor(max_workers=2) as pool:
        reports = list(pool.map(lambda _: agent.verify(summary, restore_carrier(raw)), range(2)))
    assert before == (summary, raw)
    for report in reports:
        check_report(summary, raw, report)
    assert reports[0]["execution"]["verification_id"] != reports[1]["execution"]["verification_id"]


@pytest.mark.parametrize("expanded", [False, True])
def test_temporal_agent_through_production_graph(expanded):
    cls = TemporalAccumulatedVerifyAgent if expanded else TemporalVerifyAgent
    output = run(fixture_verified_workflow(verify_agent=cls(FixtureVerifier(), mode="fixture")))
    report = output.verification_report
    assert report["schema_version"] == "verify-temporal-v1"
    assert all(a["temporal_validity"]["outcome"] == "UNKNOWN" for a in report["temporal_assessments"])
    assert all(c["content_supported"] is True for c in report["claim_reports"])
    assert "chưa có chứng cứ" in display_report(report)
    check_report(output.summary_output, output.judge_carrier, report)


def test_null_temporal_tl1705_fixture():
    import json
    from hashlib import sha256
    from pathlib import Path

    from examples.orchestrator_multiround_offline import FixtureJudge, FixtureSummary

    fixture = json.loads(
        (Path(__file__).parents[1] / "fixtures/verify_temporal_tl1705.json").read_text(encoding="utf-8")
    )

    class Summary(FixtureSummary):
        def generate(self, messages):
            value = json.loads(messages[-1]["content"])
            result = json.loads(super().generate(messages))
            evidence = {e["evidence_id"]: e for e in value["evidence"]}
            for unit in result["units"]:
                unit["text"] = evidence[unit["evidence_ids"][0]]["content"]
            return json.dumps(result)

    workflow, question, retrieval, *_ = fixture_verified_workflow(
        judge=FixtureJudge(1),
        summary_provider=Summary(),
        verify_agent=TemporalVerifyAgent(FixtureVerifier(), mode="fixture"),
    )
    original = retrieval.search

    async def replay(request):
        response = await original(request)
        items = []
        from uuid import UUID

        for i, content in enumerate(fixture["passages"]):
            e = response.evidence[0]
            items.append(
                e.model_copy(
                    update={
                        "content": content,
                        "retrieval_chunk_id": UUID(int=901 + i),
                        "rank": i + 1,
                        "content_sha256": sha256(content.encode()).hexdigest(),
                        **{
                            k: None
                            for k in (
                                "issued_on",
                                "effective_from",
                                "effective_to",
                                "effect_status_reported",
                                "source_snapshot_id",
                            )
                        },
                        "source_metadata": {},
                    }
                )
            )
        return response.model_copy(update={"evidence": tuple(items)})

    retrieval.search = replay
    from src.framework.runtime.execution_context import ExecutionContext

    output = asyncio.run(workflow.execute(question, ExecutionContext(run_id="tl1705", request_id="tl1705")))
    report = output.verification_report
    assert len(report["claim_reports"]) == 2
    assert {c["original_text"] for c in report["claim_reports"]} == set(fixture["passages"])
    assert all(c["content_supported"] is True for c in report["claim_reports"])
    assert all(
        a["metadata_comparison"] == "UNKNOWN"
        and a["temporal_validity"]["outcome"] == "UNKNOWN"
        and a["target"]["snapshot_id"] is None
        for a in report["temporal_assessments"]
    )


def test_partial_scope_and_invalid_proof_schema(native):
    from src.applications.tillegal.agents.verify.temporal import TemporalProof

    target = assess_bound(*native)[0].target
    p = FixtureTemporalResolver().resolve(target).model_dump(mode="json")
    p["scope"] = "WHOLE_DOCUMENT_PARTIAL_AMENDMENT"
    with pytest.raises(ValueError):
        TemporalProof.model_validate_json(__import__("json").dumps(p))


def test_temporal_cli_requires_verify_before_io(tmp_path):
    from scripts.run_multiround import main

    with pytest.raises(SystemExit) as exc:
        main(["--check-temporal", "--output-root", str(tmp_path)])
    assert exc.value.code == 2
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("expanded", [False, True])
def test_temporal_cli_artifacts_and_display(tmp_path, capsys, expanded):
    import json

    from scripts.run_multiround import main

    args = ["--with-verify", "--repair-mode", "--check-temporal", "--output-root", str(tmp_path)]
    if expanded:
        args.append("--expand-verify-context")
    assert main(args) == 0
    raw = json.loads(next(tmp_path.glob("*/output.json")).read_text(encoding="utf-8"))
    assert raw["verification_report"]["schema_version"] == "verify-temporal-v1"
    readable = capsys.readouterr().out
    assert "Chưa đủ dữ liệu xác nhận hiệu lực" in readable
    assert raw["verification_report"]["binding"]["as_of_date"] in readable
    assert all(
        a["temporal_validity"]["outcome"] == "UNKNOWN" for a in raw["verification_report"]["temporal_assessments"]
    )
    assert "temporal_assessments" in next(tmp_path.glob("*/verify/report.json")).read_text(encoding="utf-8")


def test_conflicting_metadata_cannot_pass_even_with_proof(native):
    target = assess_bound(*native)[0].target
    value = assess_temporal(
        target, {"effective_from": "2030-01-01", "effective_to": "2020-01-01"}, resolver=FixtureTemporalResolver()
    )
    assert value.temporal_validity.outcome == "UNKNOWN"
    assert value.temporal_validity.reason_codes == ("TEMPORAL_METADATA_CONFLICT",)


def test_raw_model_proof_is_not_resolver_output(native):
    target = assess_bound(*native)[0].target

    class Raw:
        def resolve(self, target):
            return {"proof_id": "invented"}

    with pytest.raises(ValueError, match="RESOLVER_CONTRACT"):
        assess_temporal(target, {}, resolver=Raw())


def test_temporal_json_summary_compatibility(native):
    import json

    summary, raw = native
    report = TemporalVerifyAgent(FixtureVerifier(), mode="fixture").verify(json.dumps(summary), restore_carrier(raw))
    check_report(summary, raw, report)


def test_current_expired_status_does_not_disprove_historical_interval():
    result, diagnostics = compare_metadata(
        {"effective_from": "2020-01-01", "effective_to": "2021-01-01", "effect_status_reported": "EXPIRED"},
        date(2020, 6, 1),
    )
    assert result == "WITHIN_REPORTED_INTERVAL"
    assert "REPORTED_STATUS_NOT_HISTORICAL_TIMELINE" in diagnostics


def test_source_snapshot_conflict_never_passes(native):
    target = assess_bound(*native)[0].target
    result = assess_temporal(
        target, {"source_metadata": {"source_snapshot_id": "foreign"}}, resolver=FixtureTemporalResolver()
    )
    assert result.temporal_validity.outcome == "UNKNOWN"
    assert "SOURCE_SNAPSHOT_CONFLICT" in result.diagnostics


def test_temporal_report_payload_limit(native):
    summary, raw = native
    report = TemporalVerifyAgent(FixtureVerifier(), mode="fixture").verify(summary, restore_carrier(raw))
    report["unexpected_padding"] = "x" * 4000001
    with pytest.raises(ValueError, match="SIZE_LIMIT"):
        check_report(summary, raw, report)


@pytest.mark.parametrize("field", ["issuer", "proof_id", "evidence_sha256", "effective_from"])
def test_proof_report_tamper_rejected_against_independent_resolver(native, field):
    summary, raw = native
    resolver = FixtureTemporalResolver()
    report = TemporalVerifyAgent(FixtureVerifier(), mode="fixture", temporal_resolver=resolver).verify(
        summary, restore_carrier(raw)
    )
    proof = report["temporal_assessments"][0]["proof"]
    proof[field] = "2001-01-01" if field == "effective_from" else "forged"
    with pytest.raises(ValueError):
        check_report(summary, raw, report, temporal_resolver=resolver)


def test_two_request_graphs_do_not_mix_temporal_bindings():
    from src.framework.runtime.execution_context import ExecutionContext

    async def execute():
        agent = TemporalVerifyAgent(FixtureVerifier(), mode="fixture")

        async def one(name):
            workflow, question, *_ = fixture_verified_workflow(verify_agent=agent)
            return await workflow.execute(question, ExecutionContext(run_id=name, request_id=name))

        return await asyncio.gather(one("temporal-A"), one("temporal-B"))

    first, second = asyncio.run(execute())
    for output in (first, second):
        assert {a["target"]["request_id"] for a in output.verification_report["temporal_assessments"]} == {
            output.request_id
        }
        check_report(output.summary_output, output.judge_carrier, output.verification_report)
    assert first.verification_report["binding"] != second.verification_report["binding"]


def test_expanded_and_citation_only_share_temporal_policy(native):
    summary, raw = native
    resolver = FixtureTemporalResolver()
    plain = TemporalVerifyAgent(FixtureVerifier(), mode="fixture", temporal_resolver=resolver).verify(
        summary, restore_carrier(raw)
    )
    expanded = TemporalAccumulatedVerifyAgent(FixtureVerifier(), mode="fixture", temporal_resolver=resolver).verify(
        summary, restore_carrier(raw)
    )
    assert plain["temporal_assessments"] == expanded["temporal_assessments"]
    assert plain["claim_reports"] == expanded["claim_reports"]
    check_report(summary, raw, expanded, temporal_resolver=resolver)
