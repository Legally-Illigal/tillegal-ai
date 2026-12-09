"""Live 2-case production smoke verification (VLV-27 & VLV-08) directly through src/ VerifyAgent."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path
from time import perf_counter

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")

ROOT = Path(__file__).resolve().parents[2]
DIR = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
if str(DIR) not in sys.path:
    sys.path.insert(0, str(DIR))

from pydantic import SecretStr

from eval_verify import build_native_bundle
from src.applications.tillegal.agents.verify.agent import VerifyAgent
from src.applications.tillegal.agents.verify.recovery_policy import propose_recovery
from src.applications.tillegal.agents.verify.semantic import PROMPT_VERSION, GeminiSemanticVerifier
from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget


def load_env() -> None:
    env_path = ROOT / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


def main() -> None:
    load_env()
    api_key = os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise RuntimeError("GOOGLE_API_KEY is not set")

    ds = json.loads((DIR / "vi_legal_verify_50_v1_1.json").read_text(encoding="utf-8"))
    by_id = {c["case_id"]: c for c in ds["cases"]}
    model = "gemini-3.5-flash-lite"

    print(f"Production VerifyAgent Live Smoke Check | PROMPT_VERSION={PROMPT_VERSION} | model={model}")
    print("=" * 88)

    all_ok = True
    for cid in ("VLV-27", "VLV-08"):
        case = by_id[cid]
        ledger = DIR / "results" / ".ledgers" / f"prod_live_smoke_{cid}.json"
        ledger.parent.mkdir(parents=True, exist_ok=True)
        if ledger.exists():
            ledger.unlink()

        completion = BudgetedGeminiCompletion(SecretStr(api_key), GenerationBudget(ledger))
        verifier = GeminiSemanticVerifier(completion, model=model)
        agent = VerifyAgent(verifier, mode="live")

        summary, carrier, _ = build_native_bundle(case)
        t0 = perf_counter()
        report = agent.verify(summary, carrier)
        elapsed_ms = (perf_counter() - t0) * 1000.0
        action = propose_recovery(report)

        cr = report["claim_reports"][0]
        pair_labels = {rid: p["semantic"]["label"] for rid, p in cr["pairs"].items()}
        joint_label = cr["joint"]["label"] if cr.get("joint") else None
        prompt_ver = cr["execution"].get("prompt_version")
        quotes_ok = all(
            q["resolution"] == "RESOLVED"
            for p in cr["pairs"].values()
            for q in p["semantic"]["quotes"]
        )
        if cr.get("joint"):
            quotes_ok = quotes_ok and all(q["resolution"] == "RESOLVED" for q in cr["joint"]["quotes"])

        print(f"Case {cid} ({case['error_subtype']}, gold={case['gold_label']}):")
        print(f"  prompt_version   : {prompt_ver}")
        print(f"  pair_labels      : {pair_labels}")
        print(f"  joint_label      : {joint_label}")
        print(f"  content_supported: {cr['content_supported']}")
        print(f"  quotes_resolved  : {quotes_ok}")
        print(f"  propose_recovery : {action.action} ({action.reason})")
        print(f"  latency_ms       : {elapsed_ms:.1f} ms")
        if cid == "VLV-27":
            mc = cr["pairs"]["R1"]["semantic"].get("missing_conditions", [])
            slots = cr["pairs"]["R1"]["semantic"].get("slot_analysis")
            print(f"  missing_conds    : {mc}")
            print(f"  slot_analysis    : {slots}")
            ok = (
                prompt_ver == "verify-semantic-v2"
                and pair_labels.get("R1") == "PARTIALLY_SUPPORTED"
                and quotes_ok
                and action.action == "SEARCH_MORE"
                and action.reason == "SEARCHABLE_CONTEXT_GAP"
            )
        else:
            slots_j = cr["joint"].get("slot_analysis") if cr.get("joint") else None
            print(f"  joint_slots      : {slots_j}")
            ok = (
                prompt_ver == "verify-semantic-v2"
                and joint_label == "SUPPORTED"
                and quotes_ok
                and action.action == "STOP"
                and action.reason == "NO_SUPPORTED_RECOVERY_ACTION"
            )
        print(f"  CHECK RESULT     : {'PASS' if ok else 'FAIL'}")
        print("-" * 88)
        all_ok = all_ok and ok

    if not all_ok:
        sys.exit(1)
    print("ALL PRODUCTION LIVE SMOKE CHECKS PASSED!")


if __name__ == "__main__":
    main()
