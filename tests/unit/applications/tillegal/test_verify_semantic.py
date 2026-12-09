"""Semantic wire/span guards and budgeted transport; all HTTP mocked."""

import asyncio
import json
from decimal import Decimal
from hashlib import sha256

import httpx
import pytest
from pydantic import SecretStr

from src.applications.tillegal.agents.verify.contracts import ContextBlock, VerifyError
from src.applications.tillegal.agents.verify.semantic import WireQuote, guard_reply, resolve_quote
from src.framework.llm.providers.gemini_adapter import GeminiProviderError
from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget


def context(text="A phải nộp trong 30 ngày.", cid="ctx", eid="E1", rid="R1"):
    return ContextBlock(
        context_id=cid,
        evidence_id=eid,
        original_citation_ids=(rid,),
        source_document_id=None,
        text=text,
        sha256=sha256(text.encode()).hexdigest(),
        representation="retrieval_chunk_content",
    )


def reply(text="A phải nộp trong 30 ngày.", label="SUPPORTED"):
    return {
        "pairs": [
            {
                "citation_id": "R1",
                "assessment": {
                    "quotes": [{"context_id": "ctx", "evidence_id": "E1", "quote": text}],
                    "slot_analysis": {
                        "subject_authority": "MATCH",
                        "numeric_temporal": "MATCH",
                        "negation_modality": "MATCH",
                        "conditions_exceptions": "COMPLETE",
                        "context_closure": "SELF_CONTAINED",
                    },
                    "missing_conditions": [],
                    "explanation": "Test",
                    "label": label,
                },
            }
        ]
    }


@pytest.mark.parametrize(
    "source,quote,resolution",
    [
        ("Điều 1. Người nộp.", "Người nộp", "RESOLVED"),
        ("ắ", "a\u0306\u0301", "NOT_FOUND"),
        ("A\r\nB", "A\nB", "NOT_FOUND"),
        ("A. A.", "A.", "AMBIGUOUS"),
        ("  A  ", " A ", "RESOLVED"),
        ("A nộp. B nhận.", "nộp. B", "RESOLVED"),
        ("A.", "A!", "NOT_FOUND"),
        ("aaaa", "aa", "AMBIGUOUS"),
        ("A.", "fabrication", "NOT_FOUND"),
    ],
)
def test_spans(source, quote, resolution):
    c = context(source)
    q = resolve_quote(WireQuote(context_id="ctx", evidence_id="E1", quote=quote), (c,), "R1")
    assert q.resolution == resolution
    if resolution == "RESOLVED":
        assert source[q.start : q.end] == quote


def test_wrong_context_and_single_derived_joint():
    q = resolve_quote(WireQuote(context_id="foreign", evidence_id="E1", quote="A"), (context(),), "R1")
    assert q.resolution == "WRONG_CONTEXT"
    pairs, joint = guard_reply(reply(), [{"citation_id": "R1"}], (context(),))
    assert joint is pairs["R1"]


@pytest.mark.parametrize(
    "change", ["extra", "joint", "foreign", "missing", "duplicate", "label", "emptyquotes", "fake", "offset", "proof"]
)
def test_reject_bad_wire(change):
    r = reply()
    a = r["pairs"][0]["assessment"]
    if change == "extra":
        r["extra"] = True
    if change == "joint":
        r["joint"] = a
    if change == "foreign":
        r["pairs"][0]["citation_id"] = "R2"
    if change == "missing":
        r["pairs"] = []
    if change == "duplicate":
        r["pairs"] *= 2
    if change == "label":
        a["label"] = "VERIFIED"
    if change == "emptyquotes":
        a["quotes"] = []
    if change == "fake":
        a["quotes"][0]["quote"] = "60 ngày"
    if change == "offset":
        a["quotes"][0]["start"] = 0
    if change == "proof":
        a["PASS"] = True
    with pytest.raises(VerifyError):
        guard_reply(r, [{"citation_id": "R1"}], (context(),))


def test_joint_partial_and_quote_ownership():
    r = reply(label="PARTIALLY_SUPPORTED")
    a = json.loads(json.dumps(r["pairs"][0]["assessment"]))
    a["quotes"][0].update(context_id="ctx2", evidence_id="E2", quote="B được miễn phí.")
    r["pairs"].append({"citation_id": "R2", "assessment": a})
    r["joint"] = {**a, "label": "SUPPORTED"}
    cs = (context(), context("B được miễn phí.", "ctx2", "E2", "R2"))
    pairs, joint = guard_reply(r, [{"citation_id": "R1"}, {"citation_id": "R2"}], cs)
    assert joint.label == "SUPPORTED" and pairs["R1"].label == "PARTIALLY_SUPPORTED"
    r["pairs"][0]["assessment"]["quotes"] = a["quotes"]
    with pytest.raises(VerifyError):
        guard_reply(r, [{"citation_id": "R1"}, {"citation_id": "R2"}], cs)


def test_budget_durable_boundaries(tmp_path):
    b = GenerationBudget(tmp_path / "ledger.json", max_attempts=1, max_usd=Decimal(".50"))
    assert b.reserve("gemini-3.6-flash", "verify", 4000, 2048) == 1
    # Persisted reservation remains charged after a process restart or failure.
    with pytest.raises(GeminiProviderError):
        GenerationBudget(b.path, max_attempts=1).reserve("gemini-3.6-flash", "verify", 4000, 2048)
    assert b.entries()[0]["state"] == "RESERVED_BEFORE_POST"
    b2 = GenerationBudget(tmp_path / "cheap.json", max_usd=Decimal(".001"))
    with pytest.raises(GeminiProviderError):
        b2.reserve("gemini-3.6-flash", "verify", 4000, 2048)


@pytest.mark.parametrize("http_status,too_big", [(200, False), (503, False), (200, True)])
def test_production_transport_transient_retry_and_telemetry(monkeypatch, tmp_path, http_status, too_big):
    from src.framework.llm.providers import gemini_budgeted as module

    requests = []
    real_client = httpx.AsyncClient

    def handler(request):
        requests.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"supportedGenerationMethods": ["generateContent", "countTokens"]})
        if request.url.path.endswith(":countTokens"):
            return httpx.Response(200, json={"totalTokens": 9000 if too_big else 100})
        assert len(GenerationBudget(tmp_path / "ledger.json").entries()) == 1
        return httpx.Response(
            http_status,
            json={
                "modelVersion": "gemini-3.6-flash",
                "usageMetadata": {"promptTokenCount": 100, "candidatesTokenCount": 10, "totalTokenCount": 110},
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "{}"}]}}],
            },
        )

    monkeypatch.setattr(
        module.httpx, "AsyncClient", lambda **kwargs: real_client(transport=httpx.MockTransport(handler))
    )
    budget = GenerationBudget(tmp_path / "ledger.json")
    completion = BudgetedGeminiCompletion(SecretStr("test-secret-not-saved"), budget)

    async def invoke():
        return await completion(model="gemini-3.6-flash", system="system", user="user", schema={"type": "object"})

    if http_status != 200 or too_big:
        with pytest.raises(GeminiProviderError):
            asyncio.run(invoke())
    else:
        result = asyncio.run(invoke())
        assert result == "{}" and result.metadata["usage"]["promptTokenCount"] == 100
    generations = [x for x in requests if x.url.path.endswith(":generateContent")]
    # Transient HTTP 503 is retried (2 extra attempts) before failing; other paths POST once.
    expected_posts = 0 if too_big else (3 if http_status != 200 else 1)
    assert len(generations) == expected_posts
    if budget.path.exists():
        assert "test-secret-not-saved" not in budget.path.read_text()


def test_legacy_schema_wire_projection_preserves_local_contract():
    from copy import deepcopy

    from src.applications.tillegal.agents.judge.schemas import OUTPUT_SCHEMA
    from src.framework.llm.providers.gemini_budgeted import provider_schema

    before = deepcopy(OUTPUT_SCHEMA)
    wire = provider_schema(OUTPUT_SCHEMA)
    assert wire["properties"]["status"]["type"] == "string"
    assert "maxItems" not in wire["properties"]["issue_checks"]
    assert OUTPUT_SCHEMA == before and OUTPUT_SCHEMA["properties"]["issue_checks"]["maxItems"] == 64


def test_live_projection_keeps_audit_metadata_out_of_model_prompt():
    from src.applications.tillegal.agents.verify.semantic import GeminiSemanticVerifier

    captured = {}

    async def complete(**kwargs):
        captured.update(json.loads(kwargs["user"]))
        return json.dumps(reply())

    c = context().model_copy(update={"source_metadata_json": json.dumps({"irrelevant_crawler_blob": "x" * 20000})})
    verifier = GeminiSemanticVerifier(complete)
    verifier.assess(
        {"claim_id": "C1", "text": "A phải nộp trong 30 ngày."}, [{"citation_id": "R1", "evidence_id": "E1"}], (c,)
    )
    assert "source_metadata_json" not in captured["contexts"][0]
    assert "irrelevant_crawler_blob" not in json.dumps(captured)
    assert c.source_metadata_json and captured["contexts"][0]["text"] == c.text


def test_v2_schema_evidence_first_field_order_and_prompt_version():
    from src.applications.tillegal.agents.verify.semantic import PROMPT_VERSION, output_schema

    assert PROMPT_VERSION == "verify-semantic-v2"
    schema = output_schema([{"citation_id": "R1"}, {"citation_id": "R2"}])
    expected_order = ["quotes", "slot_analysis", "missing_conditions", "explanation", "label"]
    pair_assessment = schema["properties"]["pairs"]["items"]["properties"]["assessment"]
    joint_assessment = schema["properties"]["joint"]
    assert list(pair_assessment["properties"].keys()) == expected_order
    assert pair_assessment["required"] == expected_order
    assert list(joint_assessment["properties"].keys()) == expected_order
    assert joint_assessment["required"] == expected_order


@pytest.mark.parametrize(
    "field,bad_value",
    [
        ("subject_authority", "UNKNOWN"),
        ("numeric_temporal", "PARTIAL"),
        ("negation_modality", "INVALID"),
        ("conditions_exceptions", "MISMATCH"),
        ("context_closure", "OPEN"),
    ],
)
def test_v2_slot_analysis_enum_validation_rejects_invalid_values(field, bad_value):
    r = reply()
    r["pairs"][0]["assessment"]["slot_analysis"][field] = bad_value
    with pytest.raises(VerifyError) as exc_info:
        guard_reply(r, [{"citation_id": "R1"}], (context(),))
    assert exc_info.value.code == "VERIFY_INVALID_SEMANTIC_OUTPUT"


@pytest.mark.parametrize(
    "source,quote,expected_code",
    [
        ("A phải nộp trong 30 ngày.", "không tồn tại", "VERIFY_QUOTE_NOT_FOUND"),
        ("A nộp. A nộp.", "A nộp.", "VERIFY_QUOTE_AMBIGUOUS"),
    ],
)
def test_v2_guard_reply_preserves_quote_error_codes(source, quote, expected_code):
    r = reply(text=quote)
    with pytest.raises(VerifyError) as exc_info:
        guard_reply(r, [{"citation_id": "R1"}], (context(source),))
    assert exc_info.value.code == expected_code


def test_v2_guard_reply_wrong_context_and_persists_slot_analysis():
    r = reply()
    pairs, joint = guard_reply(r, [{"citation_id": "R1"}], (context(),))
    assert pairs["R1"].slot_analysis is not None
    assert pairs["R1"].slot_analysis.context_closure == "SELF_CONTAINED"
    assert joint.slot_analysis == pairs["R1"].slot_analysis

    r_wrong = reply()
    r_wrong["pairs"][0]["assessment"]["quotes"][0]["context_id"] = "other_ctx"
    with pytest.raises(VerifyError) as exc_info:
        guard_reply(r_wrong, [{"citation_id": "R1"}], (context(),))
    assert exc_info.value.code == "VERIFY_QUOTE_WRONG_CONTEXT"
