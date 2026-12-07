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


def search_usage(result):
    """Count completed rounds, separately from recovery planning attempts."""
    total = result.counters.search_rounds_completed
    recovery = (result.recovery_info or {}).get("counters", {})
    verify = recovery.get("post_search_completed", 0)
    initial = min(total, 1)
    return {
        "initial": initial,
        "after_judge": total - initial - verify,
        "after_verify": verify,
        "total": total,
    }


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--allow-live", action="store_true")
    cli.add_argument("--full-profile", action="store_true", help="Explicitly use server feature profile")
    cli.add_argument("--with-verify", action="store_true")
    cli.add_argument("--check-temporal", action="store_true", help="Compare stored dates; no implicit legal proof")
    cli.add_argument(
        "--expand-verify-context", action="store_true", help="Opt in to separate accumulated-context assessment"
    )
    cli.add_argument("--repair-mode", action="store_true", help="Opt in to bounded post-Verify recovery")
    cli.add_argument("--max-draft-revisions", type=int, default=None)
    cli.add_argument("--max-post-verify-searches", type=int, default=None)
    cli.add_argument("--max-verify-retries", type=int, default=None)
    cli.add_argument("--verify-resolve-source", action="store_true")
    cli.add_argument("--question")
    cli.add_argument("--as-of-date", type=date.fromisoformat)
    cli.add_argument("--env-file", type=Path, default=ROOT / ".env")
    cli.add_argument(
        "--top-k",
        type=int,
        choices=range(1, 51),
        default=None,
        metavar="1..50",
        help="Results per Search subquery (live)",
    )
    cli.add_argument("--max-search-rounds", type=int, default=None)
    cli.add_argument("--max-judge-searches", type=int, default=None)
    cli.add_argument("--max-judge-retries", type=int, default=None)
    cli.add_argument("--max-summary-retries", type=int, default=None)
    cli.add_argument("--no-progress-patience", type=int, default=None)
    cli.add_argument("--timeout-seconds", type=float, default=None)
    cli.add_argument("--output-root", type=Path, default=ROOT / "tmp/multiround-runs")
    return cli


def build_live(args, config, audit_sink):
    from src.applications.tillegal.runtime_profile import build_live_workflow

    return build_live_workflow(
        args.profile,
        settings=args.settings,
        as_of_date=args.as_of_date,
        run_folder=args.run_folder,
        audit_sink=audit_sink,
        allow_live=args.allow_live,
        resolve_source=args.verify_resolve_source,
    )


async def execute(args):
    from src.applications.tillegal.graphs.multi_round import MultiRoundConfig
    from src.framework.runtime.execution_context import ExecutionContext

    config = MultiRoundConfig(
        max_search_rounds=args.max_search_rounds,
        max_judge_searches=args.max_judge_searches,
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
    live_search_usage = {"initial": 0, "after_judge": 0, "after_verify": 0, "total": 0}
    verify_phase = False

    async def audit_sink(event):
        nonlocal sequence, verify_phase
        if event["stage"] == "verify":
            verify_phase = True
        if event["stage"] == "search" and event["phase"] == "finished":
            owner = (
                "after_verify" if verify_phase else ("initial" if live_search_usage["total"] == 0 else "after_judge")
            )
            live_search_usage[owner] += 1
            live_search_usage["total"] += 1
            print("[Search] " + json.dumps(live_search_usage), flush=True)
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
    from src.applications.tillegal.graphs.display import render_workflow_display

    readable = render_workflow_display(result, temporal_enabled=args.check_temporal)
    report = result.verification_report
    if report is not None:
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
    (folder / "telemetry.json").write_text(
        json.dumps(
            {
                "run_id": result.run_id,
                "counters": result.counters.model_dump(),
                "search_usage": search_usage(result),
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
    print("Search usage: " + json.dumps(search_usage(result), ensure_ascii=False))
    print(
        json.dumps(
            {
                "workflow_status": result.workflow_status,
                "stop_reason": result.stop_reason,
                "counters": result.counters.model_dump(),
                "search_usage": search_usage(result),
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
    if args.timeout_seconds is not None and (not math.isfinite(args.timeout_seconds) or args.timeout_seconds <= 0):
        cli.error("--timeout-seconds must be finite and positive")
    if not args.full_profile and (
        (args.check_temporal or args.expand_verify_context or args.repair_mode) and not args.with_verify
    ):
        cli.error("Verify features require --with-verify")
    from src.applications.tillegal.runtime_profile import cli_profile
    from src.core.config import load_settings

    try:
        if args.allow_live:
            from dotenv import load_dotenv

            load_dotenv(args.env_file, override=False)
        args.settings = load_settings(environ=os.environ)
        args.profile = cli_profile(args.settings, args)
        for name in (
            "top_k",
            "max_search_rounds",
            "max_judge_searches",
            "max_judge_retries",
            "max_summary_retries",
            "no_progress_patience",
            "max_draft_revisions",
            "max_post_verify_searches",
            "max_verify_retries",
            "timeout_seconds",
        ):
            setattr(args, name, getattr(args.profile, name))
        args.with_verify = args.profile.verify_enabled
        args.expand_verify_context = args.profile.expand_verify_context
        args.check_temporal = args.profile.check_temporal
        args.repair_mode = args.profile.repair_enabled
    except Exception:
        print("QA_RUN_FAILED: invalid server/CLI profile configuration", file=sys.stderr)
        return 1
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
