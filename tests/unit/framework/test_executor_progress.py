"""GraphExecutor progress (streaming) support without live I/O."""

import asyncio

import pytest

from src.framework.runtime.execution_context import ExecutionContext
from src.framework.runtime.executor import GraphExecutor


class FakeGraph:
    """Compiled-graph stand-in exposing both ainvoke and astream."""

    def __init__(self, updates, final):
        self.updates = updates
        self.final = final

    async def ainvoke(self, input, config=None):
        return self.final

    async def astream(self, input, config=None, stream_mode=None):
        assert stream_mode == ["updates", "values"]
        state = dict(input)
        for node, delta in self.updates:
            state.update(delta)
            yield ("updates", {node: delta})
            yield ("values", dict(state))


class NoStreamGraph:
    async def ainvoke(self, input, config=None):
        return {"done": True}


def test_executor_progress_receives_node_updates_and_final_state():
    updates = [("query", {"question": "refined"}), ("search", {"hits": 3})]
    graph = FakeGraph(updates, {"question": "refined", "hits": 3})

    async def scenario():
        seen = []

        async def progress(node, delta):
            seen.append((node, delta))

        result = await GraphExecutor().execute(
            graph,
            {"question": "raw"},
            ExecutionContext(run_id="r", request_id="q"),
            progress=progress,
        )
        return seen, result

    seen, result = asyncio.run(scenario())
    assert seen == [("query", {"question": "refined"}), ("search", {"hits": 3})]
    assert result == {"question": "refined", "hits": 3}


def test_executor_without_progress_uses_ainvoke():
    graph = FakeGraph([("query", {"x": 1})], {"final": True})

    async def scenario():
        return await GraphExecutor().execute(
            graph,
            {"question": "raw"},
            ExecutionContext(run_id="r", request_id="q"),
        )

    assert asyncio.run(scenario()) == {"final": True}


def test_executor_progress_without_astream_falls_back_to_ainvoke():
    calls = []

    async def progress(node, delta):
        calls.append(node)

    async def scenario():
        return await GraphExecutor().execute(
            NoStreamGraph(),
            {},
            ExecutionContext(run_id="r", request_id="q"),
            progress=progress,
        )

    assert asyncio.run(scenario()) == {"done": True}
    assert calls == []


def test_executor_progress_survives_cancellation():
    class HangingGraph:
        async def ainvoke(self, input, config=None):
            await asyncio.Event().wait()

        async def astream(self, input, config=None, stream_mode=None):
            yield ("updates", {"node": {}})
            yield ("values", {"node": {}})
            await asyncio.Event().wait()

    async def scenario():
        seen = []

        async def progress(node, delta):
            seen.append(node)

        task = asyncio.create_task(
            GraphExecutor().execute(
                HangingGraph(),
                {},
                ExecutionContext(run_id="r", request_id="q"),
                progress=progress,
            )
        )
        await asyncio.sleep(0.05)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        return seen

    assert asyncio.run(scenario()) == ["node"]
