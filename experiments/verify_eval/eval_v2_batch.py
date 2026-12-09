"""Exp 3 — V2_Batch: Batched Multi-Claim Verify (5 claims / LLM call = 10 calls total).

Compares directly against V1 (Per-Claim: 50 calls) on `vi_legal_verify_50_v1_1.json`
using the same model (`gemini-3.5-flash-lite`), the same Evidence-First + Slot-Diff
rules (`SYSTEM_V2`), the same `BudgetedGeminiCompletion`, and the exact untouched
`resolve_quote()` per claim. Saves results to `experiments/verify_eval/results/v2_batch_5claims.json`.
"""

from __future__ import annotations

import asyncio
import json
import os
import random
import sys
from copy import deepcopy
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from pydantic import SecretStr, ValidationError

from experiments.verify_eval.eval_verify import LABELS, TRANSIENT_CODES, build_native_bundle, compute_metrics
from experiments.verify_eval.verify_v1_semantic import SYSTEM_V2, WireAssessmentV2
from src.applications.tillegal.agents.verify.adapter import bind_native, canonical_plan
from src.applications.tillegal.agents.verify.binding import strict_loads
from src.applications.tillegal.agents.verify.context import ContextBuilder
from src.applications.tillegal.agents.verify.contracts import VerifyError, VerifyLimits
from src.applications.tillegal.agents.verify.semantic import resolve_quote
from src.framework.llm.providers.gemini_adapter import GeminiProviderError
from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget

DIR = Path(__file__).resolve().parent
DS_PATH = DIR / "vi_legal_verify_50_v1_1.json"
OUT_PATH = DIR / "results" / "v2_batch_5claims.json"

BATCH_ADDENDUM = """

CHẾ ĐỘ ĐÁNH GIÁ THEO LÔ (BATCH 5 CLAIMS):
- Bạn nhận một mảng gồm đúng 5 claim độc lập trong trường `claims`.
- Đánh giá ĐỘC LẬP từng claim chỉ dựa trên `contexts` đi kèm chính claim đó (TUYỆT ĐỐI không lấy chéo ngữ cảnh giữa các claim khác nhau).
- Trả JSON dạng `{"results": [...]}` gồm đúng 5 phần tử, mỗi phần tử có đúng `claim_id` tương ứng:
  - Claim có 1 citation: trả `claim_id` và `pairs` (đúng 1 phần tử cho `R1`), không cần `joint`.
  - Claim có 2 citations: trả `claim_id`, `pairs` (đúng 2 phần tử cho `R1`, `R2`) và `joint`.
- Mọi phần tử `assessment` đều tuân thủ nghiêm ngặt thứ tự Evidence-First: `quotes -> slot_analysis -> missing_conditions -> explanation -> label` và giữ nguyên văn từng ký tự trong `quote` (giải thích ngắn gọn 1–2 câu để tiết kiệm dung lượng JSON).
"""


def make_stratified_batches(cases: list[dict], batch_size: int = 5, seed: int = 42) -> list[list[dict]]:
    rng = random.Random(seed)
    by_label: dict[str, list[dict]] = {lbl: [] for lbl in LABELS}
    for c in cases:
        by_label[c["gold_label"]].append(c)
    for lbl in LABELS:
        rng.shuffle(by_label[lbl])

    ordered: list[dict] = []
    # Interleave across labels so each batch gets a realistic mixture
    max_len = max(len(v) for v in by_label.values())
    for i in range(max_len):
        for lbl in LABELS:
            if i < len(by_label[lbl]):
                ordered.append(by_label[lbl][i])

    num_batches = len(cases) // batch_size
    batches: list[list[dict]] = [[] for _ in range(num_batches)]
    for idx, c in enumerate(ordered):
        batches[idx % num_batches].append(c)
    assert len(batches) == 10 and all(len(b) == 5 for b in batches)
    return batches


def batch_output_schema(claim_ids: list[str], citation_ids_union: list[str]) -> dict:
    assessment = WireAssessmentV2.model_json_schema()
    defs = assessment.pop("$defs", {})

    def inline(value):
        if isinstance(value, dict):
            if "$ref" in value:
                return inline(defs[value["$ref"].split("/")[-1]])
            return {k: inline(v) for k, v in value.items() if k != "title"}
        if isinstance(value, list):
            return [inline(v) for v in value]
        return value

    a = inline(assessment)
    ordered_keys = ["quotes", "slot_analysis", "missing_conditions", "explanation", "label"]
    a["properties"] = {k: a["properties"][k] for k in ordered_keys}
    a["required"] = ordered_keys

    item_schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["claim_id", "pairs"],
        "properties": {
            "claim_id": {"type": "string", "enum": claim_ids},
            "pairs": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["citation_id", "assessment"],
                    "properties": {
                        "citation_id": {"type": "string", "enum": citation_ids_union},
                        "assessment": a,
                    },
                },
            },
            "joint": a,
        },
    }
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["results"],
        "properties": {
            "results": {
                "type": "array",
                "items": item_schema,
            }
        },
    }


def prepare_claim_item(case: dict) -> tuple[dict, list[dict], tuple]:
    """Use exact native ContextBuilder so context_id and ContextBlocks match V1 identically."""
    summary, carrier, _ = build_native_bundle(case)
    bound = bind_native(summary, carrier)
    original = bound.summary()
    claim = deepcopy(original["claims"][0])
    claim["claim_id"] = case["case_id"]  # unique claim_id inside batch
    citations_map = {c["citation_id"]: c for c in original["citations"]}
    selected = [deepcopy(citations_map[r]) for r in claim["citation_ids"]]

    builder = ContextBuilder(reader=None, limits=VerifyLimits())
    contexts, _, _ = builder.build(deepcopy(claim), deepcopy(selected))

    projection = {
        "claim_id": case["case_id"],
        "original_text": claim["text"],
        "statement_type": claim.get("statement_type"),
        "citations": [{"citation_id": c["citation_id"], "evidence_id": c["evidence_id"]} for c in selected],
        "contexts": [
            {
                "context_id": c.context_id,
                "evidence_id": c.evidence_id,
                "citation_ids": list(c.original_citation_ids),
                "text": c.text,
                "origin": c.origin,
                "representation": c.representation,
                "completeness": c.completeness.outcome,
                "truncated": c.truncated,
            }
            for c in contexts
        ],
    }
    if claim.get("statement_type") == "application":
        plan = canonical_plan(bound.carrier())
        facts = plan.get("facts", [])
        valid = [f for f in facts if f["text"] == f["source_quote"] and f["source_quote"] in plan["original"]]
        projection["supplied_facts"] = [
            {**f, "source": "user_supplied", "independently_verified": False} for f in valid
        ]
        projection["supplied_facts_omitted"] = len(facts) - len(valid)
    return projection, selected, contexts


def validate_claim_result(
    case: dict, item: dict | None, selected: list[dict], contexts: tuple, batch_meta: dict
) -> dict:
    """Validate one claim from the batch reply using untouched `resolve_quote()`."""
    ids = [c["citation_id"] for c in selected]
    errors: list[dict] = []
    pair_labels: dict[str, str | None] = {rid: None for rid in ids}
    quote_resolutions: list[dict] = []
    missing_conditions: list[str] = []
    slots: dict[str, dict] = {}
    predicted_label: str | None = None
    explanation: str | None = None

    try:
        if not isinstance(item, dict):
            raise VerifyError("VERIFY_BATCH_CLAIM_MISSING")
        raw_pairs = item.get("pairs")
        if not isinstance(raw_pairs, list) or len(raw_pairs) != len(ids):
            raise VerifyError("VERIFY_SEMANTIC_PAIR_COVERAGE")

        def parse_one(a, scope_rid=None):
            wire = WireAssessmentV2.model_validate(a)
            if any(not x.strip() or len(x) > 500 for x in wire.missing_conditions):
                raise VerifyError("VERIFY_SEMANTIC_GAP_LIMIT")
            quotes = tuple(resolve_quote(q, contexts, scope_rid) for q in wire.quotes)
            for q in quotes:
                quote_resolutions.append(
                    {"scope": scope_rid or "joint", "resolution": q.resolution, "quote_len": len(q.quote)}
                )
            if any(q.resolution != "RESOLVED" for q in quotes):
                reason = next(q.resolution for q in quotes if q.resolution != "RESOLVED")
                raise VerifyError("VERIFY_QUOTE_" + reason)
            return wire

        seen: set[str] = set()
        parsed_pairs: dict[str, WireAssessmentV2] = {}
        for p in raw_pairs:
            if not isinstance(p, dict) or set(p) != {"citation_id", "assessment"}:
                raise VerifyError("VERIFY_SEMANTIC_SHAPE")
            rid = p["citation_id"]
            if rid not in ids or rid in seen:
                raise VerifyError("VERIFY_SEMANTIC_ID_SET")
            seen.add(rid)
            w = parse_one(p["assessment"], rid)
            parsed_pairs[rid] = w
            pair_labels[rid] = w.label
            slots[rid] = w.slot_analysis.model_dump()
            missing_conditions.extend(w.missing_conditions)

        if len(ids) > 1:
            if "joint" not in item or not isinstance(item["joint"], dict):
                raise VerifyError("VERIFY_SEMANTIC_SHAPE")
            jw = parse_one(item["joint"], None)
            predicted_label = jw.label
            explanation = jw.explanation
            slots["joint"] = jw.slot_analysis.model_dump()
            missing_conditions.extend(jw.missing_conditions)
        else:
            w = parsed_pairs[ids[0]]
            predicted_label = w.label
            explanation = w.explanation
    except VerifyError as exc:
        errors.append({"code": exc.code, "stage": "batch_verify"})
        predicted_label = None
    except (ValidationError, ValueError, KeyError, TypeError):
        errors.append({"code": "VERIFY_INVALID_SEMANTIC_OUTPUT", "stage": "batch_verify"})
        predicted_label = None

    return {
        "case_id": case["case_id"],
        "gold_label": case["gold_label"],
        "error_subtype": case["error_subtype"],
        "statement_type": case["statement_type"],
        "predicted_label": predicted_label,
        "pair_labels": pair_labels,
        "correct": predicted_label == case["gold_label"],
        "run_status": "ERROR" if errors else "COMPLETE",
        "overall_status": "UNVERIFIED",
        "verification_status": "UNVERIFIED",
        "content_supported": True if predicted_label == "SUPPORTED" else (None if predicted_label in {None, "INSUFFICIENT_CONTEXT"} else False),
        "quote_resolutions": quote_resolutions,
        "missing_conditions": list(dict.fromkeys(missing_conditions)),
        "explanation": explanation,
        "slot_analysis": slots or None,
        "errors": errors,
        "attempt_count": batch_meta["attempts"],
        "transient_retries": batch_meta["retries"],
        "batch_index": batch_meta["batch_index"],
        "requested_model": batch_meta["model"],
        "returned_model": batch_meta.get("returned_model"),
        "latency_ms": round(batch_meta["batch_latency_ms"] / 5.0, 1),
        "batch_latency_ms": round(batch_meta["batch_latency_ms"], 1),
        "prompt_tokens": batch_meta["per_claim_prompt_tokens"],
        "completion_tokens": batch_meta["per_claim_completion_tokens"],
        "total_tokens": batch_meta["per_claim_total_tokens"],
        "gold_rationale": case["gold_rationale"],
        "claim_text": case["claim_text"],
    }


async def run() -> None:
    load_dotenv(ROOT / ".env", override=False)
    api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
    if not api_key:
        raise SystemExit("ERROR: GOOGLE_API_KEY is required.")

    ds = json.loads(DS_PATH.read_text(encoding="utf-8"))
    cases = ds["cases"]
    batches = make_stratified_batches(cases, batch_size=5, seed=42)
    model = "gemini-3.5-flash-lite"

    all_records_by_id: dict[str, dict] = {}
    batch_summaries: list[dict] = []
    total_wall_started = perf_counter()
    total_llm_calls = 0
    total_prompt_tokens = 0
    total_completion_tokens = 0
    total_tokens = 0

    for b_idx, batch_cases in enumerate(batches, start=1):
        prepared = [prepare_claim_item(c) for c in batch_cases]
        projections = [p[0] for p in prepared]
        claim_ids = [c["case_id"] for c in batch_cases]
        cit_union = sorted({c["citation_id"] for p in prepared for c in p[1]})
        schema = batch_output_schema(claim_ids, cit_union)
        user_payload = json.dumps({"claims": projections}, ensure_ascii=False)

        raw_text = None
        parsed_map: dict[str, dict] = {}
        batch_error: str | None = None
        attempts = 0
        retries = 0
        usage: dict = {}
        returned_model = None
        b_started = perf_counter()

        for attempt in range(2):
            attempts += 1
            total_llm_calls += 1
            ledger_path = OUT_PATH.parent / ".ledgers" / f"v2_batch_{b_idx}_a{attempt}.json"
            ledger_path.parent.mkdir(parents=True, exist_ok=True)
            if ledger_path.exists():
                ledger_path.unlink()
            ledger = GenerationBudget(ledger_path, max_attempts=10)
            completion = BudgetedGeminiCompletion(
                SecretStr(api_key),
                ledger,
                stage="verify",
                timeout_seconds=90,
                max_input_tokens=12000,
                max_output_tokens=4096,
                audit_content=False,
            )
            try:
                raw_text = await completion(
                    model=model,
                    system=SYSTEM_V2 + BATCH_ADDENDUM,
                    user=user_payload,
                    schema=schema,
                )
                entries = ledger.entries()
                if entries:
                    usage = entries[-1].get("usage") or {}
                    returned_model = entries[-1].get("returned_model")
                parsed = strict_loads(raw_text, max_bytes=131072)
                if not isinstance(parsed, dict) or not isinstance(parsed.get("results"), list):
                    raise VerifyError("VERIFY_BATCH_SHAPE")
                parsed_map = {
                    r["claim_id"]: r for r in parsed["results"] if isinstance(r, dict) and isinstance(r.get("claim_id"), str)
                }
                if set(parsed_map.keys()) != set(claim_ids):
                    raise VerifyError("VERIFY_BATCH_COVERAGE")
                batch_error = None
                break
            except (GeminiProviderError, VerifyError, TimeoutError) as exc:
                batch_error = getattr(exc, "code", type(exc).__name__)
                if attempt == 0:
                    retries += 1
                    print(f"  [batch {b_idx} retry 1/1] err={batch_error}, sleeping 2s...", flush=True)
                    await asyncio.sleep(2.0)
                    continue
                break

        b_elapsed_ms = (perf_counter() - b_started) * 1000.0
        p_tok = int(usage.get("promptTokenCount") or 0)
        c_tok = int(usage.get("candidatesTokenCount") or 0)
        t_tok = int(usage.get("totalTokenCount") or (p_tok + c_tok))
        total_prompt_tokens += p_tok
        total_completion_tokens += c_tok
        total_tokens += t_tok

        b_meta = {
            "batch_index": b_idx,
            "model": model,
            "returned_model": returned_model,
            "attempts": attempts,
            "retries": retries,
            "batch_latency_ms": b_elapsed_ms,
            "per_claim_prompt_tokens": round(p_tok / 5),
            "per_claim_completion_tokens": round(c_tok / 5),
            "per_claim_total_tokens": round(t_tok / 5),
        }

        b_correct = 0
        b_quote_errs = 0
        for case, (_, selected, contexts) in zip(batch_cases, prepared):
            if batch_error is not None:
                rec = validate_claim_result(case, None, selected, contexts, b_meta)
                rec["errors"] = [{"code": batch_error, "stage": "batch_provider"}]
            else:
                rec = validate_claim_result(case, parsed_map.get(case["case_id"]), selected, contexts, b_meta)
            all_records_by_id[case["case_id"]] = rec
            if rec["correct"]:
                b_correct += 1
            if any(str(e.get("code", "")).startswith("VERIFY_QUOTE_") for e in rec["errors"]):
                b_quote_errs += 1

        batch_summaries.append(
            {
                "batch_index": b_idx,
                "case_ids": claim_ids,
                "correct": b_correct,
                "quote_errors": b_quote_errs,
                "batch_error": batch_error,
                "attempts": attempts,
                "batch_latency_ms": round(b_elapsed_ms, 1),
                "prompt_tokens": p_tok,
                "completion_tokens": c_tok,
                "total_tokens": t_tok,
            }
        )
        print(
            f"[Batch {b_idx:02d}/10] cases={claim_ids} ok={b_correct}/5 quote_errs={b_quote_errs} "
            f"lat={b_elapsed_ms:.1f}ms toks={t_tok} err={batch_error or '-'}",
            flush=True,
        )
        if b_idx < len(batches):
            await asyncio.sleep(0.8)

    total_wall_ms = (perf_counter() - total_wall_started) * 1000.0
    ordered_records = [all_records_by_id[c["case_id"]] for c in cases]
    metrics = compute_metrics(ordered_records)
    # Override exact token totals from batch sums (avoid rounding drift)
    rc = metrics["reliability_and_cost"]
    rc["total_prompt_tokens"] = total_prompt_tokens
    rc["total_completion_tokens"] = total_completion_tokens
    rc["total_tokens"] = total_tokens
    rc["avg_tokens_per_case"] = round(total_tokens / len(cases), 1)
    rc["total_llm_calls"] = total_llm_calls
    rc["total_wall_clock_ms"] = round(total_wall_ms, 1)
    rc["avg_latency_per_claim_ms"] = round(sum(b["batch_latency_ms"] for b in batch_summaries) / len(cases), 1)
    rc["mean_batch_latency_ms"] = round(sum(b["batch_latency_ms"] for b in batch_summaries) / len(batch_summaries), 1)

    payload = {
        "run_meta": {
            "run_name": "Exp 3: V2_Batch (5 Claims/Call, Evidence-First + Slot-Diff)",
            "dataset_id": ds["dataset_id"],
            "model": model,
            "prompt_version": "verify-semantic-v2-batch5",
            "batch_size": 5,
            "seed": 42,
            "resolve_source": False,
            "completed_at": datetime.now(UTC).isoformat(),
        },
        "metrics": metrics,
        "batches": batch_summaries,
        "results": ordered_records,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    fc = metrics["five_class"]
    bs = metrics["binary_defect_strict_excl_insufficient"]
    print(
        f"\nV2_Batch DONE (50 cases, {total_llm_calls} LLM calls, wall={total_wall_ms/1000:.1f}s) | "
        f"Macro-F1={fc['macro_f1']:.4f} | Acc={fc['accuracy']:.4f} | FAR={bs['far']:.4f} | "
        f"FRR={bs['frr']:.4f} | QuoteFail={rc['quote_failure_rate']:.4f} | AvgTok={rc['avg_tokens_per_case']}"
    )


if __name__ == "__main__":
    asyncio.run(run())
