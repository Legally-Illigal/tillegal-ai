import asyncio

from src.framework.llm.providers.generation_pacing import GenerationPacer


def test_all_stages_and_retries_share_slots_without_model_crosstalk():
    delays = []

    async def sleep(delay):
        delays.append(delay)

    pacer = GenerationPacer(clock=lambda: 0.0, sleep=sleep)

    async def run():
        await asyncio.gather(*(pacer.acquire("same-model") for _ in range(13)))
        await pacer.acquire("different-model")

    asyncio.run(run())
    assert len(delays) == 12
    assert delays[0] == pacer.interval
    assert delays[-1] > 60
