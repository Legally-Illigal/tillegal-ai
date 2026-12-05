"""Report unresolved possible duplicate VBPL records; never change them.

Run: uv run python -m scripts.audit_vbpl_metadata
"""

import json
import os
import re
import unicodedata
from collections import defaultdict
from itertools import combinations

import psycopg
from dotenv import load_dotenv
from psycopg.rows import dict_row


def normalize(value):
    text = unicodedata.normalize("NFKC", value or "").casefold()
    return re.sub(r"\s+", "", text).translate(str.maketrans("–—‑", "---"))


def audit(rows, distinct_pairs=()):
    reviewed = {(pair["left_document_id"], pair["right_document_id"]) for pair in distinct_pairs}
    by_number = defaultdict(list)
    for row in rows:
        number = normalize(row["document_number"])
        if number:
            by_number[number].append(row)
    groups = []
    resolved_groups = 0
    reviewed_distinct_groups = 0
    for number, records in sorted(by_number.items()):
        if len(records) < 2:
            continue
        links = {record["canonical_document_id"] for record in records}
        if len(links) == 1 and None not in links:
            resolved_groups += 1
            continue
        pending_pairs = []
        for left, right in combinations(sorted(records, key=lambda row: row["id"]), 2):
            link = left["canonical_document_id"]
            if link is not None and link == right["canonical_document_id"]:
                continue
            if (left["id"], right["id"]) not in reviewed:
                pending_pairs.append([left["source_record_id"], right["source_record_id"]])
        if not pending_pairs:
            reviewed_distinct_groups += 1
            continue
        identities = {(normalize(r["issuing_authority"]), r["issued_on"]) for r in records}
        authority, issued_on = next(iter(identities))
        fields = ("title", "document_type", "effective_from", "effective_to", "effect_status_reported")
        groups.append({
            "number": number,
            "same_authority_and_issue_date": bool(len(identities) == 1 and authority and issued_on),
            "different_fields": [f for f in fields if len({r[f] for r in records}) > 1],
            "records": records,
            "pending_pairs": pending_pairs,
        })
    return {
        "scanned": len(rows),
        "candidate_groups": len(groups),
        "resolved_groups": resolved_groups,
        "reviewed_distinct_groups": reviewed_distinct_groups,
        "groups": groups,
    }


def main():
    load_dotenv()
    with psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row) as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        rows = db.execute("""
            SELECT id, source_record_id, source_url, title, document_number, document_type,
                   issuing_authority, issued_on, effective_from, effective_to,
                   effect_status_reported, raw_content_sha256, canonical_document_id
            FROM public.source_documents WHERE source_id = 'vbpl'
            ORDER BY source_record_id
        """).fetchall()
        distinct_pairs = db.execute("""
            SELECT left_document_id, right_document_id
            FROM public.vbpl_distinct_document_pairs
        """).fetchall()
    print(json.dumps(audit(rows, distinct_pairs), default=str, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
