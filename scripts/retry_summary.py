"""Replay only Summary from a saved multi-round run. Explicit live opt-in, no retrieval."""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def prepare(run_folder):
    from src.applications.tillegal.agents.judge.adapter import restore_judge_carrier
    from src.applications.tillegal.agents.response.adapter import adapt_judge

    saved = json.loads((run_folder / "output.json").read_text(encoding="utf-8"))
    carrier = restore_judge_carrier(saved["judge_carrier"])
    if carrier.judge_result["status"] == "ERROR":
        raise ValueError("REPLAY_REQUIRES_ASSESSED_JUDGE")
    reason = (saved.get("summary_output") or {}).get("stop_reason") or saved["stop_reason"]
    return adapt_judge(carrier, stop_reason=reason, draft_version=1), carrier.telemetry.get("model")


async def replay(value, provider, *, timeout_seconds=120):
    from src.applications.tillegal.agents.response.agent import SummaryAgent

    def generate():
        telemetry = {}
        result = SummaryAgent(provider).summarize(value, telemetry=telemetry)
        return result, telemetry

    async with asyncio.timeout(timeout_seconds):
        return await asyncio.to_thread(generate)


async def live(args, value, fallback_model):
    from dotenv import load_dotenv
    from pydantic import SecretStr

    from scripts.live_gemini_judge import wire_schema
    from src.applications.tillegal.agents.response.schemas import LLM_OUTPUT_SCHEMA
    from src.applications.tillegal.owner_loop_provider import OwnerLoopProvider
    from src.framework.llm.providers.gemini_adapter import GeminiStructuredCompletion

    load_dotenv(args.env_file, override=False)
    model = args.model or os.getenv("SUMMARY_GEMINI_MODEL") or fallback_model
    if not model or not os.getenv("GOOGLE_API_KEY", "").strip():
        raise ValueError("SUMMARY_CONFIGURATION_REQUIRED")
    provider = OwnerLoopProvider(
        GeminiStructuredCompletion(SecretStr(os.environ["GOOGLE_API_KEY"]), timeout_seconds=90, max_output_tokens=8192),
        model,
        asyncio.get_running_loop(),
        LLM_OUTPUT_SCHEMA,
        wire_schema(LLM_OUTPUT_SCHEMA),
    )
    result, telemetry = await replay(value, provider, timeout_seconds=args.timeout_seconds)
    folder = args.output_root / ("summary-" + uuid4().hex)
    folder.mkdir(parents=True, exist_ok=False)
    for name, data in [("input", value), ("output", result), ("telemetry", telemetry)]:
        (folder / (name + ".json")).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        json.dumps(
            {
                "status": result["status"],
                "error": result["error"],
                "http_status": (telemetry.get("provider") or {}).get("http_status"),
                "artifacts": str(folder.resolve()),
            }
        )
    )
    if result.get("display_response"):
        print(result["display_response"])
    return 1 if result["status"] == "ERROR" else 0


def main(argv=None):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--from-run", type=Path, required=True)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check-only", action="store_true")
    mode.add_argument("--allow-live", action="store_true")
    cli.add_argument("--env-file", type=Path, default=ROOT / ".env")
    cli.add_argument("--model")
    cli.add_argument("--timeout-seconds", type=float, default=120)
    cli.add_argument("--output-root", type=Path, default=ROOT / "tmp/summary-replays")
    args = cli.parse_args(argv)
    if not 0 < args.timeout_seconds < float("inf"):
        cli.error("timeout must be finite and positive")
    try:
        value, model = prepare(args.from_run)
        if args.check_only:
            print(
                json.dumps(
                    {
                        "summary_ready": True,
                        "request_id": value["request_id"],
                        "usable_evidence_count": len(value["judge_result"]["usable_evidence_ids"]),
                    }
                )
            )
            return 0
        return asyncio.run(live(args, value, model))
    except Exception:
        print("SUMMARY_REPLAY_FAILED: inspect configuration or saved carrier", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
