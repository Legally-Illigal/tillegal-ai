"""7B fixture through the production graph: revise once, verify version 2, stop."""

import argparse
import asyncio
import json
from pathlib import Path
from uuid import UUID, uuid4

from examples.orchestrator_multiround_offline import FixtureSummary
from examples.orchestrator_verify_offline import FixtureVerifier, fixture_verified_workflow
from src.applications.tillegal.agents.verify.agent import VerifyAgent
from src.framework.runtime.execution_context import ExecutionContext


class RevisionSummary(FixtureSummary):
    def generate(self, messages):
        result = json.loads(super().generate(messages))
        value = json.loads(messages[-1]["content"])
        if value.get("previous_draft") is not None:
            for unit in result["units"]:
                unit["text"] = "Nội dung fixture đã thu hẹp: " + unit["text"]
        return json.dumps(result)


class RevisionVerifier(FixtureVerifier):
    def assess(self, claim, citations, contexts):
        assessments, joint, meta = super().assess(claim, citations, contexts)
        if "_" not in claim["claim_id"]:
            assessments = {rid: a.model_copy(update={"label": "NOT_SUPPORTED"}) for rid, a in assessments.items()}
            if joint is not None:
                joint = joint.model_copy(update={"label": "NOT_SUPPORTED"})
        return assessments, joint, meta


def fixture_recovery_workflow(
    *,
    config=None,
    recovery_config=None,
    audit_sink=None,
    verify_agent=None,
    summary_provider=None,
    judge=None,
    search_planner=None,
):
    return fixture_verified_workflow(
        config=config,
        judge=judge,
        audit_sink=audit_sink,
        verify_agent=verify_agent or VerifyAgent(RevisionVerifier(), mode="fixture"),
        recovery_config=recovery_config if recovery_config is not None else {},
        summary_provider=summary_provider or RevisionSummary(),
        search_planner=search_planner,
    )


class MissingContextVerifier(FixtureVerifier):
    def assess(self, claim, citations, contexts):
        pairs, joint, meta = super().assess(claim, citations, contexts)
        change = {"label": "PARTIALLY_SUPPORTED", "missing_conditions": ("Thiếu ngoại lệ fixture có thể tìm",)}
        return (
            {rid: x.model_copy(update=change) for rid, x in pairs.items()},
            (joint.model_copy(update=change) if joint else None),
            meta,
        )


class FixtureGapPlanner:
    async def plan(self, summary, carrier, report, action, history):
        from src.applications.tillegal.agents.verify.adapter import canonical_plan
        from src.applications.tillegal.agents.verify.repair_search import SearchProposal

        plan = canonical_plan(carrier)
        plan.update(
            subqueries=[{"text": "tìm context fixture hậu kiểm", "purpose": "question_part"}],
            search_objectives=[{"query_index": 0, "issue_indices": [0, 1]}],
        )
        return SearchProposal(status="READY", plan=plan, reason="FIXTURE_CONTEXT_GAP")


class FixtureTransientVerifier(FixtureVerifier):
    def __init__(self):
        self.calls = 0

    def assess(self, *args):
        from src.applications.tillegal.agents.verify.contracts import VerifyError

        self.calls += 1
        if self.calls <= 2:
            raise VerifyError("GEMINI_RATE_LIMITED")
        return super().assess(*args)


class FixtureUnavailableReader:
    def resolve(self, citations):
        from src.applications.tillegal.agents.verify.contracts import VerifyError

        if any(c["chunk_id"] == str(UUID(int=1)) for c in citations):
            raise VerifyError("VERIFY_SOURCE_UNAVAILABLE")
        return {}


def scenario_workflow(name):
    from examples.orchestrator_multiround_offline import FixtureJudge
    from src.applications.tillegal.agents.verify.context import ContextBuilder

    if name == "revision":
        return fixture_recovery_workflow()
    if name == "evidence":
        return fixture_recovery_workflow(
            judge=FixtureJudge(1),
            search_planner=FixtureGapPlanner(),
            verify_agent=VerifyAgent(MissingContextVerifier(), mode="fixture"),
        )
    if name == "retry":
        return fixture_recovery_workflow(verify_agent=VerifyAgent(FixtureTransientVerifier(), mode="fixture"))
    if name == "no_action":
        return fixture_recovery_workflow(verify_agent=VerifyAgent(FixtureVerifier(), mode="fixture"))
    if name not in {"source_candidate", "source_unresolved"}:
        raise ValueError("UNKNOWN_FIXTURE_SCENARIO")
    fixture = fixture_recovery_workflow(
        judge=FixtureJudge(1),
        search_planner=FixtureGapPlanner(),
        verify_agent=VerifyAgent(
            FixtureVerifier(), context_builder=ContextBuilder(FixtureUnavailableReader()), mode="fixture"
        ),
    )
    if name == "source_candidate":
        retrieve = fixture[2].search

        async def located(request):
            response = await retrieve(request)
            evidence = tuple(
                e.model_copy(
                    update={
                        "source_document_id": UUID(int=101),
                        "source_snapshot_id": "fixture-snapshot",
                        "node_id": "fixture-node",
                        "block_id": "fixture-block",
                        "source_metadata": {"source_snapshot_id": "fixture-snapshot"},
                    }
                )
                for e in response.evidence
            )
            return response.model_copy(update={"evidence": evidence})

        fixture[2].search = located
    return fixture


async def main(scenario="revision"):
    workflow, question, *_ = scenario_workflow(scenario)
    return await workflow.execute(question, ExecutionContext(run_id="recovery-fixture", request_id="recovery-fixture"))


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument(
        "--scenario",
        choices=["revision", "evidence", "retry", "no_action", "source_candidate", "source_unresolved"],
        default="revision",
    )
    args = cli.parse_args()
    output = asyncio.run(main(args.scenario))
    folder = Path("tmp/recovery-offline") / (args.scenario + "-" + uuid4().hex)
    folder.mkdir(parents=True, exist_ok=False)
    (folder / "output.json").write_text(output.model_dump_json(indent=2), encoding="utf-8")
    print(output.workflow_status, output.draft_version, output.recovery_info["stop_reason"])
    print(folder.resolve())
