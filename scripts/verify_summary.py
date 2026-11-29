# ruff: noqa: E402
"""Verify saved native Summary/carrier: offline, explicit fixture replay, or budgeted live Gemini."""

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.applications.tillegal.agents.verify.adapter import restore_carrier
from src.applications.tillegal.agents.verify.agent import VerifyAgent
from src.applications.tillegal.agents.verify.binding import strict_loads
from src.applications.tillegal.agents.verify.context import ContextBuilder
from src.applications.tillegal.agents.verify.contracts import VerifyError, VerifyLimits
from src.applications.tillegal.agents.verify.semantic import (
    DEFAULT_MODEL,
    FixtureSemanticVerifier,
    GeminiSemanticVerifier,
)


def create_live_verify(
    env_file: Path, ledger: Path, *, resolve_source=False, model=DEFAULT_MODEL, limits=None, audit_content=False
):
    from dotenv import load_dotenv
    from pydantic import SecretStr

    from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget
    from src.integrations.database.repositories.verify_read_repository import VerifyReadRepository

    load_dotenv(env_file, override=False)
    key = os.environ.get("GOOGLE_API_KEY")
    if not key:
        raise VerifyError("GOOGLE_API_KEY_REQUIRED")
    completion = BudgetedGeminiCompletion(
        SecretStr(key), GenerationBudget(ledger), stage="verify", audit_content=audit_content
    )
    reader = None
    if resolve_source:
        dsn = os.environ.get("DATABASE_URL")
        if not dsn:
            raise VerifyError("DATABASE_URL_REQUIRED")
        reader = VerifyReadRepository(SecretStr(dsn))
    limits = limits or VerifyLimits()
    return VerifyAgent(
        GeminiSemanticVerifier(completion, model),
        context_builder=ContextBuilder(reader, limits),
        limits=limits,
        mode="live",
    )


def main(argv=None):
    parser = argparse.ArgumentParser(__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--input", type=Path, help="Envelope with exactly summary and carrier keys")
    group.add_argument("--summary", type=Path, help="Saved actual Summary v2 JSON")
    parser.add_argument("--carrier", type=Path, help="NativeJudgeResult serialized with dataclasses.asdict")
    parser.add_argument("--mode", choices=["offline", "fixture", "live"], default="offline")
    parser.add_argument("--responses", type=Path, help="Fixture-only map: claim_id -> semantic reply")
    parser.add_argument("--resolve-source", action="store_true")
    parser.add_argument(
        "--audit-content", action="store_true", help="Explicitly save model request/response in local ledger"
    )
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--env-file", type=Path, default=ROOT / ".env")
    parser.add_argument(
        "--budget-ledger", type=Path, default=ROOT / "docs/verify-agent/implementation/_evidence/acceptance_ledger.json"
    )
    parser.add_argument("--max-calls", type=int, default=10)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.out.exists():
            raise VerifyError("VERIFY_OUTPUT_ALREADY_EXISTS")
        if args.mode != "fixture" and args.responses is not None:
            raise VerifyError("VERIFY_FIXTURES_NOT_ALLOWED_IN_MODE")
        if args.resolve_source and args.mode != "live":
            raise VerifyError("VERIFY_RESOLVER_REQUIRES_LIVE_MODE")
        if args.input:
            payload = strict_loads(args.input.read_bytes())
            if type(payload) is not dict or set(payload) != {"summary", "carrier"}:
                raise VerifyError("VERIFY_CLI_INPUT_SHAPE")
        else:
            payload = {
                "summary": strict_loads(args.summary.read_bytes()),
                "carrier": strict_loads(args.carrier.read_bytes()) if args.carrier else None,
            }
        carrier = restore_carrier(payload["carrier"]) if payload["carrier"] is not None else None
        limits = VerifyLimits(max_calls=args.max_calls)
        if args.mode == "live":
            agent = create_live_verify(
                args.env_file,
                args.budget_ledger,
                resolve_source=args.resolve_source,
                model=args.model,
                limits=limits,
                audit_content=args.audit_content,
            )
        elif args.mode == "fixture":
            if not args.responses:
                raise VerifyError("VERIFY_FIXTURE_RESPONSES_REQUIRED")
            agent = VerifyAgent(
                FixtureSemanticVerifier(strict_loads(args.responses.read_bytes())), mode="fixture", limits=limits
            )
        else:
            agent = VerifyAgent(limits=limits)
        report = agent.verify(payload["summary"], carrier)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with args.out.open("x", encoding="utf-8") as file:
            json.dump(report, file, ensure_ascii=False, indent=2)
        if args.resolve_source:
            audit = agent.context_builder.reader.audit
            with args.out.with_suffix(".read-audit.json").open("x", encoding="utf-8") as file:
                json.dump(audit, file, ensure_ascii=False, indent=2)
        print(
            json.dumps(
                {
                    "run_status": report["run_status"],
                    "overall_status": report["overall_status"],
                    "claims": len(report["claim_reports"]),
                    "attempts": report["execution"]["attempt_count"],
                }
            )
        )
        return 1 if report["run_status"] in {"ERROR", "PARTIAL"} else 0
    except Exception as exc:
        print(json.dumps({"error": getattr(exc, "code", type(exc).__name__)}))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
