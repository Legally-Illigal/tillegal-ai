"""Retry does not spend another generation on validated completed requests."""
import asyncio
import json
from copy import deepcopy
from dataclasses import asdict

import pytest

from src.applications.tillegal.agents.judge.adapter import restore_judge_carrier
from src.applications.tillegal.agents.judge.agent import JudgeAgent
from src.applications.tillegal.agents.judge.context_pack import ContextPacker, PackingError
from src.applications.tillegal.agents.judge.related_batches import RelationConfig, assess_batches
from src.applications.tillegal.agents.judge.support import GenerationError
from tests.unit.applications.tillegal.test_judge_context_pack import PROFILE
from tests.unit.applications.tillegal.test_related_judge_batches import Model, base_sources


@pytest.mark.parametrize('fail_at', [2, 4, 5])
def test_resume_local_cross_and_synthesis_without_repeating_completed_requests(fail_at):
    class Flaky(Model):
        def __init__(self):
            super().__init__()
            self.calls = []

        def generate_prepared(self, body):
            self.calls.append(deepcopy(body))
            if len(self.calls) == fail_at:
                raise GenerationError('GEMINI_SERVICE_UNAVAILABLE')
            return super().generate_prepared(body)

    async def scenario():
        async def count(body, *, model):
            p = json.loads(body['contents'][0]['parts'][0]['text'])
            return 7000 if 'batch_reports' in p or 'cross_checks' in p else 3000 if len(p['evidence']) == 1 else 20000

        events = []

        async def emit(phase, **fields):
            events.append(phase)

        model = Flaky()
        base = base_sources(count=2)
        args = (base, JudgeAgent(model), ContextPacker(count, profile=PROFILE), emit)
        cfg = RelationConfig(max_overlap_tokens=0)
        with pytest.raises(PackingError) as failed:
            await assess_batches(*args, relation_config=cfg)
        result = await assess_batches(*args, relation_config=cfg, checkpoint=failed.value.diagnostic['checkpoint'])
        assert result.judge_result['status'] == 'SUFFICIENT'
        assert restore_judge_carrier(asdict(result)) == result
        # Two local, two cross checks, one synthesis, plus exactly one failed call.
        assert len(model.calls) == 6
        assert 'batch_reused' in events
        successful = [json.dumps(b, sort_keys=True) for i, b in enumerate(model.calls, 1) if i != fail_at]
        assert len(successful) == len(set(successful))
        # A checkpoint from a different scope must never skip work.
        stale = deepcopy(failed.value.diagnostic['checkpoint'])
        stale['scope'] = 'different archive'
        before = len(model.calls)
        await assess_batches(*args, relation_config=cfg, checkpoint=stale)
        assert len(model.calls) - before == 5

    asyncio.run(scenario())
