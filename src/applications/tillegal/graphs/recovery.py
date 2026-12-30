"""Opt-in bounded post-Verify recovery; no hidden I/O in policy/proposal helpers."""

import asyncio
import logging
import traceback
from copy import deepcopy
from dataclasses import asdict

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult, restore_judge_carrier
from src.applications.tillegal.agents.judge.multiround import adapt_rounds, judge_input_keep_ids
from src.applications.tillegal.agents.response.adapter import adapt_judge
from src.applications.tillegal.agents.response.renderer import render_draft
from src.applications.tillegal.agents.response.revision import revise, units
from src.applications.tillegal.agents.response.schemas import SummaryError, validate_llm_output
from src.applications.tillegal.agents.verify.integration import SOFT_VERIFY_CODES, check_report
from src.applications.tillegal.agents.verify.recovery_policy import RecoveryAction, propose_recovery
from src.applications.tillegal.graphs.multi_round import MultiRoundNodes, remaining_time
from src.framework.observability.events import log_event


async def assess_recovery_sources(nodes, state, batch_events=None):
    """Use the configured Judge context policy after recovery changes the archive."""
    enabled = nodes.config.judge_context_pack_enabled
    keep_ids = judge_input_keep_ids(state.get("judge_carrier"), state["aggregate"])
    adapted = adapt_rounds(state["aggregate"], for_packing=enabled, keep_evidence_ids=keep_ids)
    prune = adapted.native_context.get("prune") if isinstance(adapted.native_context, dict) else None
    if prune:
        log_event(
            "judge_input_pruned",
            component="graph.recovery",
            run_id=state.get("run_id"),
            scope="recovery",
            **prune,
        )
    packer = nodes.judge_agent.context_packer
    if enabled:
        from src.applications.tillegal.agents.judge.context_pack import PackingError

        if packer is None:
            raise PackingError("JUDGE_PACK_SERVICE_REQUIRED")
        if nodes.config.judge_context_mode == "batch":
            from src.applications.tillegal.agents.judge.related_batches import RelationConfig, assess_batches

            async def emit(phase, **fields):
                remaining_time(state)
                event = await nodes.emit(state, "recovery_judge", phase, **fields)
                if batch_events is not None:
                    batch_events.append(event)
                return event

            return await assess_batches(
                adapted,
                nodes.judge_agent,
                packer,
                emit,
                relation_config=RelationConfig(
                    max_overlap_tokens=nodes.config.judge_batch_max_overlap_tokens,
                    max_cross_checks=nodes.config.judge_batch_max_cross_checks,
                    max_cross_requests=nodes.config.judge_batch_max_cross_requests,
                ),
            )
        adapted, prepared = await packer.pack(adapted)
        remaining_time(state)
    else:
        prepared = None
    telemetry = {}
    result = await asyncio.to_thread(
        nodes.judge_agent.evaluate,
        deepcopy(adapted.judge_input),
        telemetry=telemetry,
        **({"prepared_request": prepared} if enabled else {}),
    )
    if enabled:
        telemetry["context_manifest"] = deepcopy(adapted.native_context["manifest"])
    # Output-contract violations get one self-correction retry, mirroring the
    # main judge loop: the model is re-asked with the exact contract error.
    if (
        result.get("status") == "ERROR"
        and not enabled
        and telemetry.get("stage") == "output"
        and telemetry.get("contract_validation_error")
        in {"INVALID_OUTPUT_CONSISTENCY", "INVALID_OUTPUT_REFERENCE", "JUDGE_INCREMENTAL_UNREAD_REFERENCE"}
    ):
        correction_code = telemetry["contract_validation_error"]
        retry_telemetry = {}
        result = await asyncio.to_thread(
            nodes.judge_agent.evaluate,
            deepcopy(adapted.judge_input),
            telemetry=retry_telemetry,
            correction_code=correction_code,
        )
        telemetry = retry_telemetry
        log_event(
            "recovery_judge_retried",
            component="graph.recovery",
            run_id=state.get("run_id"),
            correction_code=correction_code,
            repaired=result.get("status") != "ERROR",
        )
    return NativeJudgeResult(adapted, result, telemetry)


class RecoveryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    max_draft_revisions: int = Field(default=1, ge=0, le=3, strict=True)
    max_post_verify_searches: int = Field(default=2, ge=0, le=3, strict=True)
    max_verify_retries: int = Field(default=1, ge=0, le=3, strict=True)
    max_recovery_steps: int = Field(default=8, ge=1, le=32, strict=True)


class RecoveryCounts(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    proposals: int = 0
    revision_attempts: int = 0
    revisions_created: int = 0
    post_search_attempts: int = 0
    post_search_completed: int = 0
    verify_passes: int = 0
    verify_retries: int = 0

    @model_validator(mode="after")
    def coherent(self):
        if any(value < 0 for value in self.model_dump().values()):
            raise ValueError("RECOVERY_NEGATIVE_COUNTER")
        if self.revisions_created > self.revision_attempts or self.post_search_completed > self.post_search_attempts:
            raise ValueError("RECOVERY_COUNTER_ORDER")
        return self


def snapshot(state):
    carrier = asdict(state["judge_carrier"])
    summary, report = deepcopy(state["summary_result"]), deepcopy(state["verification_report"])
    binding = check_report(summary, carrier, report)
    return {
        "summary": summary,
        "carrier": carrier,
        "report": report,
        "binding": binding,
        "verify_telemetry": deepcopy(state.get("verify_telemetry", {})),
    }


class RecoveryNodes(MultiRoundNodes):
    def __init__(self, *args, recovery_config=None, search_planner=None, **kwargs):
        super().__init__(*args, **kwargs)
        self.recovery_config = RecoveryConfig.model_validate(recovery_config or {})
        self.search_planner = search_planner

    @staticmethod
    def counts(state):
        return RecoveryCounts.model_validate(state.get("recovery_counts", {})).model_dump()

    def stop(self, state, reason, *, technical=False, **updates):
        values = {
            k: state[k]
            for k in (
                "rounds",
                "aggregate",
                "search_result",
                "plan",
                "search_rounds_completed",
                "judge_attempts",
                "events",
            )
            if k in state
        }
        values.update(updates)
        current_report = values.get("verification_report", state.get("verification_report"))
        # A bounded-scope PARTIAL verify (budget/deadline/scan-cap soft codes) still
        # leaves a usable draft: complete the run instead of failing it as ERROR.
        if current_report is not None and (
            current_report["run_status"] == "ERROR"
            or (
                current_report["run_status"] == "PARTIAL"
                and {e.get("code") for e in current_report.get("errors", [])} - SOFT_VERIFY_CODES
            )
        ):
            values["status"] = "ERROR"
        if technical:
            values.update(status="ERROR", errors=[reason])
        return self.update(state, "recovery_stop", recovery_stop=reason, recovery_decision="finalize", **values)

    async def verify(self, state):
        result = await super().verify(state)
        merged = {**state, **result}
        counts = self.counts(merged)
        counts["verify_passes"] += 1
        item = snapshot(merged)
        item["kind"] = "revision" if item["summary"]["draft_version"] > 1 else "draft"
        history = [*state.get("recovery_history", []), item]
        return {**result, "recovery_history": history, "recovery_counts": counts}

    async def recover(self, state):
        remaining_time(state)
        counts = self.counts(state)
        check_report(state["summary_result"], asdict(state["judge_carrier"]), state["verification_report"])
        if counts["proposals"] >= self.recovery_config.max_recovery_steps:
            return self.stop(state, "RECOVERY_STEP_BUDGET")
        action = propose_recovery(state["verification_report"])
        counts["proposals"] += 1
        event = await self.emit(state, "recovery", "proposed", output=action.model_dump(), counters=counts)
        updates = {
            "recovery_counts": counts,
            "recovery_action": action.model_dump(),
            "events": [*state.get("events", []), event],
        }
        if action.action == "STOP":
            return self.stop(state, action.reason, **updates)
        if action.action == "REVISE_DRAFT":
            if counts["revision_attempts"] >= self.recovery_config.max_draft_revisions:
                return self.stop(state, "DRAFT_REVISION_BUDGET", **updates)
            return self.update(state, "recover", recovery_decision="revise_draft", **updates)
        if action.action == "RETRY_VERIFY":
            if counts["verify_retries"] >= self.recovery_config.max_verify_retries:
                return self.stop(state, "VERIFY_RETRY_BUDGET", **updates)
            return self.update(state, "recover", recovery_decision="verify_retry", **updates)
        if self.search_planner is None:
            return self.stop(state, "VERIFY_SEARCH_PLANNER_UNAVAILABLE", **updates)
        if state["search_rounds_completed"] >= self.config.max_search_rounds:
            return self.stop(state, "TOTAL_SEARCH_BUDGET", **updates)
        if counts["post_search_attempts"] >= self.recovery_config.max_post_verify_searches:
            return self.stop(state, "POST_VERIFY_SEARCH_BUDGET", **updates)
        return self.update(state, "recover", recovery_decision="post_verify_search", **updates)

    async def revise_draft(self, state):
        remaining_time(state)
        counts = self.counts(state)
        counts["revision_attempts"] += 1
        action = RecoveryAction.model_validate(state["recovery_action"])
        # The recovery policy proposes targets by semantic labels; the reviser only
        # accepts claims the report marks substantively affected. Keep the intersection
        # so a policy/decision divergence degrades to a graceful stop, not a fault.
        affected = {
            c["claim_id"]
            for c in state["verification_report"]["claim_reports"]
            if c["verification_status"] in {"INVALID", "INSUFFICIENT_EVIDENCE"} or c["content_supported"] is False
        }
        targets = [cid for cid in action.claim_ids if cid in affected]
        if not targets:
            event = await self.emit(
                state,
                "recovery",
                "proposed",
                output={"action": "STOP", "reason": "NO_SUPPORTED_RECOVERY_ACTION"},
                counters=counts,
            )
            return self.stop(
                state,
                "NO_SUPPORTED_RECOVERY_ACTION",
                technical=False,
                recovery_counts=counts,
                events=[*state.get("events", []), event],
            )

        async def invoke():
            return await asyncio.to_thread(
                revise,
                self.summary_agent,
                deepcopy(state["summary_result"]),
                asdict(state["judge_carrier"]),
                deepcopy(state["verification_report"]),
                targets,
            )

        result, events = await self.run(
            state,
            "revision",
            invoke,
            {"targets": targets, "binding": state["verify_binding"], "attempt": counts["revision_attempts"]},
        )
        if result["status"] != "READY":
            return self.stop(
                state,
                result["reason_code"],
                technical=result["status"] == "ERROR",
                recovery_counts=counts,
                events=events,
            )
        counts["revisions_created"] += 1
        return self.update(
            state,
            "revise_draft",
            summary_result=result["draft"],
            summary_telemetry=result["telemetry"],
            verification_report=None,
            verify_binding=None,
            verify_telemetry={},
            events=events,
            recovery_counts=counts,
            status="SUMMARY_COMPLETED",
            recovery_decision="verify",
        )

    async def verify_retry(self, state):
        remaining_time(state)
        counts = self.counts(state)
        counts["verify_retries"] += 1

        async def backoff():
            await asyncio.sleep(min(max(1.0, self.config.retry_backoff_seconds), remaining_time(state)))
            return {"retry_number": counts["verify_retries"]}

        _, events = await self.run(state, "verify_retry", backoff, {"retry_number": counts["verify_retries"]})
        return self.update(state, "verify_retry", recovery_counts=counts, status="SUMMARY_COMPLETED", events=events)

    async def post_verify_search(self, state):
        remaining_time(state)
        counts = self.counts(state)
        counts["post_search_attempts"] += 1
        action = RecoveryAction.model_validate(state["recovery_action"])
        if action.action != "SEARCH_MORE":
            raise ValueError("VERIFY_SEARCH_ACTION_MISMATCH")

        async def plan():
            return await self.search_planner.plan(
                deepcopy(state["summary_result"]),
                asdict(state["judge_carrier"]),
                deepcopy(state["verification_report"]),
                action,
                state["judge_carrier"].adapted.judge_input["query_text_history"],
            )

        try:
            proposal, events = await self.run(state, "verify_search_plan", plan, action.model_dump())
            from src.applications.tillegal.agents.verify.repair_search import validate_plan_context

            proposal = validate_plan_context(
                proposal,
                state["summary_result"],
                asdict(state["judge_carrier"]),
                action,
                state["judge_carrier"].adapted.judge_input["query_text_history"],
            )
            if proposal.status != "READY":
                return self.stop(state, "NO_NEW_RECOVERY_QUERY", recovery_counts=counts, events=events)
            updated = {**state, "plan": proposal.plan, "events": events, "recovery_counts": counts}
            updated.update(await super().search(updated))
            counts["post_search_completed"] += 1
            updated.update(await super().accumulate(updated))
            if updated.get("status") == "ERROR":
                inner_errors = [c for c in updated.get("errors", []) if isinstance(c, str)]
                log_event(
                    "recovery_search_incomplete",
                    component="graph.recovery",
                    run_id=state.get("run_id"),
                    inner_errors=inner_errors,
                    inner_stop_reason=updated.get("stop_reason"),
                )
                return self.stop(
                    updated,
                    "RECOVERY_SEARCH_INCOMPLETE",
                    technical=True,
                    recovery_counts=counts,
                    errors=list(dict.fromkeys([*inner_errors, "RECOVERY_SEARCH_INCOMPLETE"])),
                )
            old_ids = set(state["aggregate"].evidence_store)
            new_ids = set(updated["aggregate"].evidence_store)

            def associations(aggregate):
                return {
                    (eid, iid)
                    for eid, e in aggregate.evidence_store.items()
                    for o in e.occurrences
                    for iid in o.issue_ids
                }

            if not (new_ids - old_ids or associations(updated["aggregate"]) - associations(state["aggregate"])):
                return self.stop(updated, "NO_NEW_RECOVERY_CONTEXT", recovery_counts=counts)

            # Search changed the whole evidence bundle: evaluate actual sufficiency, never fake a Judge result.
            batch_events = []

            async def judge():
                return await assess_recovery_sources(self, updated, batch_events)

            carrier, events = await self.run(updated, "recovery_judge", judge, {"round_count": len(updated["rounds"])})
            events = [*events[:-1], *batch_events, events[-1]]
            updated["judge_attempts"] += 1
            if carrier.judge_result["status"] == "ERROR":
                telemetry = carrier.telemetry or {}
                log_event(
                    "recovery_judge_failed",
                    component="graph.recovery",
                    run_id=state.get("run_id"),
                    error_code=carrier.judge_result.get("error_code"),
                    stage=telemetry.get("stage"),
                    contract_validation_error=telemetry.get("contract_validation_error"),
                    input_bytes=telemetry.get("input_bytes"),
                    provider_calls=telemetry.get("provider_calls"),
                )
                return self.stop(updated, "RECOVERY_JUDGE_ERROR", technical=True, recovery_counts=counts, events=events)
            version = state["summary_result"]["draft_version"]
            selected_units = units(state["summary_result"])
            # A new verdict may withdraw a source cited by the bound old draft.
            # Keep that draft/report pair intact; never rebind it to ineligible sources.
            allowed = set(carrier.judge_result["usable_evidence_ids"])
            issue_sources = {
                check["issue_id"]: set(check["evidence_ids"]) & allowed
                for check in carrier.judge_result["issue_checks"]
            }
            if any(
                not set(unit["evidence_ids"]) <= allowed
                or any(
                    not set(unit["evidence_ids"]) & issue_sources.get(iid, set())
                    for iid in unit["issue_ids"]
                )
                for unit in selected_units
            ):
                return self.stop(
                    updated, "RECOVERY_DRAFT_SOURCES_CHANGED", recovery_counts=counts, events=events
                )
            value = adapt_judge(carrier, stop_reason=state["summary_result"]["stop_reason"], draft_version=version)
            llm = {
                "units": selected_units,
                "limitations": state["summary_result"]["limitations"],
                "abstain": not selected_units,
            }
            try:
                validate_llm_output(llm, value, carrier.judge_result["usable_evidence_ids"])
            except SummaryError as exc:
                # The refreshed recovery carrier invalidates some draft units;
                # salvage deterministically (relabel/drop) instead of failing
                # the whole recovery proposal.
                from src.applications.tillegal.agents.response.schemas import salvage_scope_violations

                salvaged = (
                    salvage_scope_violations(deepcopy(llm), value, exc.diagnostic.get("violations", []))
                    if exc.diagnostic
                    else None
                )
                if salvaged is None:
                    raise
                llm, salvage_stats = salvaged
                validate_llm_output(llm, value, carrier.judge_result["usable_evidence_ids"])
                log_event(
                    "recovery_summary_salvaged",
                    component="graph.recovery",
                    run_id=state.get("run_id"),
                    **salvage_stats,
                )
            candidate = render_draft(value, llm, [])
            if hasattr(self.verify_agent, "prepare_context"):
                pack = await asyncio.to_thread(self.verify_agent.prepare_context, candidate, carrier)
                remaining_time(updated)
                old = state["verification_report"].get("context_pack", {})

                def selected(value):
                    return {
                        (x["claim_id"], x["original_citation_id"], x["evidence_id"], x["context"]["sha256"])
                        for x in value.get("candidates", [])
                        if x.get("context")
                    }

                events.append(
                    await self.emit(updated, "verify_context", "selected", output=pack.model_dump(mode="json"))
                )
                if not (selected(pack.model_dump(mode="json")) - selected(old)):
                    return self.stop(updated, "NO_NEW_ELIGIBLE_VERIFY_CONTEXT", recovery_counts=counts, events=events)
            # Refresh carrier/context without changing draft text or citations.
            return self.update(
                updated,
                "post_verify_search",
                summary_result=candidate,
                judge_carrier=carrier,
                verification_report=None,
                verify_binding=None,
                verify_telemetry={},
                events=events,
                recovery_counts=counts,
                status="SUMMARY_COMPLETED",
                recovery_decision="verify",
                **{
                    k: updated[k]
                    for k in (
                        "rounds",
                        "aggregate",
                        "search_result",
                        "plan",
                        "search_rounds_completed",
                        "judge_attempts",
                    )
                },
            )
        except (TimeoutError, asyncio.CancelledError):
            raise
        except Exception as exc:
            # Keep the bound current snapshot; failed proposals are not new draft versions.
            log_event(
                "recovery_proposal_failed",
                component="consultation.recovery",
                level=logging.ERROR,
                run_id=state["run_id"],
                error_type=type(exc).__name__,
                error_code=getattr(exc, "code", None),
                error=str(exc)[:500],
                origin=traceback.format_exc(limit=8),
            )
            return self.stop(
                locals().get("updated", state), "RECOVERY_INVALID_PROPOSAL", technical=True, recovery_counts=counts
            )


def validate_recovery_envelope(output):
    info = output.recovery_info
    config = RecoveryConfig.model_validate(info["config"])
    counts = RecoveryCounts.model_validate(info["counters"])
    if (
        counts.revision_attempts > config.max_draft_revisions
        or counts.post_search_attempts > config.max_post_verify_searches
        or counts.verify_retries > config.max_verify_retries
        or counts.proposals > config.max_recovery_steps
    ):
        raise ValueError("RECOVERY_BUDGET_EXCEEDED")
    if counts.verify_passes > config.max_recovery_steps + 1:
        raise ValueError("RECOVERY_VERIFY_PASS_BUDGET")
    if counts.verify_passes != len(info["history"]):
        raise ValueError("RECOVERY_VERIFY_HISTORY_COUNT")
    for item in info["history"]:
        if item.get("kind") not in {"draft", "revision"}:
            raise ValueError("RECOVERY_HISTORY_KIND_UNSUPPORTED")
        if check_report(item["summary"], item["carrier"], item["report"]) != item["binding"]:
            raise ValueError("RECOVERY_HISTORY_BINDING_CHANGED")
    if output.verification_report is not None and not any(
        item["binding"] == output.verify_binding
        and item["summary"] == output.summary_output
        and item["report"] == output.verification_report
        for item in info["history"]
    ):
        raise ValueError("RECOVERY_CURRENT_SNAPSHOT_MISSING")
    if output.judge_carrier is not None:
        carrier = restore_judge_carrier(output.judge_carrier)
        native = carrier.adapted.native_context
        if native.get("schema_version") not in {
            "multi-round-v1",
            "multi-round-packed-v1",
            "multi-round-batched-v1",
            "multi-round-batched-v2",
            "multi-round-batched-v3",
            "multi-round-batched-v4",
        }:
            raise ValueError("RECOVERY_REQUIRES_NATIVE_ROUND_PROVENANCE")
        rounds = native["aggregate"]["search_rounds"]
        if rounds != output.search_rounds[: len(rounds)]:
            raise ValueError("RECOVERY_CARRIER_NOT_FROM_RUN")
