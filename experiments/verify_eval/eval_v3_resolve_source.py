"""Exp 2 — V3_ResolveSource: Evaluate VerifyReadRepository DB context expansion with V1.

Uses the exact untouched `VerifyReadRepository`, `ContextBuilder`, `VerifyAgent`, and
`EvidenceFirstSemanticVerifier` (`verify-semantic-v2`, `gemini-3.5-flash-lite`) on 12
selected cases from `vi_legal_verify_50_v1_1.json`:
  - 8 INSUFFICIENT_CONTEXT cases (VLV-43..VLV-50)
  - 4 control cases (VLV-02, VLV-41, VLV-27, VLV-13)

Saves results to `experiments/verify_eval/results/v3_resolve_source.json`.
Never modifies production code and never prints secrets.
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv
from pydantic import SecretStr

from experiments.verify_eval.eval_verify import TRANSIENT_CODES, build_native_bundle, extract_case_record
from experiments.verify_eval.verify_v1_semantic import EvidenceFirstSemanticVerifier
from src.applications.tillegal.agents.verify.agent import VerifyAgent
from src.applications.tillegal.agents.verify.context import ContextBuilder
from src.applications.tillegal.agents.verify.contracts import VerifyLimits
from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget
from src.integrations.database.repositories.verify_read_repository import VerifyReadRepository

DIR = Path(__file__).resolve().parent
DS_PATH = DIR / "vi_legal_verify_50_v1_1.json"
V1_PATH = DIR / "results" / "v1_v1_1_flash_lite.json"
OUT_PATH = DIR / "results" / "v3_resolve_source.json"

TARGET_IDS = (
    "VLV-43",  # I1 same-article (Điều 20)
    "VLV-44",  # I1 same-article (Điều 29)
    "VLV-45",  # I1 same-article (Điều 42)
    "VLV-46",  # I1 cross-article (Điều 26 -> Điều 25)
    "VLV-47",  # I2 truncated (NĐ 65 Điều 12)
    "VLV-48",  # I2 truncated (NĐ 65 Điều 14)
    "VLV-49",  # I2 truncated (NĐ 65 Điều 31)
    "VLV-50",  # I2 truncated (Luật SHTT Điều 25)
    "VLV-02",  # Control S1 (colon ending, regressed in V1)
    "VLV-41",  # Control N2 (colon ending, regressed in V1)
    "VLV-27",  # Control P1 (omitted exception)
    "VLV-13",  # Control C1 (numeric flip)
)


async def run() -> None:
    load_dotenv(ROOT / ".env", override=False)
    api_key = os.environ.get("GOOGLE_API_KEY", "").strip()
    dsn = os.environ.get("DATABASE_URL", "").strip()
    if not api_key or not dsn:
        raise SystemExit("ERROR: GOOGLE_API_KEY and DATABASE_URL are required.")

    ds = json.loads(DS_PATH.read_text(encoding="utf-8"))
    case_map = {c["case_id"]: c for c in ds["cases"]}
    v1_data = json.loads(V1_PATH.read_text(encoding="utf-8"))
    v1_map = {r["case_id"]: r for r in v1_data["results"]}

    loop = asyncio.get_running_loop()
    model = "gemini-3.5-flash-lite"
    results: list[dict] = []

    for idx, cid in enumerate(TARGET_IDS, start=1):
        case = case_map[cid]
        v1_rec = v1_map[cid]
        summary, carrier, _ = build_native_bundle(case)

        # Probe real VerifyReadRepository state (read-only) for diagnostic transparency
        probe_repo = VerifyReadRepository(SecretStr(dsn), deadline_seconds=10)
        probe_row = probe_repo.resolve(summary["citations"])["R1"]
        db_state = probe_row["state"]

        transient_retries = 0
        backoffs = (2.0, 4.0)
        rec = None
        report = None
        for retry_idx in range(3):
            ledger_path = OUT_PATH.parent / ".ledgers" / f"v3_{cid}_r{retry_idx}.json"
            ledger_path.parent.mkdir(parents=True, exist_ok=True)
            if ledger_path.exists():
                ledger_path.unlink()
            ledger = GenerationBudget(ledger_path, max_attempts=10)
            completion = BudgetedGeminiCompletion(
                SecretStr(api_key),
                ledger,
                stage="verify",
                timeout_seconds=60,
                max_input_tokens=12000,
                max_output_tokens=2048,
                audit_content=False,
            )
            repo = VerifyReadRepository(SecretStr(dsn), deadline_seconds=10)
            agent = VerifyAgent(
                EvidenceFirstSemanticVerifier(completion, model=model, loop=loop),
                context_builder=ContextBuilder(reader=repo),
                limits=VerifyLimits(draft_timeout_seconds=180),
                mode="live",
                max_concurrency=1,
            )
            started = perf_counter()
            report = await asyncio.to_thread(agent.verify, summary, carrier)
            elapsed_ms = (perf_counter() - started) * 1000.0
            rec = extract_case_record(case, report, elapsed_ms, transient_retries=transient_retries)
            err_codes = {e.get("code") for e in rec["errors"]}
            if (
                rec["predicted_label"] is None
                and err_codes
                and err_codes <= TRANSIENT_CODES
                and retry_idx < 2
            ):
                transient_retries += 1
                await asyncio.sleep(backoffs[retry_idx])
                continue
            break

        assert rec is not None and report is not None
        manifest = report.get("context_manifest", [])
        cited_blocks = [b for b in manifest if b.get("origin") == "cited"]
        expanded_blocks = [b for b in manifest if b.get("origin") == "expanded"]
        cited_chars = sum(len(b.get("text", "")) for b in cited_blocks)
        expanded_chars = sum(len(b.get("text", "")) for b in expanded_blocks)
        total_chars = cited_chars + expanded_chars

        # Extract concise preview of expanded text (up to 600 chars) for legal fact verification
        exp_joined = " | ".join(b.get("text", "").replace("\n", " ") for b in expanded_blocks)

        entry = {
            **rec,
            "v1_pred_no_db": v1_rec["predicted_label"],
            "v1_tokens_no_db": v1_rec["total_tokens"],
            "v1_latency_ms_no_db": v1_rec["latency_ms"],
            "db_resolve_state": db_state,
            "expanded_blocks_count": len(expanded_blocks),
            "cited_chars": cited_chars,
            "expanded_chars": expanded_chars,
            "total_context_chars": total_chars,
            "expanded_text_preview": exp_joined[:600],
        }
        results.append(entry)
        err_str = ",".join(e.get("code", "") for e in rec["errors"]) or "-"
        print(
            f"[{idx}/{len(TARGET_IDS)}] {cid} ({case['error_subtype']}) "
            f"db={db_state} exp_blocks={len(expanded_blocks)} chars={cited_chars}->{total_chars} "
            f"V1={v1_rec['predicted_label']} -> V3={rec['predicted_label']} "
            f"lat={rec['latency_ms']}ms toks={rec['total_tokens']} errs={err_str}",
            flush=True,
        )
        if idx < len(TARGET_IDS):
            await asyncio.sleep(0.8)

    payload = {
        "run_meta": {
            "run_name": "Exp 2: V3_ResolveSource (V1 + VerifyReadRepository)",
            "dataset_id": ds["dataset_id"],
            "model": model,
            "prompt_version": "verify-semantic-v2",
            "resolve_source": True,
            "total_cases": len(results),
            "completed_at": datetime.now(UTC).isoformat(),
        },
        "results": results,
    }
    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"\nSaved V3 results -> {OUT_PATH}")


if __name__ == "__main__":
    asyncio.run(run())
