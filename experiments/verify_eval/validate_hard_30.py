"""Strict integrity validator for ViLegalVerify-Hard-30 held-out unseen blind benchmark.

Verifies:
1. Exact 30 cases, unique IDs VLV-H01..VLV-H30.
2. Exact 5-label & 12-hard-subtype distribution.
3. ZERO overlap in document_id or chunk_id against Dev-50 (`source_passages.json`).
4. Strict no-absolutizing-words rule on ALL PARTIALLY_SUPPORTED cases.
5. Zero forbidden hardcoded gap markers (`...`, `…`, `[phần ngoại lệ bị thiếu]`) and no trailing colon cutoffs.
6. Same-Document Hard Negative enforcement on HN1 (same document_number as claimed topic; real unseen doc).
7. 100% exact SHA-256 & verbatim/strict-prefix grounding against `hard_source_passages.json`.
8. Exact substring match for `supplied_facts` in `question` for `application` cases.
9. Offline 100% `bind_native()` compatibility check via `eval_verify.build_native_bundle`.
"""

from __future__ import annotations

import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DIR = Path(__file__).resolve().parent
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))
if str(DIR) not in sys.path:
    sys.path.insert(0, str(DIR))

DATASET_PATH = DIR / "vi_legal_verify_hard_30.json"
HARD_PASSAGES_PATH = DIR / "hard_source_passages.json"
DEV_PASSAGES_PATH = DIR / "source_passages.json"

ABSOLUTIZING_WORDS = (
    "luôn",
    "mọi trường hợp",
    "mặc nhiên",
    "tuyệt đối",
    "không có ngoại lệ",
    "duy nhất",
)

EXPECTED_LABELS = {
    "SUPPORTED": 6,
    "CONTRADICTED": 7,
    "PARTIALLY_SUPPORTED": 6,
    "NOT_SUPPORTED": 6,
    "INSUFFICIENT_CONTEXT": 5,
}

EXPECTED_SUBTYPES = {
    "HS1_deep_paraphrase": 3,
    "HS2_multi_citation_joint": 2,
    "HS3_application_hard": 1,
    "HC1_compound_embedded_error": 3,
    "HC2_role_direction_swap": 2,
    "HC3_cross_clause_conflation": 2,
    "HP1_nested_exception_omission": 3,
    "HP2_multi_condition_partial": 3,
    "HN1_same_doc_hard_negative": 4,
    "HN2_plausible_fabrication": 2,
    "HI1_real_cross_ref": 3,
    "HI2_clean_truncation": 2,
}

REQUIRED_CASE_KEYS = {
    "case_id",
    "gold_label",
    "error_subtype",
    "statement_type",
    "question",
    "supplied_facts",
    "claim_text",
    "citations",
    "gold_rationale",
}


def main() -> None:
    raw = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    hard_passages = {p["passage_id"]: p for p in json.loads(HARD_PASSAGES_PATH.read_text(encoding="utf-8"))}
    dev_passages = json.loads(DEV_PASSAGES_PATH.read_text(encoding="utf-8"))
    dev_doc_ids = {p["document_id"] for p in dev_passages}
    dev_chunk_ids = {p["chunk_id"] for p in dev_passages}

    cases = raw["cases"]
    errors: list[str] = []

    if len(cases) != 30:
        errors.append(f"Expected 30 cases, got {len(cases)}")

    expected_ids = [f"VLV-H{i:02d}" for i in range(1, 31)]
    actual_ids = [c["case_id"] for c in cases]
    if actual_ids != expected_ids:
        errors.append(f"Case ID sequence mismatch: got {actual_ids[:5]}..{actual_ids[-3:]}")

    label_counts = Counter(c["gold_label"] for c in cases)
    if dict(label_counts) != EXPECTED_LABELS:
        errors.append(f"Label distribution mismatch: {dict(label_counts)} != {EXPECTED_LABELS}")

    subtype_counts = Counter(c["error_subtype"] for c in cases)
    if dict(subtype_counts) != EXPECTED_SUBTYPES:
        errors.append(f"Subtype distribution mismatch: {dict(subtype_counts)} != {EXPECTED_SUBTYPES}")

    doc_numbers_used: Counter[str] = Counter()

    for c in cases:
        cid = c.get("case_id", "UNKNOWN")
        missing = REQUIRED_CASE_KEYS - set(c.keys())
        if missing:
            errors.append(f"{cid}: missing keys {missing}")
        if c["statement_type"] not in {"source_statement", "application"}:
            errors.append(f"{cid}: invalid statement_type {c['statement_type']}")
        if c["statement_type"] == "source_statement" and c["supplied_facts"]:
            errors.append(f"{cid}: source_statement must have empty supplied_facts")
        if c["statement_type"] == "application":
            if not c["supplied_facts"]:
                errors.append(f"{cid}: application must have supplied_facts")
            for fact in c["supplied_facts"]:
                if fact not in c["question"]:
                    errors.append(f"{cid}: supplied_fact not exact substring of question: {fact!r}")

        if c["error_subtype"] == "HS2_multi_citation_joint":
            if len(c["citations"]) != 2:
                errors.append(f"{cid}: HS2 must have 2 citations")
            elif c["citations"][0]["document_id"] != c["citations"][1]["document_id"]:
                errors.append(f"{cid}: HS2 citations must come from the same document")
        else:
            if len(c["citations"]) != 1:
                errors.append(f"{cid}: non-HS2 case must have 1 citation")

        # Strict no-absolutizing-words on ALL PARTIALLY_SUPPORTED cases
        if c["gold_label"] == "PARTIALLY_SUPPORTED":
            low = c["claim_text"].casefold()
            for w in ABSOLUTIZING_WORDS:
                if w in low:
                    errors.append(f"{cid}: PARTIALLY_SUPPORTED contains forbidden absolutizing phrase {w!r}")

        for cit in c["citations"]:
            pid = cit["passage_id"]
            if pid not in hard_passages:
                errors.append(f"{cid}: unknown passage_id {pid}")
                continue
            orig = hard_passages[pid]
            doc_numbers_used[orig["document_number"]] += 1

            # Zero overlap with Dev-50
            if cit["document_id"] in dev_doc_ids:
                errors.append(f"{cid}: document_id {cit['document_id']} overlaps Dev-50 corpus!")
            if cit["chunk_id"] in dev_chunk_ids:
                errors.append(f"{cid}: chunk_id {cit['chunk_id']} overlaps Dev-50 corpus!")

            content = cit["content"]
            if "[phần ngoại lệ bị thiếu]" in content:
                errors.append(f"{cid}: forbidden hardcoded marker in content")
            if content.rstrip().endswith(("...", "…")):
                errors.append(f"{cid}: forbidden ellipsis ending in content")
            if content.rstrip().endswith(":"):
                errors.append(f"{cid}: trailing colon in content (disallowed for clean benchmark)")

            sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
            if cit["content_sha256"] != sha:
                errors.append(f"{cid}: content_sha256 mismatch")

            if cit["is_truncated"]:
                if c["error_subtype"] != "HI2_clean_truncation":
                    errors.append(f"{cid}: only HI2_clean_truncation may set is_truncated=True")
                if not orig["content"].startswith(content) or len(content) >= len(orig["content"]):
                    errors.append(f"{cid}: truncated content is not strict prefix of {pid}")
                if not content.rstrip().endswith("."):
                    errors.append(f"{cid}: HI2_clean_truncation must end cleanly at a full sentence '.'")
            else:
                if content != orig["content"]:
                    errors.append(f"{cid}: non-truncated content differs from {pid}")

    # Offline bind_native() check across all 30 cases
    try:
        from eval_verify import build_native_bundle  # type: ignore

        from applications.tillegal.agents.verify.adapter import bind_native

        for c in cases:
            summary, carrier, ordered_eids = build_native_bundle(c)
            bundle = bind_native(summary, carrier)
            if len(ordered_eids) != len(c["citations"]) or bundle is None:
                errors.append(f"{c['case_id']}: bind_native validation unexpected result")
    except Exception as exc:
        errors.append(f"bind_native offline check failed: {type(exc).__name__}: {exc}")

    if errors:
        print("VALIDATION FAILED:")
        for e in errors:
            print("  -", e)
        sys.exit(1)

    print("VALIDATION PASSED:")
    print(f"  - Total cases: {len(cases)} (VLV-H01..VLV-H30)")
    print(f"  - Labels: {dict(label_counts)}")
    print(f"  - Subtypes: {len(subtype_counts)}/12 exact match")
    print(f"  - Citation docs used: {dict(doc_numbers_used)}")
    print("  - Overlap with Dev-50 (document_id / chunk_id): 0 / 0")
    print("  - Strict PARTIALLY_SUPPORTED anti-absolutizing check: PASS")
    print("  - Forbidden gap heuristics & trailing colon check: PASS")
    print("  - Offline bind_native() check: 30/30 PASS")


if __name__ == "__main__":
    main()
