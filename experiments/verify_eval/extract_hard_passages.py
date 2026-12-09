"""Read-only extractor of ~28 unseen legal passages from ND 17/2023/ND-CP & TT 06/VBHN-BKHCN.

Guarantees 0 document_id / chunk_id overlap with `source_passages.json`, filters out
footnote/repealed chunks, and verifies 100% SHA-256 match against DB.
Outputs `experiments/verify_eval/hard_source_passages.json`.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIR = Path(__file__).resolve().parent
DEV_PASSAGES_PATH = DIR / "source_passages.json"
OUT_PATH = DIR / "hard_source_passages.json"

from dotenv import load_dotenv
import psycopg
from psycopg.rows import dict_row

UNSEEN_DOCS = ("17/2023/NĐ-CP", "06/VBHN-BKHCN")

ARTICLE_RE = re.compile(r"Điều\s+(\d+[a-zđ]?)", re.IGNORECASE)
FOOTNOTE_RE = re.compile(
    r"(?:>\s*Chú thích\b|Chú thích\s+\d+:|được bãi bỏ|sửa đổi,\s*bổ sung theo quy định tại)",
    re.IGNORECASE,
)
NUMERIC_RE = re.compile(
    r"(?:(?<!ngày\s)(?<!tháng\s)\b(?:[1-9]\d{0,2})\s+(?:năm|tháng|ngày)\b(?!\s+\d{4})|\b\d+(?:[.,]\d+)?\s*(?:%|phần trăm)\b)",
    re.IGNORECASE,
)
EXCEPTION_RE = re.compile(
    r"(?:trừ trường hợp|không áp dụng đối với|không được|với điều kiện|khi đáp ứng đủ)",
    re.IGNORECASE,
)
MULTI_COND_RE = re.compile(
    r"(?:đồng thời|phải đáp ứng|bao gồm|gồm các|và\s+phải|sau đây:)",
    re.IGNORECASE,
)
CROSSREF_RE = re.compile(
    r"(?:theo quy định tại\s+(?:Điều|khoản)\s+\d+|quy định tại\s+(?:Điều|khoản)\s+\d+|khoản\s+\d+\s+Điều này)",
    re.IGNORECASE,
)
ROLE_INTERACTION_RE = re.compile(
    r"(?:tổ chức đại diện tập thể|chủ sở hữu quyền|người nộp đơn|cơ quan quản lý|tổ chức, cá nhân sử dụng|tác giả|bên chuyển nhượng|bên nhận)",
    re.IGNORECASE,
)


def is_substantive(row: dict) -> bool:
    text = row["content"]
    if FOOTNOTE_RE.search(text):
        return False
    if " > " not in text:
        return False
    body = text.rsplit(" > ", 1)[-1].strip()
    # Avoid trailing colon-only stub headers unless rich
    return len(body) >= 160


def body_text(row: dict) -> str:
    text = row["content"]
    return text.rsplit(" > ", 1)[-1] if " > " in text else text


def article_key(row: dict) -> str:
    m = ARTICLE_RE.search(row["content"])
    return f"{row['document_id']}::{m.group(1).lower()}" if m else str(row["chunk_id"])


def make_entry(passage_id: str, category_hint: str, row: dict) -> dict:
    content = row["content"]
    sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
    if row["content_sha256"] and row["content_sha256"] != sha:
        raise ValueError(f"SHA256 mismatch on chunk {row['chunk_id']}")
    return {
        "passage_id": passage_id,
        "category_hint": category_hint,
        "document_number": row["document_number"],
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
        "content_sha256": sha,
        "char_len": len(content),
    }


def main() -> None:
    load_dotenv(ROOT / ".env", override=False)
    dsn = os.environ.get("DATABASE_URL", "").strip()
    if not dsn:
        raise SystemExit("ERROR: DATABASE_URL is not set")

    dev_passages = json.loads(DEV_PASSAGES_PATH.read_text(encoding="utf-8"))
    dev_doc_ids = {p["document_id"] for p in dev_passages}
    dev_chunk_ids = {p["chunk_id"] for p in dev_passages}

    conn = psycopg.connect(dsn, autocommit=True, connect_timeout=10, row_factory=dict_row)
    try:
        conn.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        conn.execute("SET LOCAL statement_timeout = '15000ms'")
        rows = [
            dict(r)
            for r in conn.execute(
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
                  AND length(rc.content) BETWEEN 300 AND 1400
                  AND rc.content LIKE '%%Điều %%'
                ORDER BY sd.document_number, rc.ordinal ASC
                """,
                (list(UNSEEN_DOCS),),
            ).fetchall()
        ]
        conn.execute("ROLLBACK")
    finally:
        conn.close()

    rows = [
        r
        for r in rows
        if is_substantive(r)
        and str(r["document_id"]) not in dev_doc_ids
        and str(r["chunk_id"]) not in dev_chunk_ids
    ]

    nd17 = [r for r in rows if r["document_number"] == "17/2023/NĐ-CP"]
    tt06 = [r for r in rows if r["document_number"] == "06/VBHN-BKHCN"]

    used_chunks: set[str] = set()
    used_articles: set[str] = set()
    picked: list[tuple[str, dict]] = []

    def take_from(pool: list[dict], predicate, hint: str, limit: int, *, allow_same_article: bool = False) -> int:
        count = 0
        for r in pool:
            cid = str(r["chunk_id"])
            ak = article_key(r)
            if cid in used_chunks:
                continue
            if not allow_same_article and ak in used_articles:
                continue
            if not predicate(r):
                continue
            used_chunks.add(cid)
            used_articles.add(ak)
            picked.append((hint, r))
            count += 1
            if count >= limit:
                break
        return count

    # 1) Numeric + multi-sentence (for HC1 compound, HC3 cross-clause, HS1, HI2 clean truncation)
    take_from(nd17, lambda r: NUMERIC_RE.search(body_text(r)) and len(body_text(r).split(". ")) >= 2, "nd17_numeric_multi", 4)
    take_from(tt06, lambda r: NUMERIC_RE.search(body_text(r)) and len(body_text(r).split(". ")) >= 2, "tt06_numeric_multi", 4)

    # 2) Exception & condition clauses (for HP1 nested exception, HP2 multi-condition, HS3)
    take_from(nd17, lambda r: EXCEPTION_RE.search(body_text(r)) and len(r["content"]) >= 450, "nd17_exception", 3)
    take_from(tt06, lambda r: EXCEPTION_RE.search(body_text(r)) and len(r["content"]) >= 450, "tt06_exception", 3)

    # 3) Multi-subject / role interaction (for HC2 role swap, HS1, HN2)
    take_from(nd17, lambda r: ROLE_INTERACTION_RE.search(body_text(r)) and not body_text(r).rstrip().endswith(":"), "nd17_role", 3)
    take_from(tt06, lambda r: ROLE_INTERACTION_RE.search(body_text(r)) and not body_text(r).rstrip().endswith(":"), "tt06_role", 3)

    # 4) Cross-reference passages (for HI1 real cross-ref)
    take_from(nd17, lambda r: CROSSREF_RE.search(body_text(r)) and not body_text(r).rstrip().endswith(":"), "nd17_crossref", 2)
    take_from(tt06, lambda r: CROSSREF_RE.search(body_text(r)) and not body_text(r).rstrip().endswith(":"), "tt06_crossref", 2)

    # 5) 2 same-article pairs (1 pair from ND 17, 1 pair from TT 06) for HS2 multi-citation joint
    for doc_tag, pool in (("nd17_pair", nd17), ("tt06_pair", tt06)):
        by_art: dict[str, list[dict]] = {}
        for r in pool:
            ak = article_key(r)
            if ak in used_articles or str(r["chunk_id"]) in used_chunks:
                continue
            if body_text(r).rstrip().endswith(":"):
                continue
            by_art.setdefault(ak, []).append(r)
        for ak, group in by_art.items():
            if len(group) >= 2:
                a, b = group[0], group[1]
                used_chunks.add(str(a["chunk_id"]))
                used_chunks.add(str(b["chunk_id"]))
                used_articles.add(ak)
                picked.append((doc_tag, a))
                picked.append((doc_tag, b))
                break

    entries = [make_entry(f"HP{i:02d}", hint, row) for i, (hint, row) in enumerate(picked, start=1)]

    # Strict 0-overlap verification
    assert not ({e["document_id"] for e in entries} & dev_doc_ids), "document_id overlap with Dev set!"
    assert not ({e["chunk_id"] for e in entries} & dev_chunk_ids), "chunk_id overlap with Dev set!"
    assert len({e["chunk_id"] for e in entries}) == len(entries), "Duplicate chunk_id!"

    OUT_PATH.write_text(json.dumps(entries, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    by_doc = {}
    for e in entries:
        by_doc[e["document_number"]] = by_doc.get(e["document_number"], 0) + 1
    print(json.dumps({"total": len(entries), "by_doc": by_doc, "output": str(OUT_PATH)}, ensure_ascii=False))


if __name__ == "__main__":
    main()
