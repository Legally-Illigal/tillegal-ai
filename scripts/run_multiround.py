"""Explicit multi-round CLI. Fixture by default; live requires --allow-live. Never pushes."""

import argparse
import asyncio
import json
import math
import os
import sys
from datetime import date
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--allow-live", action="store_true")
    cli.add_argument("--with-verify", action="store_true")
    cli.add_argument("--check-temporal", action="store_true", help="Compare stored dates; no implicit legal proof")
    cli.add_argument(
        "--expand-verify-context", action="store_true", help="Opt in to separate accumulated-context assessment"
    )
    cli.add_argument("--repair-mode", action="store_true", help="Opt in to bounded post-Verify recovery")
    cli.add_argument("--max-draft-revisions", type=int, default=1)
    cli.add_argument("--max-post-verify-searches", type=int, default=1)
    cli.add_argument("--max-verify-retries", type=int, default=1)
    cli.add_argument("--verify-resolve-source", action="store_true")
    cli.add_argument("--question")
    cli.add_argument("--as-of-date", type=date.fromisoformat)
    cli.add_argument("--env-file", type=Path, default=ROOT / ".env")
    cli.add_argument("--max-search-rounds", type=int, default=3)
    cli.add_argument("--max-judge-retries", type=int, default=1)
    cli.add_argument("--max-summary-retries", type=int, default=1)
    cli.add_argument("--no-progress-patience", type=int, default=2)
    cli.add_argument("--timeout-seconds", type=float, default=240)
    cli.add_argument("--output-root", type=Path, default=ROOT / "tmp/multiround-runs")
    return cli


def build_live(args, config, audit_sink):
    # Only reached after explicit live opt-in. Importing/help/fixture never reads .env.
    from dotenv import load_dotenv
    from pydantic import SecretStr

    from src.applications.tillegal.agents.query.refine import QueryRefiner
    from src.applications.tillegal.agents.search.agent import SearchOptions
    from src.core.config import load_settings
    from src.multi_round_bootstrap import create_multi_round_workflow
    from src.query_search_bootstrap import create_query_search

    if str(ROOT / "scripts") not in sys.path:
        sys.path.insert(0, str(ROOT / "scripts"))
    from live_gemini_judge import wire_schema

    from src.applications.tillegal.agents.judge.schemas import OUTPUT_SCHEMA
    from src.applications.tillegal.agents.response.schemas import LLM_OUTPUT_SCHEMA
    from src.applications.tillegal.owner_loop_provider import OwnerLoopProvider
    from src.framework.llm.providers.gemini_adapter import GeminiStructuredCompletion

    load_dotenv(args.env_file, override=False)
    if any(not os.getenv(name, "").strip() for name in ["GOOGLE_API_KEY", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"]):
        raise ValueError("MULTI_ROUND_CONFIGURATION_REQUIRED")
    pipeline = create_query_search(
        load_settings(environ=os.environ).supabase,
        SearchOptions(mode="bm25", top_k=3, as_of_date=args.as_of_date, allowed_usage_policies=("EXPERIMENTAL_ONLY",)),
        semantic_mode="gemini",
        timeout_seconds=30,
    )
    query = pipeline.query_agent
    loop = asyncio.get_running_loop()
    key = SecretStr(os.environ["GOOGLE_API_KEY"])
    verify_agent = None
    if args.with_verify:
        from src.applications.tillegal.agents.verify.agent import VerifyAgent
        from src.applications.tillegal.agents.verify.context import ContextBuilder
        from src.applications.tillegal.agents.verify.semantic import GeminiSemanticVerifier
        from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget

        reader = None
        if args.verify_resolve_source:
            from src.integrations.database.repositories.verify_read_repository import VerifyReadRepository

            if not os.getenv("DATABASE_URL"):
                raise ValueError("VERIFY_DATABASE_URL_REQUIRED")
            reader = VerifyReadRepository(SecretStr(os.environ["DATABASE_URL"]))
        agent_type = VerifyAgent
        if args.expand_verify_context:
            from src.applications.tillegal.agents.verify.expanded import AccumulatedVerifyAgent

            agent_type = AccumulatedVerifyAgent
        if args.check_temporal:
            from src.applications.tillegal.agents.verify.temporal_report import (
                TemporalAccumulatedVerifyAgent,
                TemporalVerifyAgent,
            )

            agent_type = TemporalAccumulatedVerifyAgent if args.expand_verify_context else TemporalVerifyAgent
        verify_agent = agent_type(
            GeminiSemanticVerifier(
                BudgetedGeminiCompletion(key, GenerationBudget(args.run_folder / "verify/budget.json")),
                os.getenv("VERIFY_GEMINI_MODEL") or query.model,
                loop=loop,
            ),
            context_builder=ContextBuilder(reader),
            mode="live",
        )
    search_planner = None
    if args.repair_mode:
        from src.applications.tillegal.agents.verify.repair_search import VerifySearchPlanner

        search_planner = VerifySearchPlanner(query.complete, query.model, timeout_seconds=query.timeout_seconds)
    return create_multi_round_workflow(
        pipeline,
        judge_provider=OwnerLoopProvider(
            GeminiStructuredCompletion(key, timeout_seconds=90, max_output_tokens=8192),
            os.getenv("JUDGE_GEMINI_MODEL") or query.model,
            loop,
            OUTPUT_SCHEMA,
            wire_schema(OUTPUT_SCHEMA),
        ),
        summary_provider=OwnerLoopProvider(
            GeminiStructuredCompletion(key, timeout_seconds=90, max_output_tokens=8192),
            os.getenv("SUMMARY_GEMINI_MODEL") or query.model,
            loop,
            LLM_OUTPUT_SCHEMA,
            wire_schema(LLM_OUTPUT_SCHEMA),
        ),
        refiner=QueryRefiner(query.complete, query.model, timeout_seconds=query.timeout_seconds),
        config=config,
        audit_sink=audit_sink,
        allow_live=True,
        verify_agent=verify_agent,
        recovery_config=args.recovery_config,
        search_planner=search_planner,
    )


async def execute(args):
    from src.applications.tillegal.graphs.multi_round import MultiRoundConfig
    from src.framework.runtime.execution_context import ExecutionContext

    config = MultiRoundConfig(
        max_search_rounds=args.max_search_rounds,
        max_judge_retries=args.max_judge_retries,
        max_summary_retries=args.max_summary_retries,
        no_progress_patience=args.no_progress_patience,
    )
    args.recovery_config = None
    if args.repair_mode:
        from src.applications.tillegal.graphs.recovery import RecoveryConfig

        args.recovery_config = RecoveryConfig(
            max_draft_revisions=args.max_draft_revisions,
            max_post_verify_searches=args.max_post_verify_searches,
            max_verify_retries=args.max_verify_retries,
        )
    run_id = "multi-" + uuid4().hex
    folder = args.output_root / run_id
    folder.mkdir(parents=True, exist_ok=False)
    args.run_folder = folder
    (folder / "run.log").write_text(
        json.dumps(
            {
                "event": "started",
                "run_id": run_id,
                "verify_enabled": args.with_verify,
                "repair_enabled": args.repair_mode,
            }
        )
        + "\n",
        encoding="utf-8",
    )
    sequence = 0

    async def audit_sink(event):
        nonlocal sequence
        sequence += 1
        number = sequence
        detached = json.dumps(event, ensure_ascii=False, indent=2)

        def write():
            # A unique sequence plus round/stage/attempt keeps all earlier events.
            target = folder / f"{number:04d}-{event['stage']}-{event['phase']}.json"
            target.write_text(detached + "\n", encoding="utf-8")
            with (folder / "run.log").open("a", encoding="utf-8") as handle:
                handle.write(
                    json.dumps(
                        {
                            k: event[k]
                            for k in ("at", "request_id", "run_id", "stage", "phase", "round_id", "attempt_id", "code")
                            if k in event
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )

        await asyncio.to_thread(write)

    if args.allow_live:
        workflow = build_live(args, config, audit_sink)
        question = args.question
    else:
        if args.check_temporal:
            from examples.verify_temporal_offline import fixture_temporal_workflow

            def fixture_workflow(**kwargs):
                return fixture_temporal_workflow(
                    recovery_config=args.recovery_config, expanded=args.expand_verify_context, **kwargs
                )
        elif args.expand_verify_context:
            from examples.orchestrator_context_offline import fixture_context_workflow

            def fixture_workflow(**kwargs):
                return fixture_context_workflow(recovery_config=args.recovery_config, **kwargs)
        elif args.repair_mode:
            from examples.orchestrator_recovery_offline import fixture_recovery_workflow

            def fixture_workflow(**kwargs):
                return fixture_recovery_workflow(recovery_config=args.recovery_config, **kwargs)
        elif args.with_verify:
            from examples.orchestrator_verify_offline import fixture_verified_workflow as fixture_workflow
        else:
            from examples.orchestrator_multiround_offline import fixture_workflow

        workflow, question, *_ = fixture_workflow(config=config, audit_sink=audit_sink)
    try:
        result = await workflow.execute(
            question, ExecutionContext(run_id=run_id, request_id=run_id), timeout_seconds=args.timeout_seconds
        )
    except BaseException as error:
        code = (
            "QA_CANCELLED"
            if isinstance(error, asyncio.CancelledError)
            else "QA_TIMEOUT"
            if isinstance(error, TimeoutError)
            else "QA_RUN_FAILED"
        )
        (folder / "failure.json").write_text(json.dumps({"code": code}), encoding="utf-8")
        raise
    (folder / "output.json").write_text(result.model_dump_json(indent=2) + "\n", encoding="utf-8")
    from src.applications.tillegal.agents.response.renderer import render_display_response

    readable = (
        (result.summary_output.get("display_response") or render_display_response(result.summary_output))
        if result.summary_output
        else (
            "Cần bổ sung thông tin: " + result.clarification
            if result.clarification
            else "Chưa thể tạo câu trả lời do lỗi xử lý."
        )
    )
    report = result.verification_report
    if report is not None:
        from src.applications.tillegal.agents.verify.integration import display_report

        readable += "\n\n" + display_report(report)
        verify_folder = folder / "verify"
        verify_folder.mkdir(exist_ok=True)
        for name, value in {
            "input": {
                "summary": result.summary_output,
                "carrier": result.judge_carrier,
                **({"context_pack": report["context_pack"]} if "context_pack" in report else {}),
            },
            **(
                {"context_pack": report["context_pack"], "binding": report["binding"]}
                if "context_pack" in report
                else {}
            ),
            "report": report,
            "telemetry": result.verify_telemetry,
        }.items():
            (verify_folder / (name + ".json")).write_text(
                json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8"
            )
    if result.recovery_info is not None:
        recovery_folder = folder / "recovery"
        recovery_folder.mkdir(exist_ok=False)
        (recovery_folder / "summary.json").write_text(
            json.dumps({k: v for k, v in result.recovery_info.items() if k != "history"}, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        for index, snapshot in enumerate(result.recovery_info["history"], 1):
            target = recovery_folder / f"{index:02d}"
            target.mkdir()
            for name, value in snapshot.items():
                (target / (name + ".json")).write_text(
                    json.dumps(value, ensure_ascii=False, indent=2), encoding="utf-8"
                )
        readable += "\n\nKhắc phục có giới hạn\n• Đã kết thúc các thao tác khắc phục khả dụng trong ngân sách."
        readable += "\n• Kết quả cuối vẫn giữ các giới hạn và nhãn kiểm chứng nêu trên."
        context_stops = {
            "SOURCE_UNAVAILABLE_NO_REPLACEMENT": (
                "Không truy cập được nguồn; hệ thống giữ nguyên trích dẫn và không tìm nguồn thay thế. "
                "Chưa thể xác nhận phần nội dung phụ thuộc nguồn này."
            ),
            "NO_NEW_ELIGIBLE_VERIFY_CONTEXT": (
                "Không có ngữ cảnh mới đủ điều kiện về nguồn, snapshot và cấu trúc để kiểm chứng lại."
            ),
            "EXPANDED_SUPPORT_CITATION_ATTRIBUTION_UNRESOLVED": (
                "Ngữ cảnh bổ sung hỗ trợ nội dung; citation gốc vẫn chưa hỗ trợ đầy đủ và chưa được tự sửa."
            ),
        }
        if result.recovery_info["stop_reason"] in context_stops:
            readable += "\n• " + context_stops[result.recovery_info["stop_reason"]]

    (folder / "telemetry.json").write_text(
        json.dumps(
            {
                "run_id": result.run_id,
                "counters": result.counters.model_dump(),
                "verify": result.verify_telemetry,
                **(
                    {"recovery": {k: v for k, v in result.recovery_info.items() if k != "history"}}
                    if result.recovery_info is not None
                    else {}
                ),
                "verification_status": result.verification_status,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    with (folder / "run.log").open("a", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "event": "finished",
                    "run_id": result.run_id,
                    "trace": result.trace,
                    "verification_status": result.verification_status,
                }
            )
            + "\n"
        )
    (folder / "display.txt").write_text(readable + "\n", encoding="utf-8")
    print(readable)
    print(
        json.dumps(
            {
                "workflow_status": result.workflow_status,
                "stop_reason": result.stop_reason,
                "counters": result.counters.model_dump(),
                "errors": result.errors,
                "query_diagnostics": result.query_diagnostics,
                "summary_http_status": (result.summary_telemetry.get("provider") or {}).get("http_status"),
                "judge_http_status": ((result.judge_carrier or {}).get("telemetry", {}).get("provider") or {}).get(
                    "http_status"
                ),
                "artifacts": str(folder.resolve()),
            }
        )
    )
    return 1 if result.workflow_status == "ERROR" else 0


def main(argv=None):
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    cli = parser()
    args = cli.parse_args(argv)
    if args.check_temporal and not args.with_verify:
        cli.error("--check-temporal requires --with-verify")
    if args.expand_verify_context and not args.with_verify:
        cli.error("--expand-verify-context requires --with-verify")
    if args.repair_mode and not args.with_verify:
        cli.error("--repair-mode requires --with-verify")
    if args.verify_resolve_source and not (args.with_verify and args.allow_live):
        cli.error("--verify-resolve-source requires --with-verify --allow-live")
    if args.allow_live and (not args.question or not args.question.strip() or args.as_of_date is None):
        cli.error("live requires --question and --as-of-date")
    if not args.allow_live and args.question is not None:
        cli.error("fixture uses its synthetic question; custom questions require --allow-live")
    if not math.isfinite(args.timeout_seconds) or args.timeout_seconds <= 0:
        cli.error("--timeout-seconds must be finite and positive")
    try:
        return asyncio.run(execute(args))
    except KeyboardInterrupt:
        print("QA_INTERRUPTED", file=sys.stderr)
        return 130
    except Exception:
        print("QA_RUN_FAILED: inspect safe diagnostics and configuration", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    raise SystemExit(main())
