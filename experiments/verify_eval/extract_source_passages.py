"""Read-only extractor of 38 real Vietnamese legal passages from Supabase PostgreSQL.

Outputs `experiments/verify_eval/source_passages.json` with exact verbatim DB text
and SHA-256 verification. Never modifies the database and never prints secrets.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT_PATH = Path(__file__).resolve().parent / "source_passages.json"

from dotenv import load_dotenv
import psycopg
from psycopg.rows import dict_row

# Primary IP Law consolidated & implementing decrees
PRIMARY_IP_DOCS = (
    "67/VBHN-VPQH",
    "65/2023/NĐ-CP",
    "17/2023/NĐ-CP",
)

ARTICLE_RE = re.compile(r"Điều\s+(\d+[a-zđ]?)", re.IGNORECASE)
FOOTNOTE_RE = re.compile(r"(?:>\s*Chú thích\b|Chú thích\s+\d+:|được bãi bỏ|sửa đổi,\s*bổ sung theo quy định tại)", re.IGNORECASE)
# Substantive numeric durations / percentages / money (exclude calendar dates like "năm 2022" or "ngày 01 tháng 01 năm 2023")
NUMERIC_RE = re.compile(
    r"(?:(?<!ngày\s)(?<!tháng\s)\b(?:[1-9]\d{0,2})\s+(?:năm|tháng|ngày)\b(?!\s+\d{4})|\b\d+(?:[.,]\d+)?\s*(?:%|phần trăm)\b|\b\d+(?:[.,]\d+)*\s*(?:triệu|tỷ|nghìn)\s*đồng\b)",
    re.IGNORECASE,
)
COND_EXCEPT_RE = re.compile(
    r"(?:trừ trường hợp|khi đáp ứng đủ|đáp ứng các điều kiện sau|không thuộc trường hợp|nếu đáp ứng|với điều kiện)",
    re.IGNORECASE,
)
SUBJECT_OBLIG_RE = re.compile(
    r"(?:có nghĩa vụ|có trách nhiệm|nghiêm cấm|không được phép|phải thực hiện|cơ quan quản lý nhà nước|chủ sở hữu có quyền)",
    re.IGNORECASE,
)
CROSSREF_RE = re.compile(
    r"(?:theo quy định tại\s+(?:Điều|khoản)|quy định tại\s+(?:Điều|khoản)\s+\d+|khoản\s+\d+\s+Điều này)",
    re.IGNORECASE,
)


def is_substantive(row: dict) -> bool:
    text = row["content"]
    if FOOTNOTE_RE.search(text):
        return False
    # Must contain actual clause/article body after breadcrumb
    if " > " not in text:
        return False
    body = text.rsplit(" > ", 1)[-1].strip()
    return len(body) >= 100


def body_text(row: dict) -> str:
    text = row["content"]
    return text.rsplit(" > ", 1)[-1] if " > " in text else text


def article_key(row: dict) -> str:
    m = ARTICLE_RE.search(row["content"])
    return f"{row['document_id']}::{m.group(1).lower()}" if m else str(row["chunk_id"])


def make_entry(passage_id: str, group: str, row: dict) -> dict:
    content = row["content"]
    computed_sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
    if row["content_sha256"] and row["content_sha256"] != computed_sha:
        raise ValueError(f"SHA256 mismatch on chunk {row['chunk_id']}")
    return {
        "passage_id": passage_id,
        "group": group,
        "document_id": str(row["document_id"]),
        "chunk_id": str(row["chunk_id"]),
        "node_id": row["node_id"],
        "document_structure_id": str(row["document_structure_id"]) if row["document_structure_id"] else None,
        "title": row["title"],
        "source_url": row["source_url"],
        "issued_on": row["issued_on"],
        "effective_from": row["effective_from"],
        "effective_to": row["effective_to"],
        "effect_status_reported": row["effect_status_reported"],
        "source_snapshot_id": str(row["source_snapshot_id"]) if row["source_snapshot_id"] else None,
        "content": content,
        "content_sha256": computed_sha,
        "char_len": len(content),
    }


def fetch_candidates(conn, sql: str, params: tuple = ()) -> list[dict]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def pick_diverse(rows: list[dict], used_chunks: set[str], used_articles: set[str], limit: int) -> list[dict]:
    selected: list[dict] = []
    for row in rows:
        cid = str(row["chunk_id"])
        akey = article_key(row)
        if cid in used_chunks or akey in used_articles:
            continue
        used_chunks.add(cid)
        used_articles.add(akey)
        selected.append(row)
        if len(selected) >= limit:
            break
    return selected


def main() -> None:
    load_dotenv(ROOT / ".env", override=False)
    dsn = os.environ.get("DATABASE_URL", "").strip()
    if not dsn:
        print("ERROR: DATABASE_URL is not set", file=sys.stderr)
        sys.exit(1)

    conn = psycopg.connect(dsn, autocommit=True, connect_timeout=10, row_factory=dict_row)
    try:
        conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '15000ms'")

        ip_rows = fetch_candidates(
            conn,
            """
            SELECT rc.id AS chunk_id, rc.source_document_id AS document_id,
                   rc.node_id, rc.document_structure_id,
                   rc.content, rc.content_sha256, rc.ordinal,
                   sd.document_number, sd.title, sd.source_url,
                   sd.issued_on::text, sd.effective_from::text, sd.effective_to::text,
                   sd.effect_status_reported, sd.source_snapshot_id
            FROM public.retrieval_chunks rc
            JOIN public.source_documents sd ON sd.id = rc.source_document_id
            WHERE sd.document_number = ANY(%s)
              AND length(rc.content) BETWEEN 240 AND 1250
              AND rc.content LIKE '%%Điều %%'
            ORDER BY
              CASE sd.document_number
                WHEN '67/VBHN-VPQH' THEN 1
                WHEN '65/2023/NĐ-CP' THEN 2
                ELSE 3
              END,
              rc.ordinal ASC
            """,
            (list(PRIMARY_IP_DOCS),),
        )

        # Group E distractors: documents outside IP / BKHCN domain
        distractor_rows = fetch_candidates(
            conn,
            """
            SELECT rc.id AS chunk_id, rc.source_document_id AS document_id,
                   rc.node_id, rc.document_structure_id,
                   rc.content, rc.content_sha256, rc.ordinal,
                   sd.document_number, sd.title, sd.source_url,
                   sd.issued_on::text, sd.effective_from::text, sd.effective_to::text,
                   sd.effect_status_reported, sd.source_snapshot_id
            FROM public.retrieval_chunks rc
            JOIN public.source_documents sd ON sd.id = rc.source_document_id
            WHERE sd.document_number NOT IN ('67/VBHN-VPQH','50/2005/QH11','07/2022/QH15','65/2023/NĐ-CP','17/2023/NĐ-CP')
              AND sd.title NOT ILIKE '%%sở hữu trí tuệ%%'
              AND sd.title NOT ILIKE '%%khoa học và công nghệ%%'
              AND sd.title NOT ILIKE '%%BKHCN%%'
              AND length(rc.content) BETWEEN 260 AND 1100
              AND rc.content LIKE '%%Điều %%'
            ORDER BY sd.issued_on DESC NULLS LAST, rc.ordinal ASC
            LIMIT 400
            """,
        )

        conn.execute("ROLLBACK")
    finally:
        conn.close()

    ip_rows = [r for r in ip_rows if is_substantive(r)]
    distractor_rows = [r for r in distractor_rows if is_substantive(r)]

    used_chunks: set[str] = set()
    used_articles: set[str] = set()
    selected_groups: list[tuple[str, dict]] = []

    # Group A (10): Numeric / durations / percentages in body text
    cand_a = [r for r in ip_rows if NUMERIC_RE.search(body_text(r))]
    for r in pick_diverse(cand_a, used_chunks, used_articles, 10):
        selected_groups.append(("A_numeric", r))

    # Group B (10): Conditions & exceptions in body text
    cand_b = [r for r in ip_rows if COND_EXCEPT_RE.search(body_text(r))]
    for r in pick_diverse(cand_b, used_chunks, used_articles, 10):
        selected_groups.append(("B_condition_exception", r))

    # Group C (8): Subjects, rights, obligations, prohibitions in body text
    cand_c = [r for r in ip_rows if SUBJECT_OBLIG_RE.search(body_text(r))]
    for r in pick_diverse(cand_c, used_chunks, used_articles, 8):
        selected_groups.append(("C_subject_obligation", r))

    # Group D (6 = 3 pairs of 2 substantive chunks from the same article in 67/VBHN-VPQH with cross-references)
    by_article: dict[str, list[dict]] = {}
    for r in ip_rows:
        if r["document_number"] != "67/VBHN-VPQH":
            continue
        akey = article_key(r)
        if akey in used_articles or str(r["chunk_id"]) in used_chunks:
            continue
        by_article.setdefault(akey, []).append(r)

    pairs_picked = 0
    for akey, rows in by_article.items():
        if len(rows) < 2:
            continue
        with_ref = [r for r in rows if CROSSREF_RE.search(body_text(r))]
        if not with_ref:
            continue
        first = with_ref[0]
        second = next((r for r in rows if r["chunk_id"] != first["chunk_id"]), None)
        if second is None:
            continue
        used_chunks.add(str(first["chunk_id"]))
        used_chunks.add(str(second["chunk_id"]))
        used_articles.add(akey)
        selected_groups.append(("D_crossref_multi", first))
        selected_groups.append(("D_crossref_multi", second))
        pairs_picked += 1
        if pairs_picked >= 3:
            break

    # Group E (4): Distractors from distinct non-IP documents
    used_dist_docs: set[str] = set()
    dist_picked = 0
    for r in distractor_rows:
        cid = str(r["chunk_id"])
        did = str(r["document_id"])
        if cid in used_chunks or did in used_dist_docs:
            continue
        used_chunks.add(cid)
        used_dist_docs.add(did)
        selected_groups.append(("E_distractor", r))
        dist_picked += 1
        if dist_picked >= 4:
            break

    passages = [
        make_entry(f"P{idx:02d}", grp, row)
        for idx, (grp, row) in enumerate(selected_groups, start=1)
    ]

    # Strict validation before writing
    assert 35 <= len(passages) <= 40, f"Expected 35-40 passages, got {len(passages)}"
    assert len({p["chunk_id"] for p in passages}) == len(passages), "Duplicate chunk_id detected"

    OUT_PATH.write_text(json.dumps(passages, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    summary = {}
    for p in passages:
        summary[p["group"]] = summary.get(p["group"], 0) + 1
    print(json.dumps({"total": len(passages), "by_group": summary, "output": str(OUT_PATH)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
