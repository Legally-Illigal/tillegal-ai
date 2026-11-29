"""Opt-in bounded post-Verify recovery; no hidden I/O in policy/proposal helpers."""

import asyncio
from copy import deepcopy
from dataclasses import asdict

from pydantic import BaseModel, ConfigDict, Field, model_validator

from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult, restore_judge_carrier
from src.applications.tillegal.agents.judge.multiround import adapt_rounds
from src.applications.tillegal.agents.response.adapter import adapt_judge
from src.applications.tillegal.agents.response.renderer import render_draft
from src.applications.tillegal.agents.response.revision import revise, units
from src.applications.tillegal.agents.response.schemas import validate_llm_output
from src.applications.tillegal.agents.verify.faith_search import accept_replacement, find_replacement
from src.applications.tillegal.agents.verify.integration import check_report
from src.applications.tillegal.agents.verify.recovery_policy import RecoveryAction, propose_recovery
from src.applications.tillegal.graphs.multi_round import MultiRoundNodes, remaining_time


class RecoveryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    max_draft_revisions: int = Field(default=1, ge=0, le=3, strict=True)
    max_source_repairs: int = Field(default=1, ge=0, le=3, strict=True)
    max_post_verify_searches: int = Field(default=1, ge=0, le=3, strict=True)
    max_verify_retries: int = Field(default=1, ge=0, le=3, strict=True)
    max_recovery_steps: int = Field(default=8, ge=1, le=32, strict=True)


class RecoveryCounts(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    proposals: int = 0
    revision_attempts: int = 0
    revisions_created: int = 0
    source_attempts: int = 0
    source_candidates: int = 0
    source_accepted: int = 0
    post_search_attempts: int = 0
    post_search_completed: int = 0
    verify_passes: int = 0
    verify_retries: int = 0

    @model_validator(mode="after")
    def coherent(self):
        if any(value < 0 for value in self.model_dump().values()):
            raise ValueError("RECOVERY_NEGATIVE_COUNTER")
        if (
            self.revisions_created > self.revision_attempts
            or self.post_search_completed > self.post_search_attempts
            or self.source_accepted > self.source_candidates
            or self.source_candidates > self.source_attempts
        ):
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


def restore_snapshot(value):
    check_report(value["summary"], value["carrier"], value["report"])
    return {
        "summary_result": deepcopy(value["summary"]),
        "judge_carrier": restore_judge_carrier(value["carrier"]),
        "verification_report": deepcopy(value["report"]),
        "verify_binding": deepcopy(value["binding"]),
        "verify_telemetry": deepcopy(value["verify_telemetry"]),
        "status": "ERROR" if value["report"]["run_status"] in {"ERROR", "PARTIAL"} else "SUMMARY_COMPLETED",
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
        if current_report is not None and current_report["run_status"] in {"PARTIAL", "ERROR"}:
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
        item["kind"] = (
            "source_candidate"
            if state.get("source_original") is not None
            else ("revision" if item["summary"]["draft_version"] > 1 else "draft")
        )
        history = [*state.get("recovery_history", []), item]
        return {**result, "recovery_history": history, "recovery_counts": counts}

    async def recover(self, state):
        remaining_time(state)
        counts = self.counts(state)
        if state.get("source_original") is not None:
            accepted = accept_replacement(
                state["summary_result"], asdict(state["judge_carrier"]), state["verification_report"]
            )
            if not accepted:
                restored = restore_snapshot(state["source_original"])
                return self.stop(state, "SOURCE_CANDIDATE_NOT_VERIFIED", **restored, source_original=None)
            counts["source_accepted"] += 1
            return self.stop(state, "SOURCE_CANDIDATE_ACCEPTED", recovery_counts=counts, source_original=None)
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
        if action.action == "REPAIR_SOURCE":
            if len(action.citation_ids) != 1:
                return self.stop(state, "MULTI_SOURCE_REPAIR_UNSUPPORTED", **updates)
            if counts["source_attempts"] >= self.recovery_config.max_source_repairs:
                return self.stop(state, "SOURCE_REPAIR_BUDGET", **updates)
            native = state["judge_carrier"].adapted.evidence_map
            refs = {c["citation_id"]: c for c in state["summary_result"]["citations"]}
            for rid in action.citation_ids:
                source = native[refs[rid]["evidence_id"]]["native"]
                if any(
                    source.get(k) is None for k in ("source_document_id", "source_snapshot_id", "node_id", "block_id")
                ):
                    return self.stop(state, "SOURCE_IDENTITY_LOCATION_UNKNOWN", **updates)
        return self.update(state, "recover", recovery_decision="post_verify_search", **updates)

    async def revise_draft(self, state):
        remaining_time(state)
        counts = self.counts(state)
        counts["revision_attempts"] += 1
        action = RecoveryAction.model_validate(state["recovery_action"])

        async def invoke():
            return await asyncio.to_thread(
                revise,
                self.summary_agent,
                deepcopy(state["summary_result"]),
                asdict(state["judge_carrier"]),
                deepcopy(state["verification_report"]),
                action.claim_ids,
            )

        result, events = await self.run(
            state,
            "revision",
            invoke,
            {"targets": action.claim_ids, "binding": state["verify_binding"], "attempt": counts["revision_attempts"]},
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
            await asyncio.sleep(min(self.config.retry_backoff_seconds, remaining_time(state)))
            return {"retry_number": counts["verify_retries"]}

        _, events = await self.run(state, "verify_retry", backoff, {"retry_number": counts["verify_retries"]})
        return self.update(state, "verify_retry", recovery_counts=counts, status="SUMMARY_COMPLETED", events=events)

    async def post_verify_search(self, state):
        remaining_time(state)
        counts = self.counts(state)
        counts["post_search_attempts"] += 1
        action = RecoveryAction.model_validate(state["recovery_action"])
        source_repair = action.action == "REPAIR_SOURCE"
        if source_repair:
            counts["source_attempts"] += 1
        before = snapshot(state)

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
                return self.stop(updated, "RECOVERY_SEARCH_INCOMPLETE", technical=True, recovery_counts=counts)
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
            async def judge():
                adapted = adapt_rounds(updated["aggregate"])
                telemetry = {}
                result = await asyncio.to_thread(
                    self.judge_agent.evaluate, deepcopy(adapted.judge_input), telemetry=telemetry
                )
                return NativeJudgeResult(adapted, result, telemetry)

            carrier, events = await self.run(updated, "recovery_judge", judge, {"round_count": len(updated["rounds"])})
            updated["judge_attempts"] += 1
            if carrier.judge_result["status"] == "ERROR":
                return self.stop(updated, "RECOVERY_JUDGE_ERROR", technical=True, recovery_counts=counts, events=events)
            version = state["summary_result"]["draft_version"]
            selected_units = units(state["summary_result"])
            original = None
            if source_repair:
                refs = {c["citation_id"]: c for c in state["summary_result"]["citations"]}
                targets = [c for c in state["summary_result"]["claims"] if c["claim_id"] in action.claim_ids]
                if len(action.citation_ids) != 1:
                    return self.stop(updated, "MULTI_SOURCE_REPAIR_UNSUPPORTED", recovery_counts=counts, events=events)
                citation = refs[action.citation_ids[0]]
                replacement = find_replacement(
                    targets[0],
                    citation,
                    action.reason,
                    {
                        "original_native": state["judge_carrier"].adapted.evidence_map[citation["evidence_id"]][
                            "native"
                        ],
                        "evidence_store": carrier.adapted.evidence_map,
                        "carrier": asdict(carrier),
                        "original_snapshot": before,
                    },
                    [],
                )
                events.append(await self.emit(updated, "source_candidate", "proposed", output=replacement.model_dump()))
                if replacement.status != "CANDIDATE":
                    return self.stop(updated, replacement.reason, recovery_counts=counts, events=events)
                counts["source_candidates"] += 1
                for unit in selected_units:
                    unit["evidence_ids"] = [
                        replacement.candidate_evidence_id if e == citation["evidence_id"] else e
                        for e in unit["evidence_ids"]
                    ]
                version += 1
                original = before
            value = adapt_judge(carrier, stop_reason=state["summary_result"]["stop_reason"], draft_version=version)
            llm = {
                "units": selected_units,
                "limitations": state["summary_result"]["limitations"],
                "abstain": not selected_units,
            }
            validate_llm_output(llm, value, carrier.judge_result["usable_evidence_ids"])
            candidate = render_draft(value, llm, [])
            if not source_repair and hasattr(self.verify_agent, "prepare_context"):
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
            # A new source never rewrites claim text; only a separate versioned candidate changes citation.
            return self.update(
                updated,
                "post_verify_search",
                summary_result=candidate,
                judge_carrier=carrier,
                verification_report=None,
                verify_binding=None,
                verify_telemetry={},
                source_original=original,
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
        except Exception:
            # Keep the bound current snapshot; failed proposals are not new draft versions.
            return self.stop(
                locals().get("updated", state), "RECOVERY_INVALID_PROPOSAL", technical=True, recovery_counts=counts
            )


def validate_recovery_envelope(output):
    info = output.recovery_info
    config = RecoveryConfig.model_validate(info["config"])
    counts = RecoveryCounts.model_validate(info["counters"])
    if (
        counts.revision_attempts > config.max_draft_revisions
        or counts.source_attempts > config.max_source_repairs
        or counts.post_search_attempts > config.max_post_verify_searches
        or counts.verify_retries > config.max_verify_retries
        or counts.proposals > config.max_recovery_steps
    ):
        raise ValueError("RECOVERY_BUDGET_EXCEEDED")
    if counts.verify_passes > config.max_recovery_steps + 1:
        raise ValueError("RECOVERY_VERIFY_PASS_BUDGET")
    if counts.source_accepted and not any(
        item.get("kind") == "source_candidate" and accept_replacement(item["summary"], item["carrier"], item["report"])
        for item in info["history"]
    ):
        raise ValueError("RECOVERY_UNVERIFIED_SOURCE_ACCEPTANCE")
    if counts.verify_passes != len(info["history"]):
        raise ValueError("RECOVERY_VERIFY_HISTORY_COUNT")
    for item in info["history"]:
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
        if native.get("schema_version") != "multi-round-v1":
            raise ValueError("RECOVERY_REQUIRES_NATIVE_ROUND_PROVENANCE")
        rounds = native["aggregate"]["search_rounds"]
        if rounds != output.search_rounds[: len(rounds)]:
            raise ValueError("RECOVERY_CARRIER_NOT_FROM_RUN")
