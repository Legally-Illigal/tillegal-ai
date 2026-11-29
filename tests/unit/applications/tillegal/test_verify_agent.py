"""Standalone fixture acceptance and CLI integration; no live results claimed."""

import json
import subprocess
import sys
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path

import pytest

from src.applications.tillegal.agents.response.agent import FixtureSummaryProvider, SummaryAgent
from src.applications.tillegal.agents.verify.adapter import restore_carrier
from src.applications.tillegal.agents.verify.agent import VerifyAgent
from src.applications.tillegal.agents.verify.context import ContextBuilder
from src.applications.tillegal.agents.verify.contracts import VerifyError, VerifyLimits
from src.applications.tillegal.agents.verify.semantic import FixtureSemanticVerifier
from tests.unit.applications.tillegal.test_summary_native import output, value
from tests.unit.applications.tillegal.test_verify_native import bundle

ROOT = Path(__file__).resolve().parents[4]


def replies(summary, label="SUPPORTED"):
    result = {}
    for claim in summary["claims"]:
        pairs = []
        for rid in claim["citation_ids"]:
            citation = next(c for c in summary["citations"] if c["citation_id"] == rid)
            a = {
                "label": label,
                "explanation": "Fixture only, not legal evaluation.",
                "quotes": [
                    {
                        "context_id": rid + ":cited:0",
                        "evidence_id": citation["evidence_id"],
                        "quote": citation["content"],
                    }
                ],
                "missing_conditions": [],
            }
            pairs.append({"citation_id": rid, "assessment": a})
        result[claim["claim_id"]] = {"pairs": pairs}
        if len(pairs) > 1:
            result[claim["claim_id"]]["joint"] = {**pairs[0]["assessment"], "label": "SUPPORTED"}
    return result


def test_standalone_supported_unknown_temporal_preserves_original():
    s, c = bundle()
    old_s = deepcopy(s)
    old_c = deepcopy(asdict(c))
    report = VerifyAgent(FixtureSemanticVerifier(replies(s)), mode="fixture").verify(s, c)
    assert report["run_status"] == "COMPLETE" and report["overall_status"] == "UNVERIFIED"
    claim = report["claim_reports"][0]
    assert claim["content_supported"] is True and claim["joint"] is None
    assert claim["pairs"]["R1"]["semantic"]["label"] == "SUPPORTED"
    assert claim["dimensions"]["temporal_validity"]["outcome"] == "UNKNOWN"
    assert report["whole_response_verified"] is False
    assert s == old_s and asdict(c) == old_c


@pytest.mark.parametrize("kind", ["timeout", "badoutput", "no_provider", "budget", "intake"])
def test_failure_is_explicit_no_disappearing_claim(kind):
    s, c = bundle()

    class Failing:
        mode = "fixture"

        def assess(self, *args):
            raise TimeoutError()

    provider = Failing() if kind == "timeout" else FixtureSemanticVerifier(replies(s))
    if kind == "badoutput":
        provider = FixtureSemanticVerifier({"C1": {"pairs": []}})
    if kind == "no_provider":
        provider = None
    if kind == "intake":
        s["display_response"] = "tampered"
    mode = "fixture" if provider else "offline"
    report = VerifyAgent(provider, mode=mode, limits=VerifyLimits(max_calls=0 if kind == "budget" else 10)).verify(s, c)
    if kind == "intake":
        assert report["run_status"] == "ERROR" and report["overall_status"] is None
    else:
        assert report["run_status"] == "PARTIAL" and report["overall_status"] == "UNVERIFIED"
        assert len(report["claim_reports"]) == len(s["claims"]) and report["errors"]


def test_wrong_stored_citation_preserved_without_model():
    s, c = bundle()

    class WrongReader:
        def resolve(self, citations):
            return {r["citation_id"]: {"state": "WRONG_SOURCE"} for r in citations}

    report = VerifyAgent(context_builder=ContextBuilder(WrongReader())).verify(s, c)
    assert report["overall_status"] == "INVALID"
    assert report["claim_reports"][0]["content_supported"] is None


def test_partial_and_contradiction_never_false_verified():
    s, c = bundle()
    partial = VerifyAgent(FixtureSemanticVerifier(replies(s, "PARTIALLY_SUPPORTED")), mode="fixture").verify(s, c)
    assert partial["overall_status"] == "INSUFFICIENT_EVIDENCE"
    contrary = VerifyAgent(FixtureSemanticVerifier(replies(s, "CONTRADICTED")), mode="fixture").verify(s, c)
    assert contrary["claim_reports"][0]["content_supported"] is False
    assert contrary["overall_status"] == "UNVERIFIED"  # legal context closure remains unproven


def test_multiple_citations_complementary_joint():
    v = value()
    o = output(v)
    ids = v["judge_result"]["usable_evidence_ids"]
    assert len(ids) >= 2
    o["units"][0]["evidence_ids"] = ids[:2]
    s = SummaryAgent(FixtureSummaryProvider(o)).summarize(v)
    c = restore_carrier(v["carrier"])
    r = VerifyAgent(FixtureSemanticVerifier(replies(s, "PARTIALLY_SUPPORTED")), mode="fixture").verify(s, c)
    claim = r["claim_reports"][0]
    assert claim["joint"]["label"] == "SUPPORTED" and claim["content_supported"] is True
    assert claim["verification_status"] == "UNVERIFIED"


def test_abstention_and_fixture_live_separation():
    v = value()
    s = SummaryAgent(FixtureSummaryProvider({"units": [], "limitations": ["No evidence"], "abstain": True})).summarize(
        v
    )
    assert VerifyAgent().verify(s, restore_carrier(v["carrier"]))["run_status"] == "SKIPPED"
    with pytest.raises(VerifyError):
        VerifyAgent(FixtureSemanticVerifier({}), mode="live")
    with pytest.raises(VerifyError):
        VerifyAgent(FixtureSemanticVerifier({}), mode="offline")


def test_cli_fixture_and_help(tmp_path):
    s, c = bundle()
    input_file = tmp_path / "input.json"
    responses = tmp_path / "responses.json"
    input_file.write_text(json.dumps({"summary": s, "carrier": asdict(c)}), encoding="utf-8")
    responses.write_text(json.dumps(replies(s)), encoding="utf-8")
    run = subprocess.run(
        [
            sys.executable,
            "-B",
            str(ROOT / "scripts/verify_summary.py"),
            "--input",
            str(input_file),
            "--mode",
            "fixture",
            "--responses",
            str(responses),
            "--out",
            str(tmp_path / "report.json"),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert run.returncode == 0, run.stdout + run.stderr
    report = json.loads((tmp_path / "report.json").read_text(encoding="utf-8"))
    assert report["overall_status"] == "UNVERIFIED"
    for script in ("verify_summary.py", "run_live_query_search_judge.py"):
        help_run = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / script), "--help"],
            cwd=ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        assert help_run.returncode == 0
    assert "--with-verify" in help_run.stdout


def test_opt_in_dispatch_preserves_default(monkeypatch):
    import importlib.util
    from types import SimpleNamespace

    spec = importlib.util.spec_from_file_location(
        "verify_cli_dispatch_test", ROOT / "scripts/run_live_query_search_judge.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    calls = []
    monkeypatch.setitem(
        sys.modules, "verify_pipeline", SimpleNamespace(run_five_agent=lambda args: calls.append(args) or 7)
    )
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "cli",
            "--repo",
            str(ROOT),
            "--env-file",
            str(ROOT / ".env"),
            "--question",
            "test question",
            "--as-of-date",
            "2026-11-29",
            "--out",
            "unused",
            "--with-verify",
        ],
    )
    assert module.main() == 7 and calls[0].with_verify


def test_caller_carrier_telemetry_cannot_supply_trusted_pass_proofs():
    s, c = bundle()
    c.telemetry["proofs"] = {"source_authority": "PASS", "legal_version": "PASS", "temporal_validity": "PASS"}
    report = VerifyAgent(FixtureSemanticVerifier(replies(s)), mode="fixture").verify(s, c)
    assert report["overall_status"] == "UNVERIFIED"
    dimensions = report["claim_reports"][0]["dimensions"]
    assert dimensions["source_authority"]["outcome"] == "UNKNOWN"
    assert dimensions["legal_version"]["outcome"] == "UNKNOWN"


def test_reused_citation_context_manifest_has_explicit_claim_namespace():
    v = value()
    o = output(v)
    o["units"] *= 2
    summary = SummaryAgent(FixtureSummaryProvider(o)).summarize(v)
    report = VerifyAgent(FixtureSemanticVerifier(replies(summary)), mode="fixture").verify(
        summary, restore_carrier(v["carrier"])
    )
    assert {c["claim_id"] for c in report["context_manifest"]} == {"C1", "C2"}
    assert len(report["claim_reports"]) == 2


def test_independently_supporting_redundant_citation_is_not_invalid():
    v = value()
    o = output(v)
    o["units"][0]["evidence_ids"] = v["judge_result"]["usable_evidence_ids"][:2]
    summary = SummaryAgent(FixtureSummaryProvider(o)).summarize(v)
    report = VerifyAgent(FixtureSemanticVerifier(replies(summary)), mode="fixture").verify(
        summary, restore_carrier(v["carrier"])
    )
    pair_reports = list(report["claim_reports"][0]["pairs"].values())
    assert [p["attribution_quality"] for p in pair_reports] == ["SUPPORTING", "REDUNDANT"]
    assert report["overall_status"] == "UNVERIFIED" and all(p["verification_status"] != "INVALID" for p in pair_reports)


def test_standalone_cli_forwards_explicit_audit_flag(monkeypatch, tmp_path):
    import importlib.util

    spec = importlib.util.spec_from_file_location("verify_standalone_cli_test", ROOT / "scripts/verify_summary.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    s, c = bundle()
    input_path = tmp_path / "input.json"
    input_path.write_text(json.dumps({"summary": s, "carrier": asdict(c)}), encoding="utf-8")
    captured = {}

    def create(*args, **kwargs):
        captured.update(kwargs)
        return VerifyAgent(FixtureSemanticVerifier(replies(s)), mode="fixture")

    monkeypatch.setattr(module, "create_live_verify", create)
    assert (
        module.main(
            ["--input", str(input_path), "--mode", "live", "--audit-content", "--out", str(tmp_path / "report.json")]
        )
        == 0
    )
    assert captured["audit_content"] is True


@pytest.mark.parametrize(
    "quote,expected_count", [("Tôi ký hợp đồng lao động 2 năm", 1), ("Invented fact not stated by user", 0)]
)
def test_application_passes_only_grounded_user_facts_conditionally(quote, expected_count):
    from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult, adapt_search
    from src.applications.tillegal.agents.response.adapter import adapt_judge
    from tests.unit.applications.tillegal.test_judge_native import args, response, state

    native_state = state()
    native_state["plan"]["facts"] = [{"text": quote, "source_quote": quote}]
    adapted = adapt_search(native_state, **args())
    carrier = NativeJudgeResult(adapted, response(adapted), {})
    v = adapt_judge(carrier)
    o = output(v)
    o["units"][0]["statement_type"] = "application"
    summary = SummaryAgent(FixtureSummaryProvider(o)).summarize(v)

    class Capture(FixtureSemanticVerifier):
        def assess(self, claim, citations, contexts):
            self.claim = deepcopy(claim)
            return super().assess(claim, citations, contexts)

    verifier = Capture(replies(summary))
    report = VerifyAgent(verifier, mode="fixture").verify(summary, carrier)
    assert len(verifier.claim["supplied_facts"]) == expected_count
    assert all(f["independently_verified"] is False for f in verifier.claim["supplied_facts"])
    assert report["claim_reports"][0]["dimensions"]["applicability"]["outcome"] == "UNKNOWN"
    assert report["overall_status"] == "UNVERIFIED"
