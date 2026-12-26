"""Bounded QA graph with explicit supplemental search, technical retry and shared deadline."""

import asyncio
import logging
import math
from copy import deepcopy
from dataclasses import asdict
from datetime import UTC, datetime
from time import perf_counter
from typing import Any, Literal
from uuid import uuid4

from langgraph.graph import END, START
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, model_validator

from src.applications.tillegal.agents.evidence.accumulator import (
    AccumulationError,
    EvidenceAggregate,
    accumulate_rounds,
    make_search_round,
    validate_aggregate,
)
from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult, restore_judge_carrier
from src.applications.tillegal.agents.judge.context_pack import PackingError
from src.applications.tillegal.agents.judge.multiround import adapt_rounds, judge_input_keep_ids
from src.applications.tillegal.agents.query.agent import QueryInputError
from src.applications.tillegal.agents.query.refine import QueryRefineError, normalize_query
from src.applications.tillegal.agents.query.semantic import QueryAnalysisError
from src.applications.tillegal.agents.response.adapter import adapt_judge
from src.applications.tillegal.agents.response.schemas import SummaryError, validate_public_output
from src.applications.tillegal.agents.search.agent import search
from src.applications.tillegal.graphs.single_pass import SinglePassNodes, SinglePassOutput, SinglePassState
from src.framework.graphs.compiler import compile_graph
from src.framework.graphs.factory import create_state_graph
from src.framework.observability.events import log_event
from src.framework.runtime.execution_context import ExecutionContext, current_execution_context
from src.framework.runtime.executor import GraphExecutor

RETRYABLE_JUDGE_CODES = frozenset(
    {
        "GEMINI_RATE_LIMITED",
        "GEMINI_SERVICE_UNAVAILABLE",
        "INVALID_OUTPUT_REFERENCE",
        "SUMMARY_INVALID_OUTPUT_REFERENCE",
    }
)
StopReason = Literal[
    "judge_sufficient",
    "no_relevant_evidence",
    "search_budget_exhausted",
    "no_new_query",
    "no_progress",
    "search_failed",
    "judge_error",
    "refine_error",
    "summary_error",
    "clarification_required",
    "off_topic",
    "query_error",
    "accumulation_error",
]


def _uncertain_scope_without_relevant_evidence(state: dict, judge_result: dict) -> bool:
    """True only for scope-deferred questions whose first round found nothing.

    Judge already validates coverage=none <=> empty evidence_ids, so this is a
    pure projection, no extra provider call.
    """
    plan = state.get("canonical_plan")
    if isinstance(plan, dict):
        warnings = plan.get("planning_warnings", [])
    else:
        warnings = plan.planning_warnings if plan is not None else []
    if "SCOPE_UNCERTAIN_PROCEED" not in warnings:
        return False
    checks = judge_result.get("issue_checks")
    return judge_result["status"] == "INSUFFICIENT" and bool(checks) and all(
        check["coverage"] == "none" for check in checks
    )


class MultiRoundConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)
    max_search_rounds: int = Field(default=5, ge=1, le=16, strict=True)
    max_judge_searches: int = Field(default=2, ge=0, le=15, strict=True)
    max_judge_retries: int = Field(default=1, ge=0, le=3, strict=True)
    max_summary_retries: int = Field(default=1, ge=0, le=3, strict=True)
    no_progress_patience: int = Field(default=2, ge=1, le=16, strict=True)
    retry_backoff_seconds: float = Field(default=0.1, ge=0, le=10, strict=True)
    judge_batch_max_overlap_tokens: int = Field(default=2000, ge=0, le=8000, strict=True)
    judge_batch_max_cross_checks: int = Field(default=8, ge=1, le=16, strict=True)
    judge_batch_max_cross_requests: int = Field(default=4, ge=0, le=8, strict=True)
    judge_context_mode: Literal["selection", "batch"] = "batch"
    judge_context_pack_enabled: bool = Field(default=False, strict=True)


class RunCounters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    search_rounds_completed: int = Field(ge=0)
    judge_attempts: int = Field(ge=0)
    judge_retries: int = Field(ge=0)
    refine_calls: int = Field(ge=0)
    no_progress_streak: int = Field(ge=0)
    summary_attempts: int = Field(default=0, ge=0)
    summary_retries: int = Field(default=0, ge=0)


class MultiRoundOutput(SinglePassOutput):
    """New envelope; Summary/citations keep their existing public schema."""

    schema_version: Literal["multi-round-workflow-v1", "verified-workflow-v1", "recovery-workflow-v2"] = (
        "multi-round-workflow-v1"
    )
    verification_status: Literal["NOT_RUN", "COMPLETE", "PARTIAL", "ERROR", "SKIPPED"] = "NOT_RUN"
    verification_report: dict | None = None
    verify_telemetry: dict = Field(default_factory=dict)
    verify_binding: dict | None = None
    stop_reason: StopReason
    counters: RunCounters
    budgets: MultiRoundConfig
    search_rounds: list[dict]
    evidence_archive: dict | None
    events: list[dict]
    query_diagnostics: dict | None = None
    recovery_info: dict | None = None

    @model_validator(mode="before")
    @classmethod
    def reject_legacy_source_recovery(cls, value):
        if isinstance(value, dict) and value.get("schema_version") == "recovery-workflow-v1":
            raise ValueError(
                "RECOVERY_V1_UNSUPPORTED: use the original reader for historical artifacts; new runs emit v2"
            )
        return value

    @model_validator(mode="after")
    def validate_links(self):
        # Unlike the single-pass envelope, validation must not construct an extra
        # Summary request (and its separate byte budget) just to validate a carrier.
        evidence = {}
        if self.judge_carrier is not None:
            restored = restore_judge_carrier(self.judge_carrier)
            ji = restored.adapted.judge_input
            if (ji["request_id"], ji["as_of_date"], restored.judge_result["status"]) != (
                self.request_id,
                self.as_of_date.isoformat(),
                self.judge_status,
            ):
                raise ValueError("Judge context differs")
            evidence = restored.adapted.evidence_map
        elif self.judge_status is not None:
            raise ValueError("No Judge status without carrier")
        if self.summary_output is not None:
            summary = validate_public_output(self.summary_output)
            if (summary["request_id"], summary["as_of_date"], summary["draft_version"]) != (
                self.request_id,
                self.as_of_date.isoformat(),
                self.draft_version,
            ) or any(c["evidence_id"] not in evidence for c in summary["citations"]):
                raise ValueError("Summary context/source differs")
            if summary["status"] == "ERROR" and self.workflow_status != "ERROR":
                raise ValueError("Summary failure cannot complete")
        elif self.draft_version is not None:
            raise ValueError("No draft version without Summary")
        if (
            self.workflow_status == "COMPLETED"
            and self.direct_reply is None
            and (self.summary_output is None or self.judge_status == "ERROR")
        ):
            raise ValueError("Completed request requires successful Summary")
        if self.counters.search_rounds_completed != len(self.search_rounds):
            raise ValueError("Round counter differs")
        if self.counters.search_rounds_completed > self.budgets.max_search_rounds:
            raise ValueError("Search budget exceeded")
        if self.counters.judge_retries > self.budgets.max_judge_retries:
            raise ValueError("Retry budget exceeded")
        if self.evidence_archive is not None:
            archive = validate_aggregate(self.evidence_archive)
            if archive.request_id != self.request_id or archive.options.as_of_date != self.as_of_date:
                raise ValueError("Archive context differs")
            if [r.model_dump(mode="json") for r in archive.search_rounds] != self.search_rounds[
                : len(archive.search_rounds)
            ]:
                raise ValueError("Archived rounds differ")
        if (
            self.workflow_status == "COMPLETED"
            and self.direct_reply is None
            and self.recovery_info is None
            and (
                self.judge_carrier is None
                or self.judge_carrier["adapted"]["judge_input"]["search_rounds_completed"] != len(self.search_rounds)
            )
        ):
            raise ValueError("Summary must use the latest completed round")
        if self.verification_report is not None:
            from src.applications.tillegal.agents.verify.integration import check_report

            if self.summary_output is None or self.judge_carrier is None:
                raise ValueError("Verify requires Summary/carrier")
            bound = check_report(self.summary_output, self.judge_carrier, self.verification_report)
            if self.verify_binding != bound or self.verification_status != self.verification_report["run_status"]:
                raise ValueError("Verify binding/status differs")
            if self.verification_status in {"ERROR", "PARTIAL"} and self.workflow_status != "ERROR":
                raise ValueError("Technical Verify failure cannot complete")
        elif self.verification_status != "NOT_RUN" or self.verify_binding is not None:
            raise ValueError("No Verify status/binding without report")
        if (self.schema_version == "recovery-workflow-v2") != (self.recovery_info is not None):
            raise ValueError("RECOVERY_ENVELOPE_SCHEMA_MISMATCH")
        if self.recovery_info is not None:
            from .recovery import validate_recovery_envelope

            validate_recovery_envelope(self)
        return self


class MultiRoundState(SinglePassState, total=False):
    last_assessed_carrier: NativeJudgeResult | None
    judge_batch_retry_code: str | None
    judge_batch_checkpoint: dict | None
    recovery_history: list[dict]
    recovery_counts: dict
    recovery_stop: str
    recovery_action: dict
    recovery_decision: str
    verification_report: dict
    verify_binding: dict
    verify_telemetry: dict
    canonical_plan: dict
    query_diagnostics: dict
    rounds: list
    aggregate: EvidenceAggregate | None
    search_rounds_completed: int
    judge_attempts: int
    judge_retries: int
    summary_attempts: int
    summary_retries: int
    judge_attempt_in_round: int
    refine_calls: int
    no_progress_streak: int
    progress_snapshot: dict
    deadline: float
    decision: str
    events: list[dict]


def _json(value):
    return TypeAdapter(Any).dump_python(value, mode="json", serialize_as_any=True)


def remaining_time(state) -> float:
    context = current_execution_context()
    if context is not None:
        context.cancellation_token.raise_if_cancelled()
    task = asyncio.current_task()
    if task is not None and task.cancelling():
        raise asyncio.CancelledError
    remaining = state["deadline"] - asyncio.get_running_loop().time()
    if remaining <= 0:
        raise TimeoutError("QA_DEADLINE_EXCEEDED")
    return remaining


def progress_snapshot(archive, judge_result):
    associations = {
        (eid, iid)
        for eid, entry in archive.evidence_store.items()
        for occurrence in entry.occurrences
        for iid in occurrence.issue_ids
    }
    return {
        "evidence_ids": sorted(archive.evidence_store),
        "associations": sorted(associations),
        "coverage": {c["issue_id"]: c["coverage"] for c in judge_result["issue_checks"]},
        "gaps": sorted({normalize_query(g) for g in judge_result["missing_items"]}),
    }


def compare_progress(previous, current):
    if previous is None:
        return {
            "initial_assessment": True,
            "new_payloads": len(current["evidence_ids"]),
            "new_associations": len(current["associations"]),
            "coverage_gain": False,
            "gaps_reduced": False,
        }
    coverage = {"none": 0, "partial": 1, "full": 2}
    return {
        "initial_assessment": False,
        "new_payloads": len(set(current["evidence_ids"]) - set(previous["evidence_ids"])),
        "new_associations": len(set(map(tuple, current["associations"])) - set(map(tuple, previous["associations"]))),
        "coverage_gain": any(coverage[v] > coverage[previous["coverage"][k]] for k, v in current["coverage"].items()),
        "gaps_reduced": set(current["gaps"]) < set(previous["gaps"]),
    }


class MultiRoundNodes:
    def __init__(self, pipeline, judge, summary, refiner, config, audit_sink=None, verify_agent=None):
        self.pipeline, self.judge_agent, self.summary_agent = pipeline, judge, summary
        self.refiner, self.config, self.audit_sink = refiner, config, audit_sink
        self.single = SinglePassNodes(pipeline, judge, summary)
        self.verify_agent = verify_agent

    @staticmethod
    def update(state, node, **values):
        return {"node_trace": [*state.get("node_trace", []), node], **values}

    async def emit(self, state, stage, phase, **fields):
        event = {
            "at": datetime.now(UTC).isoformat(),
            "request_id": state["request_id"],
            "run_id": state["run_id"],
            "stage": stage,
            "phase": phase,
            "round_index": state["search_rounds_completed"]
            if stage == "search"
            else (state["search_rounds_completed"] - 1 if state["search_rounds_completed"] else None),
            **_json(fields),
        }
        event["round_id"] = "round-" + str(event["round_index"] + 1) if event["round_index"] is not None else None
        if fields.get("attempt") is not None:
            event["attempt_id"] = f"{state['run_id']}:{event['round_id']}:{stage}-{fields['attempt']}"
        if self.audit_sink is not None:
            await self.audit_sink(deepcopy(event))
        return event

    async def run(self, state, stage, operation, input_value, *, attempt=None):
        remaining_time(state)
        events = [*state.get("events", [])]
        events.append(await self.emit(state, stage, "started", input=input_value, attempt=attempt))
        started = perf_counter()
        try:
            remaining_time(state)  # a sink may itself have consumed the deadline
            result = await operation()
            remaining_time(state)  # ignore late results, especially from worker threads
        except BaseException as exc:
            if isinstance(exc, (asyncio.CancelledError, TimeoutError)):
                context = current_execution_context()
                explicit_cancel = context is not None and context.cancellation_token.is_cancelled
                deadline_expired = asyncio.get_running_loop().time() >= state["deadline"]
                timed_out = isinstance(exc, TimeoutError) or (deadline_expired and not explicit_cancel)
                await self.emit(
                    state,
                    stage,
                    "interrupted",
                    attempt=attempt,
                    code="QA_TIMEOUT" if timed_out else "QA_CANCELLED",
                    elapsed_seconds=perf_counter() - started,
                )
            else:
                events.append(
                    await self.emit(
                        state,
                        stage,
                        "failed",
                        attempt=attempt,
                        code=getattr(exc, "code", "QA_STAGE_FAILED"),
                        elapsed_seconds=perf_counter() - started,
                    )
                )
                if isinstance(exc, (AccumulationError, QueryRefineError, SummaryError)):
                    exc.audit_events = events
            raise
        events.append(
            await self.emit(
                state, stage, "finished", output=result, attempt=attempt, elapsed_seconds=perf_counter() - started
            )
        )
        return result, events

    async def query(self, state):
        async def invoke():
            try:
                if self.pipeline.query_agent is not None:
                    return await self.single.base.query_semantic(state)
                return self.single.base.query(state)
            except QueryAnalysisError as error:
                return {
                    "status": "ERROR",
                    "stop_reason": "query_error",
                    "errors": [error.code],
                    "query_diagnostics": {
                        "code": error.code,
                        "provider_code": error.provider_code,
                        "http_status": error.http_status,
                    },
                }
            except QueryInputError:
                return {"status": "ERROR", "stop_reason": "query_error", "errors": ["QUERY_INPUT_INVALID"]}

        result, events = await self.run(state, "query", invoke, {"question": state["question"]})
        if result.get("errors") == ["QUERY_ANALYSIS_INVALID_RESPONSE"]:
            # Flash-lite intermittently hallucinates provision numbers inside the
            # generated search objectives, which the plan guard rejects. One fresh
            # provider attempt usually produces a valid plan, so retry before
            # failing the whole run.
            result, events = await self.run(state, "query", invoke, {"question": state["question"]})
        return self.update(state, "query", **result, canonical_plan=deepcopy(result.get("plan")), events=events)

    async def search(self, state):
        async def invoke():
            return await search(
                deepcopy(state["plan"]),
                self.pipeline.retrieval,
                self.pipeline.options,
                timeout_seconds=min(getattr(self.pipeline, "search_timeout_seconds", 45), remaining_time(state)),
            )

        result, events = await self.run(
            state, "search", invoke, {"plan": state["plan"], "options": self.pipeline.options}
        )
        round_ = make_search_round(
            result,
            round_id=f"round-{state['search_rounds_completed'] + 1}",
            round_index=state["search_rounds_completed"],
            request_id=state["request_id"],
            options=self.pipeline.options,
        )
        return self.update(
            state,
            "search",
            search_result=result,
            rounds=[*state["rounds"], round_],
            search_rounds_completed=state["search_rounds_completed"] + 1,
            events=events,
        )

    async def accumulate(self, state):
        async def invoke():
            return accumulate_rounds(
                state["rounds"],
                request_id=state["request_id"],
                canonical_plan=state["canonical_plan"],
                options=self.pipeline.options,
            )

        try:
            archive, events = await self.run(state, "accumulate", invoke, {"round_count": len(state["rounds"])})
        except AccumulationError as exc:
            return self.update(
                state,
                "accumulate",
                status="ERROR",
                stop_reason="accumulation_error",
                errors=[exc.code],
                decision="finalize",
                events=getattr(exc, "audit_events", state["events"]),
            )
        failed = state["search_result"]["status"] != "COMPLETED" or state["search_result"]["completeness"] != "COMPLETE"
        return self.update(
            state,
            "accumulate",
            aggregate=archive,
            judge_attempt_in_round=0,
            judge_batch_checkpoint=None,
            events=events,
            status="ERROR" if failed else "SEARCH_COMPLETED",
            decision="finalize" if failed else "judge",
            **(
                {
                    "stop_reason": "search_failed",
                    "errors": [e.code for e in state["search_result"]["errors"]] or ["SEARCH_NOT_COMPLETE"],
                }
                if failed
                else {}
            ),
        )

    async def judge(self, state):
        remaining_time(state)
        try:
            keep_ids = judge_input_keep_ids(state.get("last_assessed_carrier"), state["aggregate"])
            adapted = adapt_rounds(
                state["aggregate"],
                for_packing=self.config.judge_context_pack_enabled,
                keep_evidence_ids=keep_ids,
            )
            prune = adapted.native_context.get("prune") if isinstance(adapted.native_context, dict) else None
            if prune:
                log_event(
                    "judge_input_pruned",
                    component="graph.multi_round",
                    run_id=state.get("run_id"),
                    **prune,
                )
            prepared_request = None
            if self.config.judge_context_pack_enabled:
                if self.judge_agent.context_packer is None:
                    raise PackingError("JUDGE_PACK_SERVICE_REQUIRED")
                if self.config.judge_context_mode == "selection":
                    adapted, prepared_request = await self.judge_agent.context_packer.pack(adapted)
                remaining_time(state)
        except (AccumulationError, ValueError) as exc:
            return self.update(
                state,
                "judge",
                status="ERROR",
                stop_reason="judge_error",
                decision="finalize",
                errors=[getattr(exc, "code", "JUDGE_ADAPTER_ERROR")],
                **({"judge_carrier": None} if self.config.judge_context_pack_enabled else {}),
                events=[
                    *state["events"],
                    await self.emit(
                        state,
                        "judge",
                        "failed",
                        code=getattr(exc, "code", "JUDGE_ADAPTER_ERROR"),
                        diagnostic={
                            "assessment_scope": "NO_VERDICT_FOR_CURRENT_ROUND",
                            "unassessed_evidence_ids": sorted(state["aggregate"].evidence_store),
                            **getattr(exc, "diagnostic", {}),
                        },
                    ),
                ],
            )
        attempt = state["judge_attempt_in_round"] + 1

        def evaluate():
            telemetry = {}
            result = self.judge_agent.evaluate(
                deepcopy(adapted.judge_input),
                telemetry=telemetry,
                prepared_request=prepared_request,
                **(
                    {"correction_code": state["judge_carrier"].telemetry["contract_validation_error"]}
                    if not self.config.judge_context_pack_enabled
                    and attempt > 1
                    and state.get("judge_carrier") is not None
                    and state["judge_carrier"].telemetry.get("stage") == "output"
                    and state["judge_carrier"].telemetry.get("contract_validation_error")
                    in {"INVALID_OUTPUT_CONSISTENCY", "INVALID_OUTPUT_REFERENCE", "JUDGE_INCREMENTAL_UNREAD_REFERENCE"}
                    else {}
                ),
                **(
                    {"previous_assessment": state.get("last_assessed_carrier"), "current_adapted": adapted}
                    if not self.config.judge_context_pack_enabled
                    else {}
                ),
            )
            if self.config.judge_context_pack_enabled:
                telemetry["context_manifest"] = deepcopy(adapted.native_context["manifest"])
            return NativeJudgeResult(adapted, result, telemetry)

        batch_events = []

        async def invoke():
            if self.config.judge_context_pack_enabled and self.config.judge_context_mode == "batch":
                from src.applications.tillegal.agents.judge.related_batches import RelationConfig, assess_batches

                async def emit_batch(phase, **fields):
                    remaining_time(state)
                    batch_events.append(await self.emit(state, "judge", phase, **fields))

                return await assess_batches(
                    adapted,
                    self.judge_agent,
                    self.judge_agent.context_packer,
                    emit_batch,
                    checkpoint=state.get("judge_batch_checkpoint"),
                    relation_config=RelationConfig(
                        max_overlap_tokens=self.config.judge_batch_max_overlap_tokens,
                        max_cross_checks=self.config.judge_batch_max_cross_checks,
                        max_cross_requests=self.config.judge_batch_max_cross_requests,
                    ),
                )
            return await asyncio.to_thread(evaluate)

        try:
            carrier, events = await self.run(state, "judge", invoke, adapted.judge_input, attempt=attempt)
            events = [*events[:-1], *batch_events, events[-1]]
        except PackingError as exc:
            # Retry only classified provider transients after the batch worker returned.
            # Keep validated batch work for this unchanged archive; no final verdict is reused.
            retry = (
                exc.code in {"GEMINI_SERVICE_UNAVAILABLE", "GEMINI_RATE_LIMITED"}
                and exc.diagnostic.get("failure_stage") == "provider"
                and state["judge_retries"] < self.config.max_judge_retries
            )
            return self.update(
                state,
                "judge",
                status="JUDGE_RETRY" if retry else "ERROR",
                decision="judge_retry" if retry else "finalize",
                stop_reason="judge_error",
                errors=[] if retry else [exc.code],
                judge_carrier=None,
                judge_batch_retry_code=exc.code if retry else None,
                judge_batch_checkpoint=deepcopy(exc.diagnostic.get("checkpoint")) if retry else None,
                judge_attempts=state["judge_attempts"] + 1,
                judge_attempt_in_round=attempt,
                events=[
                    *state["events"],
                    *batch_events,
                    await self.emit(state, "judge", "failed", code=exc.code, diagnostic=exc.diagnostic),
                ],
            )
        result = carrier.judge_result
        values = {
            "judge_carrier": carrier,
            "judge_batch_checkpoint": None,
            "judge_attempts": state["judge_attempts"] + 1,
            "judge_attempt_in_round": attempt,
            "events": events,
        }
        if result["status"] == "ERROR":
            code = result["error_code"]
            # A previous-round verdict cannot validate the latest evidence archive.
            retry = (
                (
                    (code in RETRYABLE_JUDGE_CODES and carrier.telemetry.get("stage") == "provider")
                    or (
                        not self.config.judge_context_pack_enabled
                        and code in {
                            "INVALID_OUTPUT_CONSISTENCY",
                            "INVALID_OUTPUT_REFERENCE",
                            "JUDGE_INCREMENTAL_UNREAD_REFERENCE",
                        }
                        and carrier.telemetry.get("stage") == "output"
                        and carrier.telemetry.get("contract_validation_error") == code
                    )
                )
                and carrier.telemetry.get("provider_calls") == 1
                and state["judge_retries"] < self.config.max_judge_retries
            )
            return self.update(
                state,
                "judge",
                **values,
                status="JUDGE_RETRY" if retry else "ERROR",
                decision="judge_retry" if retry else "finalize",
                stop_reason="judge_error",
                **({} if retry else {"errors": [code]}),
            )
        snapshot = progress_snapshot(state["aggregate"], result)
        values["last_assessed_carrier"] = carrier
        change = compare_progress(state.get("progress_snapshot"), snapshot)
        streak = 0 if any(change.values()) else state["no_progress_streak"] + 1
        events.append(await self.emit(state, "progress", "assessed", **change, no_progress_streak=streak))
        values.update(progress_snapshot=snapshot, no_progress_streak=streak)
        if result["status"] == "SUFFICIENT":
            reason, decision = "judge_sufficient", "summary"
        elif _uncertain_scope_without_relevant_evidence(state, result):
            # The query stage only defers scope to retrieval for genuinely
            # ambiguous questions (SCOPE_UNCERTAIN_PROCEED). A first round with
            # zero relevant coverage then means the corpus holds nothing for
            # this need: refine queries would rephrase blindly, so summarise
            # the honest "not found" immediately instead of burning rounds.
            reason, decision = "no_relevant_evidence", "summary"
        elif state["search_rounds_completed"] >= min(self.config.max_search_rounds, 1 + self.config.max_judge_searches):
            reason, decision = "search_budget_exhausted", "summary"
        elif streak >= self.config.no_progress_patience:
            reason, decision = "no_progress", "summary"
        else:
            reason, decision = None, "refine"
        return self.update(state, "judge", **values, status="JUDGE_COMPLETED", stop_reason=reason, decision=decision)

    async def judge_retry(self, state):
        async def invoke():
            # A retry is possible only after evaluate's worker has actually returned.
            # Timeouts and generic provider errors are deliberately not allowlisted.
            await asyncio.sleep(min(self.config.retry_backoff_seconds, remaining_time(state)))
            carrier = state.get("judge_carrier")
            return {
                "error_code": (carrier.judge_result["error_code"] if carrier else state.get("judge_batch_retry_code"))
            }

        _, events = await self.run(state, "judge_retry", invoke, {"retry_number": state["judge_retries"] + 1})
        return self.update(state, "judge_retry", judge_retries=state["judge_retries"] + 1, events=events)

    async def refine(self, state):
        ji = state["judge_carrier"].adapted.judge_input
        input_value = {
            "original_question": state["question"],
            "previous_plan": state["plan"],
            "judge_result": state["judge_carrier"].judge_result,
            "as_of_date": self.pipeline.options.as_of_date,
            "query_history": ji["query_text_history"],
        }

        async def invoke():
            return await self.refiner.refine(
                state["question"],
                deepcopy(state["plan"]),
                deepcopy(state["judge_carrier"]),
                self.pipeline.options.as_of_date,
                deepcopy(ji["query_text_history"]),
            )

        try:
            result, events = await self.run(state, "refine", invoke, input_value)
        except QueryRefineError as exc:
            return self.update(
                state,
                "refine",
                status="ERROR",
                stop_reason="refine_error",
                errors=[exc.code],
                refine_calls=state["refine_calls"] + 1,
                decision="finalize",
                events=getattr(exc, "audit_events", state["events"]),
            )
        if result.status == "NO_NEW_PLAN":
            return self.update(
                state,
                "refine",
                stop_reason="no_new_query",
                decision="summary",
                events=events,
                refine_calls=state["refine_calls"] + 1,
            )
        return self.update(
            state,
            "refine",
            plan=result.plan.model_dump(),
            decision="search",
            events=events,
            refine_calls=state["refine_calls"] + 1,
        )

    async def summary(self, state):
        try:
            value = adapt_judge(deepcopy(state["judge_carrier"]), stop_reason=state["stop_reason"], draft_version=1)
        except SummaryError as exc:
            log_event(
                "summary_input_failed",
                component="consultation.multi_round",
                level=logging.ERROR,
                run_id=state["run_id"],
                error_code=exc.code,
                diagnostic=getattr(exc, "diagnostic", None),
            )
            return self.update(
                state,
                "summary",
                status="ERROR",
                stop_reason="summary_error",
                decision="finalize",
                errors=[exc.code],
                events=[*state["events"], await self.emit(state, "summary", "failed", code=exc.code)],
            )

        def generate():
            telemetry = {}
            kwargs = {}
            previous = state.get("summary_telemetry", {})
            history = deepcopy(previous.get("prior_attempt_diagnostics", []))
            if state["summary_retries"]:
                history.append(
                    {
                        k: deepcopy(previous.get(k))
                        for k in ("stage", "error_code", "scope_diagnostic", "reference_diagnostics")
                    }
                )
            correction = next((item for item in reversed(history) if item.get("stage") == "output"), None)
            if correction:
                kwargs["correction_feedback"] = {
                    "error_code": correction.get("error_code"),
                    "diagnostic": deepcopy(correction.get("scope_diagnostic")),
                    "reference_diagnostics": deepcopy(correction.get("reference_diagnostics", [])),
                }
            result = self.summary_agent.summarize(deepcopy(value), telemetry=telemetry, **kwargs)
            if history:
                telemetry["prior_attempt_diagnostics"] = history
            return {"result": result, "telemetry": telemetry}

        async def invoke():
            return await asyncio.to_thread(generate)

        data, events = await self.run(state, "summary", invoke, value, attempt=state["summary_attempts"] + 1)
        result = data["result"]
        failed = result["status"] == "ERROR"
        contract_codes = {
            "SUMMARY_INVALID_OUTPUT_REFERENCE",
            "SUMMARY_ISSUE_EVIDENCE_MAPPING_MISMATCH",
            "SUMMARY_CONTEXT_SCOPE_REQUIRED",
        }

        def retry_kind(item):
            if item.get("stage") == "provider" and item.get("error_code") in RETRYABLE_JUDGE_CODES:
                return "service"
            if item.get("stage") == "output" and item.get("error_code") in contract_codes:
                return "contract"
            return None

        kind = retry_kind(data["telemetry"])
        if failed:
            telemetry = data["telemetry"]
            log_event(
                "summary_failed",
                component="consultation.multi_round",
                level=logging.ERROR,
                run_id=state["run_id"],
                error_code=telemetry.get("error_code"),
                stage=telemetry.get("stage"),
                scope_diagnostic=telemetry.get("scope_diagnostic"),
                reference_diagnostics=telemetry.get("reference_diagnostics"),
            )
        history = data["telemetry"].get("prior_attempt_diagnostics", [])
        retry = (
            failed
            and kind is not None
            and not any(retry_kind(item) == kind for item in history)
            and data["telemetry"].get("provider_calls") == 1
            and self.config.max_summary_retries > 0
            and state["summary_attempts"] < 2
        )
        return self.update(
            state,
            "summary",
            summary_attempts=state["summary_attempts"] + 1,
            decision="summary_retry" if retry else "finalize",
            summary_result=result,
            summary_telemetry=data["telemetry"],
            events=events,
            status="SUMMARY_RETRY" if retry else "ERROR" if failed else "SUMMARY_COMPLETED",
            **({"stop_reason": "summary_error", "errors": [result["error"]["code"]]} if failed and not retry else {}),
        )

    async def summary_retry(self, state):
        async def invoke():
            await asyncio.sleep(min(self.config.retry_backoff_seconds, remaining_time(state)))
            return {"error_code": state["summary_result"]["error"]["code"]}

        _, events = await self.run(state, "summary_retry", invoke, {"retry_number": state["summary_retries"] + 1})
        return self.update(state, "summary_retry", summary_retries=state["summary_retries"] + 1, events=events)

    async def verify(self, state):
        from src.applications.tillegal.agents.verify.integration import verify_state

        return await verify_state(self, state)

    async def finalize(self, state):
        remaining_time(state)
        summary, carrier = state.get("summary_result"), state.get("judge_carrier")
        clarification = state.get("clarification")
        direct_reply = state.get("direct_reply")
        reason = "off_topic" if direct_reply else "clarification_required" if clarification else state["stop_reason"]
        limits = [] if state.get("verification_report") is not None else ["VERIFY_NOT_RUN"]
        if any(code.startswith("JUDGE_PACK_") for code in state.get("errors", [])):
            limits.append(
                "Không tạo được đánh giá Judge cho vòng hiện tại trong ngân sách context; "
                "evidence vẫn được giữ nguyên và chưa có verdict cho vòng này."
            )
        if carrier:
            limits += carrier.adapted.judge_input["context"]["limitations"] + carrier.judge_result["missing_items"]
            if carrier.judge_result["status"] == "INSUFFICIENT":
                limits.append("JUDGE_INSUFFICIENT")
        if summary:
            limits += summary["limitations"]
        trace = [*state.get("node_trace", []), "finalize"]
        events = [*state.get("events", [])]
        events.append(await self.emit(state, "finalize", "finished", stop_reason=reason))
        report = state.get("verification_report")
        if report is not None and (
            any(e["code"] == "VERIFY_SOURCE_UNAVAILABLE" for e in report["errors"])
            or any(c["verification_status"] == "UNAVAILABLE" for c in report["claim_reports"])
        ):
            limits.append("SOURCE_UNAVAILABLE_NO_REPLACEMENT")
        output = MultiRoundOutput(
            schema_version="recovery-workflow-v2"
            if hasattr(self, "recovery_config")
            else "verified-workflow-v1"
            if self.verify_agent is not None
            else "multi-round-workflow-v1",
            recovery_info={
                "config": self.recovery_config.model_dump(),
                "counters": self.counts(state),
                "stop_reason": state.get("recovery_stop", "UPSTREAM_STOP"),
                "history": deepcopy(state.get("recovery_history", [])),
            }
            if hasattr(self, "recovery_config")
            else None,
            verification_report=deepcopy(report),
            verification_status=report["run_status"] if report is not None else "NOT_RUN",
            verify_binding=deepcopy(state.get("verify_binding")),
            verify_telemetry=deepcopy(state.get("verify_telemetry", {})),
            request_id=state["request_id"],
            run_id=state["run_id"],
            workflow_status="COMPLETED"
            if direct_reply
            else "CLARIFICATION_REQUIRED"
            if clarification
            else "ERROR"
            if state.get("status") == "ERROR"
            else "COMPLETED",
            clarification=clarification,
            direct_reply=direct_reply,
            judge_status=carrier.judge_result["status"] if carrier else None,
            summary_output=deepcopy(summary),
            draft_version=summary["draft_version"] if summary else None,
            limitations=list(dict.fromkeys(limits)),
            as_of_date=self.pipeline.options.as_of_date,
            stop_reason=reason,
            errors=list(state.get("errors", [])),
            judge_carrier=asdict(carrier) if carrier else None,
            summary_telemetry=deepcopy(state.get("summary_telemetry", {})),
            trace=trace,
            counters={k: state[k] for k in RunCounters.model_fields},
            budgets=self.config,
            query_diagnostics=deepcopy(state.get("query_diagnostics")),
            search_rounds=[r.model_dump(mode="json") for r in state["rounds"]],
            evidence_archive=state["aggregate"].model_dump(mode="json") if state.get("aggregate") else None,
            events=events,
        )
        return {"output": output, "node_trace": trace, "status": output.workflow_status}


def compile_multi_round_graph(
    pipeline,
    judge,
    summary,
    refiner,
    config,
    audit_sink=None,
    verify_agent=None,
    recovery_config=None,
    search_planner=None,
):
    if recovery_config is not None:
        if verify_agent is None:
            raise ValueError("RECOVERY_REQUIRES_VERIFY")
        from .recovery import RecoveryNodes

        nodes = RecoveryNodes(
            pipeline,
            judge,
            summary,
            refiner,
            config,
            audit_sink,
            verify_agent,
            recovery_config=recovery_config,
            search_planner=search_planner,
        )
    else:
        nodes = MultiRoundNodes(pipeline, judge, summary, refiner, config, audit_sink, verify_agent)
    builder = create_state_graph(MultiRoundState)
    for name in (
        "query",
        "search",
        "accumulate",
        "judge",
        "judge_retry",
        "refine",
        "summary",
        "summary_retry",
        "finalize",
    ):
        builder.add_node(name, getattr(nodes, name))
    builder.add_edge(START, "query")
    builder.add_conditional_edges("query", nodes.single.route_query, {"search": "search", "finalize": "finalize"})
    builder.add_edge("search", "accumulate")
    for source, targets in [
        ("accumulate", ("judge", "finalize")),
        ("judge", ("judge_retry", "summary", "refine", "finalize")),
        ("refine", ("search", "summary", "finalize")),
    ]:
        builder.add_conditional_edges(source, lambda s: s["decision"], {name: name for name in targets})
    builder.add_edge("judge_retry", "judge")
    builder.add_conditional_edges(
        "summary",
        lambda s: (
            "verify"
            if (
                verify_agent is not None
                and s.get("summary_result", {}).get("status") in {"DRAFT_UNVERIFIED", "ABSTAINED_UNVERIFIED"}
                and s["decision"] == "finalize"
            )
            else s["decision"]
        ),
        {
            "summary_retry": "summary_retry",
            "finalize": "finalize",
            **({"verify": "verify"} if verify_agent is not None else {}),
        },
    )
    if verify_agent is not None:
        builder.add_node("verify", nodes.verify)
        if recovery_config is not None:
            for name in ("recover", "revise_draft", "post_verify_search", "verify_retry"):
                builder.add_node(name, getattr(nodes, name))
            builder.add_edge("verify", "recover")
            builder.add_conditional_edges(
                "recover",
                lambda s: s["recovery_decision"],
                {n: n for n in ("finalize", "revise_draft", "post_verify_search", "verify_retry")},
            )
            for name in ("revise_draft", "post_verify_search"):
                builder.add_conditional_edges(
                    name, lambda s: s["recovery_decision"], {"verify": "verify", "finalize": "finalize"}
                )
            builder.add_edge("verify_retry", "verify")
        else:
            builder.add_edge("verify", "finalize")
    builder.add_edge("summary_retry", "summary")
    builder.add_edge("finalize", END)
    return compile_graph(builder, name="qa-multi-round")


class MultiRoundWorkflow:
    def __init__(
        self,
        pipeline,
        judge,
        summary,
        refiner,
        *,
        config=None,
        audit_sink=None,
        verify_agent=None,
        recovery_config=None,
        search_planner=None,
    ):
        if verify_agent is not None:
            from src.applications.tillegal.agents.verify.agent import VerifyAgent

            if not isinstance(verify_agent, VerifyAgent):
                raise ValueError("QA_VERIFY_AGENT_REQUIRED")
        if recovery_config is not None and verify_agent is None:
            raise ValueError("RECOVERY_REQUIRES_VERIFY")
        if recovery_config is not None:
            from .recovery import RecoveryConfig

            self.recovery_config = RecoveryConfig.model_validate(recovery_config)
        else:
            self.recovery_config = None
        self.config = MultiRoundConfig.model_validate(config if config is not None else {})
        self.audit_sink = audit_sink
        if refiner is None:
            raise ValueError("QA_REFINER_REQUIRED")
        self.graph = compile_multi_round_graph(
            pipeline,
            judge,
            summary,
            refiner,
            self.config,
            audit_sink,
            verify_agent,
            self.recovery_config,
            search_planner,
        )
        self.executor = GraphExecutor()

    async def execute(
        self, question: str, context: ExecutionContext, *, timeout_seconds: float = 120, lifecycle=None, progress=None
    ) -> MultiRoundOutput:
        if (
            isinstance(timeout_seconds, bool)
            or not isinstance(timeout_seconds, (int, float))
            or not math.isfinite(timeout_seconds)
            or timeout_seconds <= 0
        ):
            raise ValueError("QA_TIMEOUT_MUST_BE_FINITE_POSITIVE")
        request_id = context.request_id or str(uuid4())
        if context.request_id is None:
            context = ExecutionContext(
                run_id=context.run_id,
                request_id=request_id,
                parent_run_id=context.parent_run_id,
                metadata=context.metadata,
                cancellation_token=context.cancellation_token,
            )
        initial = {
            "question": question,
            "request_id": request_id,
            "run_id": context.run_id,
            "deadline": asyncio.get_running_loop().time() + timeout_seconds,
            "rounds": [],
            "aggregate": None,
            "search_rounds_completed": 0,
            "judge_attempts": 0,
            "judge_retries": 0,
            "judge_attempt_in_round": 0,
            "summary_attempts": 0,
            "summary_retries": 0,
            "refine_calls": 0,
            "no_progress_streak": 0,
            "events": [],
        }
        try:
            result = await self.executor.execute(
                self.graph,
                initial,
                context,
                timeout_seconds=timeout_seconds,
                lifecycle=lifecycle,
                progress=progress,
                config={
                    "recursion_limit": 8
                    + 6 * self.config.max_search_rounds
                    + 2 * (self.config.max_judge_retries + (2 if self.config.max_summary_retries else 0))
                    + (8 * self.recovery_config.max_recovery_steps if self.recovery_config is not None else 0)
                },
            )
        except (TimeoutError, asyncio.CancelledError) as error:
            # The executor knows the authoritative cause; node cancellation alone
            # cannot distinguish timeout from cancellation at timer boundaries.
            if self.audit_sink is not None:
                await self.audit_sink(
                    {
                        "request_id": request_id,
                        "run_id": context.run_id,
                        "at": datetime.now(UTC).isoformat(),
                        "stage": "workflow",
                        "phase": "interrupted",
                        "code": "QA_TIMEOUT" if isinstance(error, TimeoutError) else "QA_CANCELLED",
                    }
                )
            raise
        return result["output"]
