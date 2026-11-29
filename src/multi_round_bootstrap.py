"""Explicit opt-in composition for bounded multi-round QA; single-pass bootstrap is unchanged."""

from src.applications.tillegal.agents.judge.agent import JudgeAgent
from src.applications.tillegal.agents.response.agent import SummaryAgent
from src.applications.tillegal.graphs.multi_round import MultiRoundWorkflow


def create_multi_round_workflow(
    pipeline, *, judge_provider, summary_provider, refiner, config=None, audit_sink=None, allow_live=False
) -> MultiRoundWorkflow:
    """Services/refiner are explicitly injected. No implicit env reads or live clients."""
    if not allow_live and any(getattr(p, "mode", None) != "mock" for p in (judge_provider, summary_provider)):
        raise ValueError("QA_LIVE_PROVIDER_OPT_IN_REQUIRED")
    return MultiRoundWorkflow(
        pipeline,
        JudgeAgent(judge_provider),
        SummaryAgent(summary_provider),
        refiner,
        config=config,
        audit_sink=audit_sink,
    )
