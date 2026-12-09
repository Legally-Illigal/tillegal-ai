"""E1/E2 context expansion through the production graph, without live I/O."""

import asyncio
import json
from hashlib import sha256
from uuid import UUID

from examples.orchestrator_multiround_offline import FixtureJudge, FixtureSummary
from examples.orchestrator_recovery_offline import FixtureGapPlanner
from examples.orchestrator_verify_offline import FixtureVerifier, fixture_verified_workflow
from src.applications.tillegal.agents.verify.expanded import AccumulatedVerifyAgent
from src.applications.tillegal.agents.verify.semantic import guard_reply
from src.framework.runtime.execution_context import ExecutionContext

DEFAULT_RECOVERY = object()


class ContextVerifier(FixtureVerifier):
    def __init__(self):
        self.inputs = []

    def assess(self, claim, citations, contexts):
        self.inputs.append((claim, contexts))
        extra = next((c for c in contexts if c.origin == "expanded"), None)
        pairs = []
        for citation in citations:
            context = extra or next(c for c in contexts if citation["citation_id"] in c.original_citation_ids)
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
                            "conditions_exceptions": "COMPLETE" if extra else "OMITTED_IN_CLAIM",
                            "context_closure": "SELF_CONTAINED",
                        },
                        "missing_conditions": [] if extra else ["Missing exception context"],
                        "explanation": "Synthetic context fixture; no legal conclusion.",
                        "label": "SUPPORTED" if extra else "PARTIALLY_SUPPORTED",
                    },
                }
            )
        result = {"pairs": pairs}
        if len(pairs) > 1:
            result["joint"] = pairs[0]["assessment"]
        pairs, joint = guard_reply(result, citations, contexts)
        return pairs, joint, {"provider_mode": "fixture"}


class SingleCitationSummary(FixtureSummary):
    def generate(self, messages):
        result = json.loads(super().generate(messages))
        result["units"] = result["units"][:1]
        return json.dumps(result)


def fixture_context_workflow(
    *,
    config=None,
    audit_sink=None,
    verifier=None,
    expansion_config=None,
    relation="same",
    recovery_config=DEFAULT_RECOVERY,
):
    verifier = verifier or ContextVerifier()
    workflow, question, retrieval, judge, summary = fixture_verified_workflow(
        config=config,
        judge=FixtureJudge(1),
        audit_sink=audit_sink,
        verify_agent=AccumulatedVerifyAgent(verifier, mode="fixture", expansion_config=expansion_config),
        recovery_config={"max_draft_revisions": 0} if recovery_config is DEFAULT_RECOVERY else recovery_config,
        search_planner=FixtureGapPlanner(),
        summary_provider=SingleCitationSummary(),
    )
    search = retrieval.search

    async def located(request):
        response = await search(request)
        items = []
        for item in response.evidence:
            first = item.retrieval_chunk_id == UUID(int=1)
            text = "Fixture general rule." if first else "Fixture exception to the general rule."
            values = {
                "source_document_id": UUID(int=101),
                "document_structure_id": UUID(int=201),
                "source_snapshot_id": "fixture-snapshot-1",
                "node_id": "fixture-article-1",
                "block_id": "fixture-rule" if first else "fixture-exception",
                "content": text,
                "content_sha256": sha256(text.encode()).hexdigest(),
                "source_metadata": {"source_snapshot_id": "fixture-snapshot-1"},
            }
            if not first and relation == "alternative":
                values["source_document_id"] = UUID(int=102)
            elif not first and relation == "snapshot":
                values["source_snapshot_id"] = "fixture-snapshot-2"
                values["source_metadata"] = {"source_snapshot_id": "fixture-snapshot-2"}
            elif not first and relation == "unknown":
                values["node_id"] = "unrelated-article"
            items.append(item.model_copy(update=values))
        return response.model_copy(update={"evidence": tuple(items)})

    retrieval.search = located
    return workflow, question, retrieval, verifier


async def main():
    workflow, question, *_ = fixture_context_workflow()
    output = await workflow.execute(question, ExecutionContext(run_id="context-offline", request_id="context-offline"))
    from pathlib import Path

    folder = Path("tmp/context-offline")
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "output.json").write_text(output.model_dump_json(indent=2), encoding="utf-8")
    print(output.workflow_status, output.draft_version, output.recovery_info["stop_reason"])
    print(json.dumps(output.verification_report["expanded_claim_reports"], ensure_ascii=True, indent=2))


if __name__ == "__main__":
    asyncio.run(main())
