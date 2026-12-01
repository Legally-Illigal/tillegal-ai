"""Shared DB regression coverage: metadata is never trusted legal proof."""

from datetime import date
from pathlib import Path

import httpx
import pytest

from src.applications.tillegal.agents.verify.temporal import assess_reported_status, citation_validity
from src.core.config import OrchestratorSettings
from src.integrations.database.repositories.rpc import classify_read_error
from src.integrations.database.repositories.verify_read_repository import REVIEWED_BM25_COMPATIBILITY_SHA256

DAY = date(2026, 12, 1)


@pytest.mark.parametrize(
    "native,expected",
    [
        ({"effect_status_reported": "Còn hiệu lực", "effective_from": "2020-01-01"}, "ACTIVE"),
        ({"effective_from": "2027-01-01"}, "NOT_YET_EFFECTIVE"),
        ({"effective_from": "2020-01-01", "effective_to": "2025-12-31"}, "EXPIRED"),
        ({"effect_status_reported": "Hết hiệu lực toàn bộ"}, "EXPIRED"),
        ({"effect_status_reported": "Hết hiệu lực một phần"}, "PARTIALLY_EXPIRED"),
        ({"effect_status_reported": "Còn hiệu lực", "effective_from": "2027-01-01"}, "CONFLICT"),
        ({"effective_from": "bad"}, "CONFLICT"),
        ({}, "UNKNOWN"),
    ],
)
def test_reported_status(native, expected):
    r = assess_reported_status(native, DAY, observed_on=DAY)
    assert r["status_at_requested_date"] == expected
    assert r["independently_verified"] is False


def test_no_historical_expiry_inference():
    r = assess_reported_status({"effect_status_reported": "Hết hiệu lực toàn bộ"}, date(2020, 1, 1), observed_on=DAY)
    assert r["status_at_requested_date"] == "UNKNOWN"
    assert "NO_HISTORICAL_STATUS_TIMELINE" in r["reason_codes"]


def test_missing_provenance_and_semantics_do_not_upgrade_api():
    assert (
        citation_validity({"overall_status": "UNVERIFIED", "claim_reports": [{"content_supported": True}]}, "R1")
        == "unknown"
    )
    assert (
        citation_validity(
            {
                "temporal_assessments": [
                    {"target": {"citation_id": "R1"}, "proof": None, "temporal_validity": {"outcome": "PASS"}}
                ]
            },
            "R1",
        )
        == "unknown"
    )


def test_deadline_hierarchy_and_timeout_classification():
    p = OrchestratorSettings()
    assert (
        5
        == p.retrieval_connect_timeout_seconds
        < p.retrieval_read_timeout_seconds
        < p.retrieval_timeout_seconds
        < p.search_timeout_seconds
        < p.timeout_seconds
    )
    assert classify_read_error(httpx.ReadTimeout("secret"))["category"] == "TIMEOUT"
    with pytest.raises(ValueError):
        OrchestratorSettings(retrieval_read_timeout_seconds=60)


def test_rpc_review_is_pinned_not_blanket_trust():
    assert REVIEWED_BM25_COMPATIBILITY_SHA256 == "6166638d86e2eb48871889791cd4e3597d523d16b74b50250399032df3848b11"
    assert REVIEWED_BM25_COMPATIBILITY_SHA256 != "unreviewed-drift"


def test_sql_candidate_cap_regression_fixture():
    # Isolated deterministic ranking/eligibility fixture, no DB writes.
    # Unchanged score order; 100 ineligible leaders hide a valid candidate.
    ranked = [{"id": i, "eligible": i == 100} for i in range(101)]
    deployed = [r for r in ranked[:100] if r["eligible"]][:5]
    eligibility_first = [r for r in ranked if r["eligible"]][:5]
    assert deployed == [] and [r["id"] for r in eligibility_first] == [100]
    text = Path("src/integrations/database/supabase/migrations/20261123230000_optimize_bm25_retrieval.sql").read_text()
    assert text.index("scored_candidates") < text.index("WHERE src.usage_policy")


def test_deployed_and_proposed_sql_on_isolated_sqlite_fixture():
    """Exercise SQL CTE semantics locally; PostgreSQL deployment is intentionally not performed."""
    import math
    import re
    import sqlite3

    deployed = Path(
        "src/integrations/database/supabase/migrations/20261123230000_optimize_bm25_retrieval.sql"
    ).read_text(encoding="utf-8")
    review = {"prosrc": re.search(r"AS\s+\$function\$(.*?)\$function\$", deployed, re.S).group(1)}
    proposed = Path("docs/shared-supabase-integration/PROPOSED_BM25_ELIGIBILITY_FIRST.sql").read_text(encoding="utf-8")
    proposed_body = re.search(r"AS\s+\$\$(.*?)\$\$", proposed, re.S).group(1)
    db = sqlite3.connect(":memory:")
    db.create_function("ln", 1, math.log)
    db.create_function("GREATEST", -1, max)
    db.create_function("LEAST", -1, min)
    db.executescript("""
      CREATE TABLE sparse_indexes(id TEXT,index_name TEXT,status TEXT,
        document_count INTEGER,k1 REAL,b REAL,average_document_length REAL);
      CREATE TABLE sparse_postings(sparse_index_id TEXT,sparse_chunk_document_id TEXT,term TEXT,term_frequency INTEGER);
      CREATE TABLE sparse_chunk_documents(id TEXT,retrieval_chunk_id TEXT,
        sparse_index_id TEXT,token_count INTEGER,status TEXT);
      CREATE TABLE retrieval_chunks(id TEXT,source_document_id TEXT);
      CREATE TABLE source_documents(id TEXT,usage_policy TEXT,effective_from TEXT,effective_to TEXT);
      INSERT INTO sparse_indexes VALUES('i','idx','READY',101,1.2,.75,10);
    """)
    for i in range(101):
        key = str(i)
        db.execute("INSERT INTO sparse_postings VALUES(?,?,?,?)", ("i", key, "match", 100 if i < 100 else 1))
        db.execute("INSERT INTO sparse_chunk_documents VALUES(?,?,?,?,?)", (key, key, "i", 10, "INDEXED"))
        db.execute("INSERT INTO retrieval_chunks VALUES(?,?)", (key, key))
        db.execute(
            "INSERT INTO source_documents VALUES(?,?,?,?)",
            (key, "EXPERIMENTAL_ONLY", "2020-01-01", "2025-01-01" if i < 100 else None),
        )

    def execute(body):
        body = re.sub(
            r"query_terms AS \(.*?\),\s*(?=(?:term_frequencies|matched_postings))",
            "query_terms AS (SELECT 'match' AS term), ",
            body,
            flags=re.S,
        )
        body = body.replace("public.", "").replace("::DOUBLE PRECISION", "")
        body = body.replace("= ANY(p_usage_policies)", "= 'EXPERIMENTAL_ONLY'")
        body = (
            body.replace("p_sparse_index_name", "'idx'").replace("p_top_k", "5").replace("p_as_of_date", "'2026-12-01'")
        )
        return db.execute(body).fetchall()

    assert execute(review["prosrc"]) == []
    assert execute(proposed_body)[0][0] == "100"
    db.close()


@pytest.mark.parametrize(
    "question,historical,keep",
    [
        ("Quy định về thuế là gì?", False, False),
        ("Văn bản thuế đã hết hiệu lực chưa?", False, True),
        ("Trích dẫn: thuế", False, True),
        ("Quy định về thuế là gì?", True, True),
    ],
)
def test_expired_eligibility_respects_query_intent(monkeypatch, question, historical, keep):
    import asyncio
    from datetime import UTC, datetime
    from uuid import UUID

    import src.applications.tillegal.agents.search.agent as search_module
    from src.applications.tillegal.agents.query.agent import understand
    from src.applications.tillegal.agents.search.agent import SearchOptions
    from src.applications.tillegal.retrieval.contracts import RetrievalResponse
    from tests.unit.applications.tillegal.retrieval.test_contracts import evidence

    monkeypatch.setattr(search_module, "utc_now", lambda: datetime(2026, 11, 10, tzinfo=UTC))

    class Reads:
        async def search(self, request):
            return RetrievalResponse(
                **request.model_dump(),
                query_used=request.query,
                selected_index_name="fixture",
                request_id=UUID(int=9),
                index=None,
                status="OK",
                evidence=(evidence(effect_status_reported="Hết hiệu lực toàn bộ"),),
                retrieved_at=datetime(2026, 11, 10, tzinfo=UTC),
            )

    options = SearchOptions(
        mode="bm25",
        top_k=5,
        as_of_date=date(2020, 1, 1) if historical else date(2026, 11, 10),
        allowed_usage_policies=("EXPERIMENTAL_ONLY",),
    )
    result = asyncio.run(search_module.search(understand(question), Reads(), options))
    assert bool(result["evidence"]) is keep
    if not keep:
        assert "REPORTED_EXPIRED_EXCLUDED_CURRENT_ADVICE" in result["warnings"]


@pytest.mark.parametrize(
    "variant,allowed", [("legacy", True), ("reviewed", True), ("drift", False), ("definer", False), ("volatile", False)]
)
def test_actual_rpc_audit_rejects_unreviewed_definitions(monkeypatch, variant, allowed):
    import hashlib

    from pydantic import SecretStr

    import src.integrations.database.repositories.verify_read_repository as repository

    expected = {name: hashlib.sha256(name.encode()).hexdigest() for name in repository.APPROVED_RETRIEVAL_DEFINITIONS}
    monkeypatch.setattr(repository, "APPROVED_RETRIEVAL_DEFINITIONS", expected)
    monkeypatch.setattr(repository, "REVIEWED_BM25_COMPATIBILITY_SHA256", hashlib.sha256(b"reviewed").hexdigest())
    rows = [{"proname": name, "provolatile": "s", "prosecdef": False, "definition": name} for name in expected]
    bm25 = next(r for r in rows if r["proname"] == "search_sparse_legal_chunks")
    if variant in {"reviewed", "drift"}:
        bm25["definition"] = variant
    if variant == "definer":
        bm25["prosecdef"] = True
    if variant == "volatile":
        bm25["provolatile"] = "v"

    class Connection:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

        def execute(self, *args):
            return self

        def fetchone(self):
            return {"transaction_read_only": "on"}

        def fetchall(self):
            return rows

    monkeypatch.setattr(repository.psycopg, "connect", lambda *args, **kwargs: Connection())
    if allowed:
        assert repository.audit_retrieval_functions(SecretStr("offline"))["rollback"]
    else:
        with pytest.raises(repository.VerifyError, match="VERIFY_RPC_REVIEW_REQUIRED"):
            repository.audit_retrieval_functions(SecretStr("offline"))


def test_saved_case3_judge_budget_no_content_loss():
    import hashlib
    import json

    from src.applications.tillegal.agents.judge.agent import judge_messages

    fixture = Path(__file__).parents[1] / "fixtures/shared_supabase/judge_case3.json"
    measured = json.loads(fixture.read_text(encoding="utf-8"))
    value = measured["judge_input"]
    raw = judge_messages(value)[1]["content"]
    assert json.loads(raw) == value
    assert hashlib.sha256(raw.encode("utf-8")).hexdigest() == measured["serialized_input_sha256"]
    assert measured["whole_request_tokens"] == 8203
    assert 8000 < measured["whole_request_tokens"] < OrchestratorSettings().judge_input_token_limit
    with pytest.raises(ValueError):
        OrchestratorSettings(judge_input_token_limit=16001)


def test_budgeted_provider_accepts_only_bounded_input_options(tmp_path):
    from pydantic import SecretStr

    from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget

    budget = GenerationBudget(tmp_path / "ledger.json")
    assert BudgetedGeminiCompletion(SecretStr("offline"), budget, max_input_tokens=10240).max_input_tokens == 10240
    with pytest.raises(ValueError):
        BudgetedGeminiCompletion(SecretStr("offline"), budget, max_input_tokens=16001)


def test_saved_live_report_preserves_reported_status_through_api():
    import json

    from src.applications.tillegal.agents.verify.temporal import citation_reported_validity

    fixture = Path(__file__).parents[1] / "fixtures/shared_supabase/reported_validity.json"
    for r in json.loads(fixture.read_text(encoding="utf-8")):
        for c in r["summary_output"]["citations"]:
            result = citation_reported_validity(r["verification_report"], c, date.fromisoformat(r["as_of_date"]))
            native = r["judge_carrier"]["adapted"]["evidence_map"][c["evidence_id"]]["native"]
            assert (
                result["source_reported_status"]
                == assess_reported_status(native, date.fromisoformat(r["as_of_date"]))["source_reported_status"]
                == "ACTIVE"
            )
            assert result["independently_verified"] is False
            assert citation_validity(r["verification_report"], c["citation_id"]) == "unknown"


@pytest.mark.parametrize("limit,should_generate", [(8000, False), (10240, True)])
def test_saved_token_count_enforces_provider_boundary_offline(monkeypatch, tmp_path, limit, should_generate):
    import asyncio

    import httpx
    from pydantic import SecretStr

    from src.framework.llm.providers.gemini_adapter import GeminiProviderError
    from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget

    counts = {"generation": 0}

    def handler(request):
        if request.method == "GET":
            return httpx.Response(200, json={"supportedGenerationMethods": ["generateContent"]})
        if request.url.path.endswith(":countTokens"):
            return httpx.Response(200, json={"totalTokens": 8203})
        counts["generation"] += 1
        return httpx.Response(
            200,
            json={
                "modelVersion": "gemini-3.5-flash-lite",
                "usageMetadata": {"promptTokenCount": 8203, "candidatesTokenCount": 1, "totalTokenCount": 8204},
                "candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": "{}"}]}}],
            },
        )

    real_client = httpx.AsyncClient

    def offline_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return real_client(*args, **kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", offline_client)
    completion = BudgetedGeminiCompletion(
        SecretStr("offline"), GenerationBudget(tmp_path / "ledger.json"), max_input_tokens=limit
    )
    call = completion(model="gemini-3.5-flash-lite", system="offline", user="offline", schema={"type": "object"})
    if should_generate:
        assert asyncio.run(call) == "{}"
    else:
        with pytest.raises(GeminiProviderError, match="GEMINI_INPUT_TOKEN_LIMIT"):
            asyncio.run(call)
    assert counts["generation"] == int(should_generate)
