"""Recovery must not bypass the context policy used by the initial Judge."""

import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from src.applications.tillegal.agents.judge.context_pack import PackingError
from src.applications.tillegal.graphs.recovery import assess_recovery_sources


@pytest.mark.parametrize("mode", ["batch", "selection", "legacy"])
def test_recovery_routes_to_configured_context_policy(monkeypatch, mode):
    adapted = SimpleNamespace(judge_input={"evidence": []}, native_context={"manifest": {"bound": True}})
    adapt = Mock(return_value=adapted)
    monkeypatch.setattr("src.applications.tillegal.graphs.recovery.adapt_rounds", adapt)
    monkeypatch.setattr("src.applications.tillegal.graphs.recovery.remaining_time", lambda state: 30)
    packed = AsyncMock(return_value=(adapted, {"prepared": True}))
    evaluate = Mock(return_value={"status": "INSUFFICIENT"})
    nodes = SimpleNamespace(
        config=SimpleNamespace(
            judge_context_pack_enabled=mode != "legacy",
            judge_context_mode=mode,
            judge_batch_max_overlap_tokens=2000,
            judge_batch_max_cross_checks=8,
            judge_batch_max_cross_requests=4,
        ),
        judge_agent=SimpleNamespace(context_packer=SimpleNamespace(pack=packed), evaluate=evaluate),
        emit=AsyncMock(return_value={"phase": "local"}),
    )
    sentinel = object()

    async def batches(base, judge, packer, emit, **kwargs):
        await emit("batch_started", batch_id="batch-1")
        return sentinel

    batch = AsyncMock(side_effect=batches)
    monkeypatch.setattr("src.applications.tillegal.agents.judge.related_batches.assess_batches", batch)
    events = []
    result = asyncio.run(assess_recovery_sources(nodes, {"aggregate": "archive"}, events))
    adapt.assert_called_once_with("archive", for_packing=mode != "legacy", keep_evidence_ids=None)
    if mode == "batch":
        assert result is sentinel and len(events) == 1
        evaluate.assert_not_called()
        packed.assert_not_called()
    else:
        batch.assert_not_called()
        assert result.judge_result["status"] == "INSUFFICIENT"
        if mode == "selection":
            packed.assert_awaited_once()
            assert evaluate.call_args.kwargs["prepared_request"] == {"prepared": True}
            assert result.telemetry["context_manifest"] == {"bound": True}
        else:
            packed.assert_not_called()
            assert "prepared_request" not in evaluate.call_args.kwargs


def test_recovery_does_not_fall_back_to_full_context_when_packer_missing(monkeypatch):
    monkeypatch.setattr("src.applications.tillegal.graphs.recovery.adapt_rounds", Mock())
    nodes = SimpleNamespace(
        config=SimpleNamespace(judge_context_pack_enabled=True),
        judge_agent=SimpleNamespace(context_packer=None),
    )
    with pytest.raises(PackingError, match="JUDGE_PACK_SERVICE_REQUIRED"):
        asyncio.run(assess_recovery_sources(nodes, {"aggregate": "archive"}))
