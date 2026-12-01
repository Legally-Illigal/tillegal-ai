# ruff: noqa: E402 -- Configure repository imports before official runtime modules.
"""Recorded trace or live execution using the existing official ConversationService and graph."""

import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import run_multiround as cli
from src.applications.tillegal.runtime_profile import build_live_workflow

E = ROOT / "docs/shared-supabase-integration/_evidence"


def build(args, config, audit_sink):
    async def progress(event):
        await audit_sink(event)
        print(f"[{event['stage'].upper()}] {event['phase']}", flush=True)

    workflow = build_live_workflow(
        args.profile,
        settings=args.settings,
        as_of_date=args.as_of_date,
        run_folder=args.run_folder,
        audit_sink=progress,
        allow_live=True,
        resolve_source=args.verify_resolve_source,
        conversation=True,
    )

    class Projection:
        async def execute(self, question, context, timeout_seconds):
            result = await workflow.execute(question, context, history=[], timeout_seconds=timeout_seconds)
            (args.run_folder / "conversation.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")
            return result.workflow_output

    return Projection()


def main():
    if "--replay" in sys.argv:
        folder = Path(sys.argv[sys.argv.index("--replay") + 1])
        print("RECORDED DEMONSTRATION — NOT A NEW LIVE EXECUTION")
        print((folder / "display.txt").read_text(encoding="utf-8"))
        output = json.loads((folder / "output.json").read_text(encoding="utf-8"))
        print(" → ".join(output["trace"]))
        for event in output.get("events", []):
            if event.get("phase") != "finished":
                continue
            value = event.get("output")
            print("\n[" + event["stage"].upper() + "] " + str(event.get("elapsed_seconds", "")))
            if isinstance(value, dict):
                selected = {
                    k: v
                    for k, v in value.items()
                    if k
                    in {
                        "plan",
                        "status",
                        "errors",
                        "judge_result",
                        "issue_checks",
                        "missing_items",
                        "answer_draft",
                        "stop_reason",
                        "new_queries",
                    }
                }
                print(json.dumps(selected or {"available_fields": list(value)}, ensure_ascii=False)[:1800])
        report = output.get("verification_report") or {}
        for claim in report.get("claim_reports", []):
            print("CLAIM:", claim["original_text"])
            for rid, pair in claim["pairs"].items():
                semantic = pair.get("semantic") or {}
                print(rid, semantic.get("label"), "quotes:", json.dumps(semantic.get("quotes", []), ensure_ascii=False))
            print("DIMENSIONS:", json.dumps(claim["dimensions"], ensure_ascii=False))
        return 0
    if "--allow-live" in sys.argv:
        from dotenv import load_dotenv
        from pydantic import SecretStr

        from src.integrations.database.repositories.verify_read_repository import audit_retrieval_functions

        env_path = Path(sys.argv[sys.argv.index("--env-file") + 1])
        load_dotenv(env_path, override=False)
        if not os.getenv("GOOGLE_API_KEY"):
            print("GOOGLE_API_KEY_REQUIRED")
            return 2
        os.environ["GEMINI_BUDGET_LEDGER"] = str(E / "task-generation-ledger.json")
        E.mkdir(parents=True, exist_ok=True)
        audit = audit_retrieval_functions(SecretStr(os.environ["DATABASE_URL"]))
        (E / "read_safety.json").write_text(json.dumps(audit, indent=2), encoding="utf-8")
        cli.build_live = build
    return cli.main()


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
