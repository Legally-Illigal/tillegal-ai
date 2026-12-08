from examples.orchestrator_multiround_offline import FixtureJudge
from src.applications.tillegal.agents.judge.adapter import NativeJudgeResult
from src.applications.tillegal.agents.judge.agent import JudgeAgent
from src.applications.tillegal.agents.judge.context_pack import PackingError
from tests.graph.test_judge_context_pack_workflow import execute, workflow


def test_checkpoint_is_passed_on_retry_and_cleared_for_next_archive(monkeypatch):
    seen = []
    saved = {'scope': 'same-round', 'batches': [], 'cross_records': []}

    async def batches(base, judge, packer, emit, **kwargs):
        seen.append(kwargs.get('checkpoint'))
        if len(seen) == 1:
            raise PackingError('GEMINI_SERVICE_UNAVAILABLE', {
                'failure_stage': 'provider', 'checkpoint': saved,
            })
        result = JudgeAgent(FixtureJudge(2)).evaluate(base.judge_input)
        return NativeJudgeResult(base, result, {'stage': 'output', 'provider_calls': 1})

    monkeypatch.setattr('src.applications.tillegal.agents.judge.related_batches.assess_batches', batches)
    output = execute(workflow(mode='batch'))
    assert output.workflow_status == 'COMPLETED'
    assert seen == [None, saved, None]
