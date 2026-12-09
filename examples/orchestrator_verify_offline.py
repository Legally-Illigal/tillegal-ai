"""Two-round production graph plus explicitly synthetic Verify semantics."""

import asyncio
import json
from pathlib import Path

from examples.orchestrator_multiround_offline import fixture_workflow
from src.applications.tillegal.agents.verify.agent import VerifyAgent
from src.applications.tillegal.agents.verify.semantic import guard_reply
from src.framework.runtime.execution_context import ExecutionContext
from src.multi_round_bootstrap import create_multi_round_workflow


class FixtureVerifier:
    mode = "fixture"

    def assess(self, claim, citations, contexts):
        pairs = []
        for citation in citations:
            context = next(c for c in contexts if citation["citation_id"] in c.original_citation_ids)
            pairs.append(
                {
                    "citation_id": citation["citation_id"],
                    "assessment": {
                        "quotes": [
                            {
                                "context_id": context.context_id,
                                "evidence_id": context.evidence_id,
                                "quote": context.text,
                            }
                        ],
                        "slot_analysis": {
                            "subject_authority": "MATCH",
                            "numeric_temporal": "NOT_APPLICABLE",
                            "negation_modality": "MATCH",
                            "conditions_exceptions": "COMPLETE",
                            "context_closure": "SELF_CONTAINED",
                        },
                        "missing_conditions": [],
                        "explanation": "Fixture only; no legal verification.",
                        "label": "SUPPORTED",
                    },
                }
            )
        value = {"pairs": pairs}
        if len(pairs) > 1:
            value["joint"] = pairs[0]["assessment"]
        assessments, joint = guard_reply(value, citations, contexts)
        return assessments, joint, {"provider_mode": "fixture", "attempt_count": 0}


def fixture_verified_workflow(
    *,
    config=None,
    judge=None,
    audit_sink=None,
    verify_agent=None,
    recovery_config=None,
    search_planner=None,
    summary_provider=None,
):
    workflow, question, retrieval, judge, summary = fixture_workflow(config=config, judge=judge, audit_sink=audit_sink)
    summary = summary_provider if summary_provider is not None else summary
    # Reuse the same production compiler/dependencies; no hand-written sequencing.
    from examples.evidence_multiround_offline import fixture_rounds
    from examples.orchestrator_multiround_offline import FixturePlanner
    from src.applications.tillegal.agents.query.refine import QueryRefiner
    from src.query_search_bootstrap import QuerySearch

    plan, options, _ = fixture_rounds()

    async def complete(**kwargs):
        value = json.loads(kwargs["user"])
        return json.dumps(
            {
                "reason_code": "GAP_SEARCH",
                "candidates": [
                    {
                        "text": "truy vấn bổ sung fixture " + str(len(value["executed_query_history"]) + 1),
                        "purpose": "question_part",
                        "issue_ids": [i["issue_id"] for i in value["incomplete_issues"]],
                    }
                ],
            }
        )

    workflow = create_multi_round_workflow(
        QuerySearch(retrieval, options, FixturePlanner(plan)),
        judge_provider=judge,
        summary_provider=summary,
        refiner=QueryRefiner(complete, "fixture/refine"),
        config=workflow.config,
        audit_sink=audit_sink,
        verify_agent=verify_agent or VerifyAgent(FixtureVerifier(), mode="fixture"),
        recovery_config=recovery_config,
        search_planner=search_planner,
    )
    return workflow, question, retrieval, judge, summary


async def main():
    workflow, question, *_ = fixture_verified_workflow()
    return await workflow.execute(question, ExecutionContext(run_id="verify-offline", request_id="verify-offline"))


if __name__ == "__main__":
    result = asyncio.run(main())
    folder = Path("tmp/verify-offline")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "output.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")
    print(result.workflow_status, result.verification_status, result.verification_report["overall_status"])
