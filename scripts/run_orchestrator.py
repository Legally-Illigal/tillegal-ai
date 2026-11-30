"""Explicit live CLI for the production single-pass QA graph; no graph logic here."""

import argparse
import asyncio
import json
import os
import sys
from datetime import UTC, date, datetime
from pathlib import Path
from time import perf_counter
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def parser():
    result = argparse.ArgumentParser(description=__doc__)
    result.add_argument("--allow-live", action="store_true", help="Allow real Gemini API calls and corpus reads")
    result.add_argument("--env-file", type=Path, default=ROOT / ".env")
    result.add_argument("--question", help="Prompt interactively when omitted")
    result.add_argument("--as-of-date", type=date.fromisoformat, required=True)
    result.add_argument("--timeout-seconds", type=float, default=240)
    result.add_argument("--output-root", type=Path, default=ROOT / "tmp/orchestrator-online")
    return result


def build_workflow(args):
    # Support both python -m scripts.run_orchestrator and direct script invocation.
    for path in (ROOT, ROOT / "scripts"):
        if str(path) not in sys.path:
            sys.path.insert(0, str(path))
    from dotenv import load_dotenv
    from live_gemini_judge import LiveGeminiJudge
    from live_gemini_summary import LiveGeminiSummary
    from pydantic import SecretStr

    from src.applications.tillegal.agents.search.agent import SearchOptions
    from src.core.config import load_settings
    from src.qa_bootstrap import create_single_pass_workflow
    from src.query_search_bootstrap import create_query_search

    if not args.env_file.is_file():
        raise FileNotFoundError("ENV_FILE_NOT_FOUND")
    load_dotenv(args.env_file, override=False)
    required = ["GOOGLE_API_KEY", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"]
    missing = [name for name in required if not os.getenv(name, "").strip()]
    if missing:
        # Names only; never include settings or secret values in diagnostics.
        print("Missing configuration names: " + ", ".join(missing), file=sys.stderr)
        raise ValueError("MISSING_CONFIGURATION")
    pipeline = create_query_search(
        load_settings(environ=os.environ).supabase,
        SearchOptions(
            mode="bm25",
            top_k=3,
            as_of_date=args.as_of_date,
            allowed_usage_policies=("EXPERIMENTAL_ONLY",),
        ),
        semantic_mode="gemini",
        timeout_seconds=30,
    )
    key = SecretStr(os.environ["GOOGLE_API_KEY"])
    return create_single_pass_workflow(
        pipeline,
        judge_provider=LiveGeminiJudge(
            key, os.getenv("JUDGE_GEMINI_MODEL") or pipeline.query_agent.model, loop=asyncio.get_running_loop()
        ),
        summary_provider=LiveGeminiSummary(
            key, os.getenv("SUMMARY_GEMINI_MODEL") or pipeline.query_agent.model, loop=asyncio.get_running_loop()
        ),
        allow_live=True,
    )


def save_json(folder, name, value):
    (folder / (name + ".json")).write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def log_event(folder, event, **fields):
    record = {"at": datetime.now(UTC).isoformat(), "event": event, **fields}
    with (folder / "run.log").open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")


def save_artifacts(folder, result, elapsed):
    from src.applications.tillegal.agents.judge.adapter import AdaptedJudgeInput, NativeJudgeResult
    from src.applications.tillegal.agents.response.adapter import adapt_judge

    (folder / "output.json").write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
    carrier = result.judge_carrier
    if carrier:
        adapted = carrier["adapted"]
        save_json(folder, "02_query_output", adapted["native_context"]["plan"])
        native = adapted["native_context"]
        options = {k: native["requests"][0][k] for k in ("mode", "top_k", "as_of_date", "allowed_usage_policies")}
        save_json(folder, "03_search_input", {"plan": native["plan"], "options": options})
        save_json(folder, "04_search_output", native)
        save_json(folder, "05_judge_input", adapted["judge_input"])
        save_json(folder, "05b_identity_and_native_context", adapted)
        save_json(folder, "06_judge_output", carrier["judge_result"])
        save_json(folder, "07_judge_telemetry", carrier["telemetry"])
        if result.summary_output:
            value = adapt_judge(
                NativeJudgeResult(AdaptedJudgeInput(**adapted), carrier["judge_result"], carrier["telemetry"]),
                stop_reason=result.summary_output["stop_reason"],
            )
            save_json(folder, "08_summary_input", value)
    if result.summary_output:
        save_json(folder, "09_summary_output", result.summary_output)
        save_json(folder, "10_summary_telemetry", result.summary_telemetry)
    save_json(
        folder,
        "telemetry",
        {
            "run_id": result.run_id,
            "request_id": result.request_id,
            "elapsed_seconds": elapsed,
            "trace": result.trace,
            "workflow_status": result.workflow_status,
            "judge_status": result.judge_status,
            "summary_status": result.summary_output["status"] if result.summary_output else None,
            "stop_reason": result.stop_reason,
            "errors": result.errors,
            "judge": carrier["telemetry"] if carrier else None,
            "summary": result.summary_telemetry,
            "query_search_timing": "NOT_INSTRUMENTED",
        },
    )


def display_result(result):
    if result.summary_output:
        from src.applications.tillegal.agents.response.renderer import render_display_response

        summary = result.summary_output
        return summary.get("display_response") or render_display_response(summary)
    if result.clarification:
        return "Cần bổ sung thông tin\n\n" + result.clarification
    return "Chưa thể tạo câu trả lời do lỗi xử lý. Xem nhật ký để kiểm tra."


async def execute(args, workflow=None):
    from src.framework.runtime.execution_context import ExecutionContext

    run_id = "online-" + uuid4().hex
    folder = args.output_root / run_id
    folder.mkdir(parents=True, exist_ok=False)
    started = perf_counter()
    save_json(folder, "01_query_input", {"question": args.question, "as_of_date": args.as_of_date.isoformat()})
    log_event(folder, "started", run_id=run_id, retrieval_mode="bm25", top_k=3)
    print("Đang xử lý câu hỏi...", flush=True)
    try:
        workflow = workflow if workflow is not None else build_workflow(args)
        result = await workflow.execute(
            args.question,
            ExecutionContext(run_id=run_id, request_id=run_id),
            timeout_seconds=args.timeout_seconds,
        )
        save_artifacts(folder, result, perf_counter() - started)
        readable = display_result(result)
        (folder / "display.txt").write_text(readable + "\n", encoding="utf-8")
        log_event(
            folder,
            "finished",
            workflow_status=result.workflow_status,
            trace=result.trace,
            stop_reason=result.stop_reason,
            errors=result.errors,
        )
        print("\n" + readable)
        print("\nNhật ký và kết quả:", folder.resolve())
        return 1 if result.workflow_status == "ERROR" else 0
    except BaseException as error:
        # Never log raw exception messages, settings or provider bodies.
        code = "QA_TIMEOUT" if isinstance(error, TimeoutError) else "QA_RUN_FAILED"
        failure = {"code": code, "exception_type": type(error).__name__, "elapsed_seconds": perf_counter() - started}
        save_json(folder, "failure", failure)
        log_event(folder, "failed", **failure)
        print("Nhật ký lỗi:", folder.resolve(), file=sys.stderr)
        raise


def main(argv=None):
    cli = parser()
    args = cli.parse_args(argv)
    if not args.allow_live:
        cli.error("--allow-live is required; real API calls may incur charges")
    if not 0 < args.timeout_seconds < float("inf"):
        cli.error("--timeout-seconds must be finite and positive")
    if args.question is None:
        args.question = input("Question: ").strip()
    if not args.question.strip():
        cli.error("question must not be blank")
    try:
        return asyncio.run(execute(args))
    except TimeoutError:
        print("QA_TIMEOUT: graph wait ended; sync provider may still run until its I/O timeout.", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("QA_INTERRUPTED", file=sys.stderr)
        return 130
    except Exception as error:
        # Never render raw provider/config exceptions (may include keys or bodies).
        print(
            "QA_RUN_FAILED (" + type(error).__name__ + "). Check configuration and service availability.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
