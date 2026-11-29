"""Opt-in sequential five-agent composition using unchanged native agents and retrieval."""

import asyncio
import json
import os
from dataclasses import asdict
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from dotenv import load_dotenv
from pydantic import SecretStr, TypeAdapter

from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult, adapt_search
from src.applications.tillegal.agents.judge.agent import JudgeAgent
from src.applications.tillegal.agents.judge.schemas import OUTPUT_SCHEMA
from src.applications.tillegal.agents.judge.support import GenerationError
from src.applications.tillegal.agents.query.semantic import SemanticQueryAgent
from src.applications.tillegal.agents.response.adapter import adapt_judge
from src.applications.tillegal.agents.response.agent import SummaryAgent
from src.applications.tillegal.agents.response.schemas import LLM_OUTPUT_SCHEMA
from src.applications.tillegal.agents.search.agent import SearchOptions, SearchState, search
from src.applications.tillegal.agents.verify.agent import VerifyAgent
from src.applications.tillegal.agents.verify.context import ContextBuilder
from src.applications.tillegal.agents.verify.contracts import VerifyLimits
from src.applications.tillegal.agents.verify.semantic import DEFAULT_MODEL, GeminiSemanticVerifier
from src.core.config import load_settings
from src.framework.llm.providers.gemini_adapter import GeminiProviderError
from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget
from src.integrations.database.repositories.verify_read_repository import (
    VerifyReadRepository,
    audit_retrieval_functions,
)
from src.query_search_bootstrap import create_query_search


class BudgetedMessagesProvider:
    mode = "live"
    structured_output = True
    provider_name = "gemini"

    def __init__(self, completion, schema, model=DEFAULT_MODEL):
        self.completion = completion
        self.output_schema = schema
        self.model = model

    def generate(self, messages):
        try:
            return asyncio.run(
                self.completion(
                    model=self.model,
                    system=messages[0]["content"],
                    user=messages[1]["content"],
                    schema=self.output_schema,
                )
            )
        except GeminiProviderError as exc:
            raise GenerationError(exc.code) from None


def run_five_agent(args) -> int:
    load_dotenv(args.env_file.resolve(), override=False)
    args.out = args.out.resolve()
    if args.out.exists():
        print("VERIFY_OUTPUT_ALREADY_EXISTS")
        return 2
    args.out.mkdir(parents=True, exist_ok=False)
    started = perf_counter()
    timings = {}
    budget = None
    before = 0

    def save(name, value):
        with (args.out / (name + ".json")).open("x", encoding="utf-8") as file:
            json.dump(value, file, ensure_ascii=False, indent=2, default=str)
        print(name + " saved", flush=True)

    def finish(status, code=0, report=None):
        entries = budget.entries()[before:] if budget else []
        save(
            "15_run_result",
            {
                "status": status,
                "five_agent_completed": status == "FIVE_AGENT_COMPLETED",
                "retrieval_mode": "bm25",
                "stage_latency_seconds": timings,
                "latency_seconds": round(perf_counter() - started, 3),
                "new_generation_attempts": len(entries),
                "new_reserved_usd": sum(e["reserved_usd"] for e in entries),
                "known_estimated_cost_usd": sum(e.get("estimated_cost_usd") or 0 for e in entries),
                "unknown_cost_attempts": sum(e.get("estimated_cost_usd") is None for e in entries),
                "verify_run_status": report.get("run_status") if report else None,
                "verify_overall_status": report.get("overall_status") if report else None,
            },
        )
        return code

    try:
        for name in ("GOOGLE_API_KEY", "DATABASE_URL", "SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"):
            if not os.getenv(name):
                save("failure", {"code": name + "_REQUIRED"})
                return finish("CONFIGURATION_BLOCKED", 2)
        key = SecretStr(os.environ["GOOGLE_API_KEY"])
        dsn = SecretStr(os.environ["DATABASE_URL"])
        save("00_read_safety", audit_retrieval_functions(dsn))
        ledger = (
            args.budget_ledger or Path(args.repo) / "docs/verify-agent/implementation/_evidence/acceptance_ledger.json"
        )
        budget = GenerationBudget(ledger)
        before = len(budget.entries())

        def completion(stage, output=4096, input_tokens=8000):
            return BudgetedGeminiCompletion(
                key,
                budget,
                stage=stage,
                timeout_seconds=90 if stage != "verify" else 60,
                max_input_tokens=input_tokens,
                max_output_tokens=output,
                audit_content=True,
            )

        query = SemanticQueryAgent(complete=completion("query", 2048), model=DEFAULT_MODEL, timeout_seconds=95)
        options = SearchOptions(
            mode="bm25", top_k=3, as_of_date=args.as_of_date, allowed_usage_policies=("EXPERIMENTAL_ONLY",)
        )
        pipeline = create_query_search(
            load_settings(environ=os.environ).supabase, options, query_agent=query, timeout_seconds=60
        )
        save("01_query_input", {"question": args.question, "as_of_date": args.as_of_date.isoformat()})

        async def stages():
            t = perf_counter()
            plan = await pipeline.query_agent.understand(args.question)
            timings["query"] = round(perf_counter() - t, 3)
            save("02_query_output", plan)
            if plan.get("clarification"):
                return plan, None
            save("03_search_input", {"plan": plan, "options": options.model_dump(mode="json")})
            t = perf_counter()
            state = await search(plan, pipeline.retrieval, options)
            timings["search"] = round(perf_counter() - t, 3)
            save("04_search_output", TypeAdapter(SearchState).dump_python(state, mode="json", serialize_as_any=True))
            return plan, state

        plan, state = asyncio.run(stages())
        if state is None:
            return finish("QUERY_CLARIFICATION")
        if state["status"] != "COMPLETED" or state["completeness"] != "COMPLETE":
            return finish("SEARCH_NOT_COMPLETE", 1)
        texts = list(dict.fromkeys(request.query for request in state["requests"]))
        adapted = adapt_search(
            state,
            request_id=str(uuid4()),
            options=options,
            search_rounds_completed=1,
            query_history=[str(r.request_id) for r in state["responses"]],
            query_text_history=texts,
        )
        save("05_judge_input", adapted.judge_input)
        save("05b_identity_and_native_context", asdict(adapted))
        t = perf_counter()
        telemetry = {}
        result = JudgeAgent(BudgetedMessagesProvider(completion("judge"), OUTPUT_SCHEMA)).evaluate(
            adapted.judge_input, telemetry=telemetry
        )
        timings["judge"] = round(perf_counter() - t, 3)
        save("06_judge_output", result)
        save("07_judge_telemetry", telemetry)
        if result["status"] == "ERROR":
            return finish("JUDGE_ERROR", 1)
        carrier = NativeJudgeResult(adapted, result, telemetry)
        summary_input = adapt_judge(carrier)
        save("08_summary_input", summary_input)
        t = perf_counter()
        summary_meta = {}
        summary = SummaryAgent(BudgetedMessagesProvider(completion("summary"), LLM_OUTPUT_SCHEMA)).summarize(
            summary_input, telemetry=summary_meta
        )
        timings["summary"] = round(perf_counter() - t, 3)
        save("09_summary_output", summary)
        save("10_summary_telemetry", summary_meta)
        if summary["status"] == "ERROR":
            return finish("SUMMARY_ERROR", 1)
        save("11_verify_input", {"summary": summary, "carrier": asdict(carrier)})
        reader = VerifyReadRepository(dsn)
        limits = VerifyLimits(max_calls=args.verify_max_calls)
        verifier = VerifyAgent(
            GeminiSemanticVerifier(completion("verify", 2048, 4000)),
            context_builder=ContextBuilder(reader, limits),
            limits=limits,
            mode="live",
        )
        t = perf_counter()
        report = verifier.verify(summary, carrier)
        timings["verify"] = round(perf_counter() - t, 3)
        save("12_verify_report", report)
        save("13_verify_read_audit", reader.audit)
        save("14_generation_attempts", budget.entries()[before:])
        return finish("FIVE_AGENT_COMPLETED", 0 if report["run_status"] in {"COMPLETE", "SKIPPED"} else 1, report)
    except Exception as exc:
        save("failure", {"code": getattr(exc, "code", type(exc).__name__)})
        return finish("EXECUTION_BLOCKED", 1)
