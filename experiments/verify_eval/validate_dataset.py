"""Integrity validator for ViLegalVerify-50 dataset."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path

DIR = Path(__file__).resolve().parent
DEFAULT_DATASET_PATH = DIR / "vi_legal_verify_50.json"
PASSAGES_PATH = DIR / "source_passages.json"
ABSOLUTIZING_WORDS = ("luôn", "mọi trường hợp", "tuyệt đối", "không có ngoại lệ", "mặc nhiên")

EXPECTED_LABELS = {
    "SUPPORTED": 12,
    "CONTRADICTED": 12,
    "PARTIALLY_SUPPORTED": 10,
    "NOT_SUPPORTED": 8,
    "INSUFFICIENT_CONTEXT": 8,
}

EXPECTED_SUBTYPES = {
    "S1_faithful_paraphrase": 7,
    "S2_multi_citation_joint": 3,
    "S3_application_supported": 2,
    "C1_numeric_temporal_flip": 4,
    "C2_negation_modality_flip": 4,
    "C3_subject_authority_swap": 4,
    "P1_omitted_exception": 5,
    "P2_omitted_condition": 3,
    "P3_overgeneralized_claim": 2,
    "N1_wrong_source_citation": 4,
    "N2_fabricated_legal_rule": 4,
    "I1_unresolved_cross_reference": 4,
    "I2_truncated_excerpt": 4,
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
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dataset", default=str(DEFAULT_DATASET_PATH))
    parser.add_argument("--strict-p1", action="store_true", help="Fail if P1_omitted_exception contains absolutizing words")
    args = parser.parse_args()

    dataset_path = Path(args.dataset)
    raw = json.loads(dataset_path.read_text(encoding="utf-8"))
    passages = {p["passage_id"]: p for p in json.loads(PASSAGES_PATH.read_text(encoding="utf-8"))}
    cases = raw["cases"]

    errors: list[str] = []
    if len(cases) != 50:
        errors.append(f"Expected 50 cases, got {len(cases)}")

    ids = [c["case_id"] for c in cases]
    if len(set(ids)) != len(ids):
        errors.append("Duplicate case_id found")

    label_counts = Counter(c["gold_label"] for c in cases)
    if dict(label_counts) != EXPECTED_LABELS:
        errors.append(f"Label distribution mismatch: {dict(label_counts)} != {EXPECTED_LABELS}")

    subtype_counts = Counter(c["error_subtype"] for c in cases)
    if dict(subtype_counts) != EXPECTED_SUBTYPES:
        errors.append(f"Subtype distribution mismatch: {dict(subtype_counts)} != {EXPECTED_SUBTYPES}")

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
        if c["error_subtype"] == "S2_multi_citation_joint" and len(c["citations"]) != 2:
            errors.append(f"{cid}: S2 must have 2 citations")
        if c["error_subtype"] != "S2_multi_citation_joint" and len(c["citations"]) != 1:
            errors.append(f"{cid}: non-S2 case must have 1 citation")

        if args.strict_p1 and c["error_subtype"] == "P1_omitted_exception":
            low = c["claim_text"].casefold()
            for w in ABSOLUTIZING_WORDS:
                if w in low:
                    errors.append(f"{cid}: P1_omitted_exception contains absolutizing phrase {w!r}")

        for cit in c["citations"]:
            pid = cit["passage_id"]
            if pid not in passages:
                errors.append(f"{cid}: unknown passage_id {pid}")
                continue
            orig = passages[pid]
            content = cit["content"]
            # Forbidden hardcoded gap heuristics
            if "[phần ngoại lệ bị thiếu]" in content:
                errors.append(f"{cid}: forbidden hardcoded marker in content")
            if content.rstrip().endswith(("...", "…")):
                errors.append(f"{cid}: forbidden ellipsis ending in content")
            # SHA-256 check
            sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
            if cit["content_sha256"] != sha:
                errors.append(f"{cid}: content_sha256 mismatch")
            # Grounding in real DB text
            if cit["is_truncated"]:
                if not orig["content"].startswith(content) or len(content) >= len(orig["content"]):
                    errors.append(f"{cid}: truncated content is not a strict prefix of source passage {pid}")
            else:
                if content != orig["content"]:
                    errors.append(f"{cid}: non-truncated content differs from source passage {pid}")

    if errors:
        print("VALIDATION FAILED:")
        for e in errors:
            print("  -", e)
        sys.exit(1)

    print("VALIDATION PASSED: 50 cases, exact 5-label & 12-subtype distribution, 100% real verbatim/prefix grounding, zero forbidden heuristics.")


if __name__ == "__main__":
    main()
