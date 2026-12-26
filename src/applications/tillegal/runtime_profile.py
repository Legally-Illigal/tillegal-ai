"""Shared server-owned configuration and owner-loop runtime composition. No import-time I/O."""

import asyncio
import os
from pathlib import Path

from src.core.config import OrchestratorSettings


def wire_schema(value):
    """Existing Judge/Summary wire projection, moved out of the demo script."""
    omitted = {
        "minLength",
        "maxLength",
        "minItems",
        "maxItems",
        "uniqueItems",
        "pattern",
        "format",
        "minimum",
        "maximum",
    }
    if isinstance(value, dict):
        return {k: wire_schema(v) for k, v in value.items() if k not in omitted}
    if isinstance(value, list):
        return [wire_schema(v) for v in value]
    return value


def profile_for_mode(profile, mode):
    """Regular users take the fast lean pipeline; lawyers keep the full workflow."""
    if mode not in {"single_agent", "multi_agent"}:
        raise ValueError("QA_WORKFLOW_MODE_INVALID")
    if mode == "single_agent":
        from src.core.config import lean_orchestrator

        return lean_orchestrator(profile)
    return profile


def graph_config(profile):
    from src.applications.tillegal.graphs.multi_round import MultiRoundConfig

    return MultiRoundConfig(
        **{
            k: getattr(profile, k)
            for k in (
                "max_search_rounds",
                "max_judge_searches",
                "max_judge_retries",
                "max_summary_retries",
                "no_progress_patience",
                "judge_context_pack_enabled",
                "judge_context_mode",
                "judge_batch_max_overlap_tokens",
                "judge_batch_max_cross_checks",
                "judge_batch_max_cross_requests",
            )
        }
    )


def recovery_config(profile):
    from src.applications.tillegal.graphs.recovery import RecoveryConfig

    return (
        RecoveryConfig(
            **{
                k: getattr(profile, k)
                for k in ("max_draft_revisions", "max_post_verify_searches", "max_verify_retries")
            }
        )
        if profile.repair_enabled
        else None
    )


def cli_profile(settings, args):
    fields = (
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
    )
    values = settings.orchestrator.model_dump()
    values.update({k: getattr(args, k) for k in fields if getattr(args, k, None) is not None})
    if not getattr(args, "full_profile", False):
        values.update(
            verify_enabled=args.with_verify,
            expand_verify_context=args.expand_verify_context,
            check_temporal=args.check_temporal,
            repair_enabled=args.repair_mode,
        )
    else:
        for flag, field in (
            ("with_verify", "verify_enabled"),
            ("expand_verify_context", "expand_verify_context"),
            ("check_temporal", "check_temporal"),
            ("repair_mode", "repair_enabled"),
        ):
            if getattr(args, flag):
                values[field] = True
    return OrchestratorSettings.model_validate(values)


def build_live_workflow(
    profile,
    *,
    settings,
    as_of_date,
    run_folder,
    audit_sink=None,
    allow_live=False,
    environ=None,
    resolve_source=False,
    conversation=False,
    retrieval_service=None,
):
    if not allow_live:
        raise ValueError("QA_LIVE_PROVIDER_OPT_IN_REQUIRED")
    env = os.environ if environ is None else environ
    from pydantic import SecretStr

    from src.applications.tillegal.agents.judge.schemas import OUTPUT_SCHEMA
    from src.applications.tillegal.agents.query.gemini import create_gemini_query_agent
    from src.applications.tillegal.agents.query.refine import QueryRefiner
    from src.applications.tillegal.agents.response.schemas import LLM_OUTPUT_SCHEMA
    from src.applications.tillegal.agents.search.agent import SearchOptions
    from src.applications.tillegal.owner_loop_provider import OwnerLoopProvider
    from src.multi_round_bootstrap import create_multi_round_workflow
    from src.query_search_bootstrap import create_query_search

    llm_provider = (env.get("LLM_PROVIDER") or "gemini").strip().lower()
    required_keys = ["SUPABASE_URL", "SUPABASE_SERVICE_ROLE_KEY"]
    required_keys.append("VIETTEL_API_KEY" if llm_provider == "viettel" else "GOOGLE_API_KEY")
    if any(not env.get(name, "").strip() for name in required_keys):
        raise ValueError("MULTI_ROUND_CONFIGURATION_REQUIRED")

    from src.applications.tillegal.agents.query.semantic import SemanticQueryAgent

    if llm_provider == "viettel":
        # Private-capacity OpenAI-compatible gateway: no generation pacing, no
        # Gemini budget ledger; agents inherit the configured gateway model.
        # Content audit mirrors BudgetedGeminiCompletion(audit_content=True): one
        # JSONL line per LLM call (prompt + raw response), under the bind-mounted
        # logs directory so runs stay inspectable from the host.
        from src.framework.llm.providers.viettel_adapter import ViettelStructuredCompletion

        audit_ledger = Path("logs") / "llm-audit" / f"{run_folder.name}.jsonl"

        def completion(stage, output=4096, inputs=8000):
            return ViettelStructuredCompletion(
                SecretStr(env["VIETTEL_API_KEY"]),
                base_url=env.get("VIETTEL_BASE_URL", ""),
                configured_model=env.get("VIETTEL_MODEL", ""),
                timeout_seconds=90 if stage != "verify" else 60,
                max_output_tokens=output,
                max_retries=int(env.get("VIETTEL_MAX_RETRIES", "1")),
                audit_content=True,
                audit_ledger=audit_ledger,
                stage=stage,
            )

        query_agent = SemanticQueryAgent(
            complete=completion("query"),
            model=env.get("VIETTEL_MODEL", ""),
            timeout_seconds=95,
        )
    else:
        from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget

        ledger = GenerationBudget(
            Path(env.get("GEMINI_BUDGET_LEDGER", run_folder / "generation-budget.json")), max_attempts=20
        )
        key = SecretStr(env["GOOGLE_API_KEY"])

        # Share pacing across agents and concurrent requests, including direct Judge.
        from src.framework.llm.providers.generation_pacing import SHARED_BATCH_PACER

        batch_pacer = SHARED_BATCH_PACER

        def completion(stage, output=4096, inputs=8000):
            return BudgetedGeminiCompletion(
                key,
                ledger,
                stage=stage,
                timeout_seconds=90 if stage != "verify" else 60,
                max_input_tokens=inputs,
                max_output_tokens=output,
                audit_content=True,
                generation_pacer=batch_pacer,
            )

        query_agent = create_gemini_query_agent(environ=env)
        query_agent = SemanticQueryAgent(complete=completion("query"), model=query_agent.model, timeout_seconds=95)
    options = SearchOptions(
        mode=profile.retrieval_mode,
        top_k=profile.top_k,
        as_of_date=as_of_date,
        allowed_usage_policies=("EXPERIMENTAL_ONLY",),
    )
    if retrieval_service is None:
        dense_path = Path(profile.dense_model_path) if profile.dense_model_path else None
        if profile.retrieval_mode == "hybrid" and dense_path is None:
            raise ValueError("ORCHESTRATOR_HYBRID_DENSE_MODEL_REQUIRED")
        rerank_config = None
        if profile.rerank_enabled:
            from src.applications.tillegal.retrieval.reranking_models import RerankConfig

            if not profile.rerank_model_path:
                raise ValueError("ORCHESTRATOR_RERANK_MODEL_PATH_REQUIRED")
            rerank_config = RerankConfig(
                enabled=True,
                # Keep in sync with bootstrap.py: halved to bound judge input growth.
                candidate_pool=10,
                model_path=Path(profile.rerank_model_path),
            )
        pipeline = create_query_search(
            settings.supabase,
            options,
            query_agent=query_agent,
            timeout_seconds=profile.retrieval_timeout_seconds,
            dense_model_path=dense_path,
            rerank_config=rerank_config,
            connect_timeout_seconds=profile.retrieval_connect_timeout_seconds,
            read_timeout_seconds=profile.retrieval_read_timeout_seconds,
            search_timeout_seconds=profile.search_timeout_seconds,
        )
    else:
        # Shared startup service: dense/rerank models stay warm across requests.
        from src.query_search_bootstrap import QuerySearch

        pipeline = QuerySearch(retrieval_service, options, query_agent, profile.search_timeout_seconds)
    query = pipeline.query_agent
    loop = asyncio.get_running_loop()
    key = SecretStr(env["GOOGLE_API_KEY"])
    verify_agent = None
    if profile.verify_enabled:
        from src.applications.tillegal.agents.verify.agent import VerifyAgent
        from src.applications.tillegal.agents.verify.context import ContextBuilder
        from src.applications.tillegal.agents.verify.semantic import GeminiSemanticVerifier
        from src.framework.llm.providers.gemini_budgeted import BudgetedGeminiCompletion, GenerationBudget

        reader = None
        if resolve_source:
            from src.integrations.database.repositories.verify_read_repository import VerifyReadRepository

            if not env.get("DATABASE_URL"):
                raise ValueError("VERIFY_DATABASE_URL_REQUIRED")
            reader = VerifyReadRepository(SecretStr(env["DATABASE_URL"]))
        agent_type = VerifyAgent
        if profile.expand_verify_context:
            from src.applications.tillegal.agents.verify.expanded import AccumulatedVerifyAgent

            agent_type = AccumulatedVerifyAgent
        if profile.check_temporal:
            from src.applications.tillegal.agents.verify.temporal_report import (
                TemporalAccumulatedVerifyAgent,
                TemporalVerifyAgent,
            )

            agent_type = TemporalAccumulatedVerifyAgent if profile.expand_verify_context else TemporalVerifyAgent
        verify_agent = agent_type(
            GeminiSemanticVerifier(
                completion("verify", 2048, 4000),
                env.get("VERIFY_GEMINI_MODEL") or query.model,
                loop=loop,
            ),
            context_builder=ContextBuilder(reader),
            mode="live",
            max_concurrency=profile.verify_max_concurrency,
        )
    search_planner = None
    if profile.repair_enabled:
        from src.applications.tillegal.agents.verify.repair_search import VerifySearchPlanner

        search_planner = VerifySearchPlanner(
            completion("recovery_search"), query.model, timeout_seconds=query.timeout_seconds
        )
    judge_completion = completion("judge", inputs=profile.judge_input_token_limit)
    judge_model = env.get("JUDGE_GEMINI_MODEL") or query.model
    context_packer = None
    if profile.judge_context_pack_enabled:
        from src.applications.tillegal.agents.judge.context_pack import ContextPacker, PackingConfig

        context_packer = ContextPacker(
            judge_completion.count_request,
            profile={"model": judge_model, "max_output_tokens": judge_completion.max_output_tokens},
            config=PackingConfig(
                max_input_tokens=profile.judge_input_token_limit,
                reserve_tokens=profile.judge_pack_reserve_tokens,
                max_counts=profile.judge_pack_max_counts,
                timeout_seconds=profile.judge_pack_timeout_seconds,
            ),
            count_method="gemini-native-countTokens",
        )
    workflow = create_multi_round_workflow(
        pipeline,
        judge_provider=OwnerLoopProvider(
            judge_completion,
            judge_model,
            loop,
            OUTPUT_SCHEMA,
            wire_schema(OUTPUT_SCHEMA),
        ),
        summary_provider=OwnerLoopProvider(
            # The summary prompt carries the judge verdict plus accumulated
            # evidence; flash-lite transcripts regularly exceed 8k tokens there.
            completion("summary", inputs=16000),
            env.get("SUMMARY_GEMINI_MODEL") or query.model,
            loop,
            LLM_OUTPUT_SCHEMA,
            wire_schema(LLM_OUTPUT_SCHEMA),
        ),
        refiner=QueryRefiner(completion("refine"), query.model, timeout_seconds=query.timeout_seconds),
        config=graph_config(profile),
        context_packer=context_packer,
        audit_sink=audit_sink,
        allow_live=True,
        verify_agent=verify_agent,
        recovery_config=recovery_config(profile),
        search_planner=search_planner,
    )

    if conversation:
        from src.applications.tillegal.conversation import ContextResolver, ConversationService

        return ConversationService(
            workflow, resolver=ContextResolver(completion("context"), query.model, timeout_seconds=95)
        )
    return workflow
