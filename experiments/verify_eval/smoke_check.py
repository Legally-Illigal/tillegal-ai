"""Read-only live environment smoke check and Supabase legal corpus survey.

NEVER prints secret values (API keys, service role keys, database URLs, tokens).
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import dotenv_values, load_dotenv
import httpx
import psycopg
from psycopg.rows import dict_row
from pydantic import SecretStr
from supabase import create_client

from src.integrations.database.repositories.verify_read_repository import VerifyReadRepository

GEMINI_BASE_URL = "https://generativelanguage.googleapis.com/v1beta/models/"
ENV_KEYS = (
    "GOOGLE_API_KEY",
    "VERIFY_GEMINI_MODEL",
    "SUPABASE_URL",
    "SUPABASE_SERVICE_ROLE_KEY",
    "DATABASE_URL",
    "OPENAI_API_KEY",
)


def check_env_status() -> dict[str, dict[str, str]]:
    dotenv_path = ROOT / ".env"
    file_vals = dotenv_values(dotenv_path) if dotenv_path.is_file() else {}
    load_dotenv(dotenv_path, override=False)
    status: dict[str, dict[str, str]] = {}
    for key in ENV_KEYS:
        in_file = "MISSING"
        if key in file_vals:
            in_file = "SET" if (file_vals[key] or "").strip() else "EMPTY"
        effective = "SET" if os.environ.get(key, "").strip() else "EMPTY"
        status[key] = {"dotenv": in_file, "effective": effective}
    return status


def check_supabase_rest() -> dict:
    url = os.environ.get("SUPABASE_URL", "").strip()
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY", "").strip()
    if not url or not key:
        return {"status": "SKIPPED", "reason": "SUPABASE_URL or SUPABASE_SERVICE_ROLE_KEY empty"}
    tables = ("source_documents", "retrieval_chunks", "document_nodes", "document_blocks")
    counts: dict[str, int | str] = {}
    try:
        client = create_client(url, key)
        for table in tables:
            resp = client.table(table).select("id", count="exact").limit(1).execute()
            counts[table] = resp.count if resp.count is not None else -1
        return {"status": "OK", "counts": counts}
    except Exception as exc:
        return {"status": "FAIL", "error_type": type(exc).__name__, "counts": counts}


def check_verify_read_repository_and_corpus() -> tuple[dict, dict]:
    dsn = os.environ.get("DATABASE_URL", "").strip()
    if not dsn:
        return (
            {"status": "SKIPPED", "reason": "DATABASE_URL empty"},
            {"status": "SKIPPED", "reason": "DATABASE_URL empty"},
        )
    repo_result: dict = {}
    corpus_result: dict = {}
    conn = None
    try:
        conn = psycopg.connect(dsn, autocommit=True, connect_timeout=10, row_factory=dict_row)
        conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '15000ms'")

        # 1) Pick 1 real chunk with node_id to test VerifyReadRepository
        sample_chunk = conn.execute(
            """
            SELECT rc.id AS chunk_id, rc.source_document_id AS document_id,
                   rc.content_sha256, rc.content, sd.title, sd.source_snapshot_id
            FROM public.retrieval_chunks rc
            JOIN public.resolved_source_documents sd ON sd.id = rc.source_document_id
            WHERE rc.node_id IS NOT NULL AND rc.document_structure_id IS NOT NULL
            LIMIT 1
            """
        ).fetchone()

        # 2) Corpus summary counts
        counts = conn.execute(
            """
            SELECT
              (SELECT count(*) FROM public.source_documents) AS source_documents,
              (SELECT count(*) FROM public.retrieval_chunks) AS retrieval_chunks,
              (SELECT count(*) FROM public.document_nodes) AS document_nodes,
              (SELECT count(*) FROM public.document_blocks) AS document_blocks
            """
        ).fetchone()

        # 3) Top 10 documents by chunk count
        top_docs = conn.execute(
            """
            SELECT sd.id, sd.document_number, sd.title,
                   sd.issued_on::text, sd.effective_from::text, sd.effective_to::text,
                   sd.effect_status_reported,
                   count(rc.id) AS chunk_count
            FROM public.source_documents sd
            LEFT JOIN public.retrieval_chunks rc ON rc.source_document_id = sd.id
            GROUP BY sd.id, sd.document_number, sd.title,
                     sd.issued_on, sd.effective_from, sd.effective_to, sd.effect_status_reported
            ORDER BY chunk_count DESC
            LIMIT 10
            """
        ).fetchall()

        # 4) IP Law documents check
        ip_docs = conn.execute(
            """
            SELECT sd.id, sd.document_number, sd.title,
                   sd.issued_on::text, sd.effective_from::text, sd.effective_to::text,
                   sd.effect_status_reported,
                   count(rc.id) AS chunk_count
            FROM public.source_documents sd
            LEFT JOIN public.retrieval_chunks rc ON rc.source_document_id = sd.id
            WHERE sd.title ILIKE '%sở hữu trí tuệ%' OR sd.title ILIKE '%so huu tri tue%'
            GROUP BY sd.id, sd.document_number, sd.title,
                     sd.issued_on, sd.effective_from, sd.effective_to, sd.effect_status_reported
            ORDER BY chunk_count DESC
            LIMIT 15
            """
        ).fetchall()

        # 5) Coverage ratios on retrieval_chunks
        chunk_cov = conn.execute(
            """
            SELECT
              count(*) AS total_chunks,
              count(*) FILTER (WHERE rc.node_id IS NOT NULL) AS with_node_id,
              count(*) FILTER (WHERE rc.document_structure_id IS NOT NULL) AS with_structure_id,
              count(*) FILTER (WHERE sd.issued_on IS NOT NULL) AS with_issued_on,
              count(*) FILTER (WHERE sd.effective_from IS NOT NULL) AS with_effective_from,
              count(*) FILTER (WHERE sd.effective_to IS NOT NULL) AS with_effective_to,
              count(*) FILTER (WHERE sd.effect_status_reported IS NOT NULL AND sd.effect_status_reported <> '') AS with_effect_status,
              count(*) FILTER (WHERE sd.source_snapshot_id IS NOT NULL) AS with_snapshot_id
            FROM public.retrieval_chunks rc
            JOIN public.source_documents sd ON sd.id = rc.source_document_id
            """
        ).fetchone()

        conn.execute("ROLLBACK")
        conn.close()
        conn = None

        corpus_result = {
            "status": "OK",
            "counts": dict(counts),
            "top_10_documents": [dict(r) for r in top_docs],
            "ip_law_documents": [dict(r) for r in ip_docs],
            "chunk_metadata_coverage": dict(chunk_cov),
        }

        if sample_chunk:
            repo = VerifyReadRepository(SecretStr(dsn), deadline_seconds=10)
            citation = {
                "citation_id": "R1",
                "document_id": str(sample_chunk["document_id"]),
                "chunk_id": str(sample_chunk["chunk_id"]),
                "content_sha256": sample_chunk["content_sha256"],
                "content": sample_chunk["content"],
                "source_metadata": {"source_snapshot_id": sample_chunk["source_snapshot_id"]},
                "chunk_metadata": {},
            }
            resolved = repo.resolve([citation])
            row = resolved.get("R1", {})
            repo_result = {
                "status": "OK" if row.get("state") == "FOUND" else "FAIL",
                "resolved_state": row.get("state"),
                "sample_document_title": sample_chunk["title"],
                "resolved_blocks_count": len(row.get("blocks", [])),
                "parser_window_complete": row.get("parser_window_complete"),
                "read_only_enforced": repo.audit[-1]["read_only"] if repo.audit else None,
                "queries_executed": len(repo.audit[-1]["queries"]) if repo.audit else 0,
            }
        else:
            repo_result = {"status": "FAIL", "reason": "No chunk with node_id found"}
    except Exception as exc:
        repo_result = {"status": "FAIL", "error_type": type(exc).__name__, "detail": str(exc)[:200]}
        if not corpus_result:
            corpus_result = {"status": "FAIL", "error_type": type(exc).__name__}
    finally:
        if conn is not None:
            try:
                conn.execute("ROLLBACK")
                conn.close()
            except Exception:
                pass
    return repo_result, corpus_result


async def check_gemini_models() -> dict:
    api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
    if not api_key:
        return {"status": "SKIPPED", "reason": "GOOGLE_API_KEY empty in both .env and process env"}
    models = ["gemini-3.5-flash-lite", "gemini-3.6-flash"]
    verify_env_model = os.environ.get("VERIFY_GEMINI_MODEL", "").strip()
    if verify_env_model and verify_env_model not in models:
        models.append(verify_env_model)

    results = {}
    async with httpx.AsyncClient(timeout=20.0) as client:
        for model in models:
            payload = {
                "contents": [{"role": "user", "parts": [{"text": "Reply with OK"}]}],
                "generationConfig": {"maxOutputTokens": 16, "temperature": 0},
            }
            try:
                resp = await client.post(
                    f"{GEMINI_BASE_URL}{model}:generateContent",
                    headers={"x-goog-api-key": api_key, "content-type": "application/json"},
                    json=payload,
                )
                entry: dict = {"http_status": resp.status_code}
                try:
                    body = resp.json()
                except Exception:
                    body = {}
                if resp.status_code == 200:
                    entry["status"] = "OK"
                    entry["returned_model"] = body.get("modelVersion")
                    entry["usage"] = body.get("usageMetadata")
                else:
                    entry["status"] = "FAIL"
                    err = body.get("error", {}) if isinstance(body, dict) else {}
                    entry["error_status"] = err.get("status")
                    entry["error_message"] = str(err.get("message", ""))[:180]
                results[model] = entry
            except Exception as exc:
                results[model] = {"status": "FAIL", "error_type": type(exc).__name__}
    return {"status": "DONE", "models": results}


async def main() -> None:
    env_status = check_env_status()
    supabase_rest = check_supabase_rest()
    repo_res, corpus_res = check_verify_read_repository_and_corpus()
    gemini_res = await check_gemini_models()
    output = {
        "env_status": env_status,
        "supabase_rest": supabase_rest,
        "verify_read_repository": repo_res,
        "gemini_models": gemini_res,
        "corpus_survey": corpus_res,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    asyncio.run(main())
