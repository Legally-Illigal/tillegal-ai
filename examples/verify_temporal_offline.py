"""Synthetic temporal evidence through the actual Verify entrypoint; no live I/O.

The fixture resolver is NOT a production legal-data service.
"""

import asyncio
import json
from datetime import UTC, date, datetime, timedelta

from examples.orchestrator_verify_offline import FixtureVerifier, fixture_verified_workflow
from src.applications.tillegal.agents.verify.adapter import restore_carrier
from src.applications.tillegal.agents.verify.integration import check_report, display_report
from src.applications.tillegal.agents.verify.temporal import TemporalProof
from src.applications.tillegal.agents.verify.temporal_report import TemporalVerifyAgent
from src.framework.runtime.execution_context import ExecutionContext


class FixtureTemporalResolver:
    """Trusted test dependency: exact-passage history, not a scraped metadata dict."""

    def __init__(self, *, outside=False):
        self.outside = outside
        self.proofs = {}

    def resolve(self, target):
        key = target.model_dump_json()
        if key in self.proofs:
            return self.proofs[key]
        now = datetime.now(UTC)
        proof = TemporalProof(
            proof_id="synthetic-proof-" + target.citation_id,
            target=target,
            issuer="fixture-only",
            source_reference="fixture://authenticated-passage-history",
            evidence_sha256="a" * 64,
            observed_at=now - timedelta(seconds=1),
            expires_at=now + timedelta(hours=1),
            effective_from=target.as_of_date + timedelta(days=1) if self.outside else date(2020, 1, 1),
            effective_to=None,
            confirmed_through=max(target.as_of_date, date(2020, 1, 1)),
            scope="EXACT_CITED_PASSAGE",
            timeline_complete=True,
        )
        self.proofs[key] = proof
        return proof


def fixture_temporal_workflow(*, config=None, audit_sink=None, recovery_config=None, expanded=False):
    from src.applications.tillegal.agents.verify.temporal_report import TemporalAccumulatedVerifyAgent

    cls = TemporalAccumulatedVerifyAgent if expanded else TemporalVerifyAgent
    return fixture_verified_workflow(
        config=config,
        audit_sink=audit_sink,
        recovery_config=recovery_config,
        verify_agent=cls(FixtureVerifier(), mode="fixture"),
    )


async def fixture_input(*, snapshot=True):
    workflow, question, retrieval, *_ = fixture_verified_workflow()
    if snapshot:
        search = retrieval.search

        async def located(request):
            result = await search(request)
            return result.model_copy(
                update={
                    "evidence": tuple(
                        e.model_copy(
                            update={
                                "source_snapshot_id": "synthetic-snapshot",
                                "source_metadata": {**e.source_metadata, "source_snapshot_id": "synthetic-snapshot"},
                            }
                        )
                        for e in result.evidence
                    )
                }
            )

        retrieval.search = located
    output = await workflow.execute(
        question, ExecutionContext(run_id="temporal-fixture", request_id="temporal-fixture")
    )
    return output.summary_output, output.judge_carrier


async def main():
    summary, raw = await fixture_input()
    for name, resolver in (
        ("metadata-only", None),
        ("confirmed", FixtureTemporalResolver()),
        ("outside", FixtureTemporalResolver(outside=True)),
    ):
        agent = TemporalVerifyAgent(FixtureVerifier(), mode="fixture", temporal_resolver=resolver)
        report = agent.verify(summary, restore_carrier(raw))
        check_report(summary, raw, report, temporal_resolver=resolver)
        print(name, report["schema_version"], report["overall_status"])
        print(display_report(report))
        print(json.dumps(report["temporal_assessments"], ensure_ascii=True))


if __name__ == "__main__":
    import sys

    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
