"""Conservative process-wide model pacing for opt-in free-tier batch workflows.

This is not an account quota service: other processes/external callers are not
observed. Provider 429 responses remain authoritative. Retries take new slots.
"""

import asyncio
import threading
from time import monotonic


class GenerationPacer:
    def __init__(self, *, rpm=12, clock=monotonic, sleep=asyncio.sleep):
        if type(rpm) is not int or not 1 <= rpm <= 12:
            raise ValueError("Invalid generation pacing")
        self.interval = 60 / rpm + 0.05
        self.clock, self.sleep = clock, sleep
        self.lock = threading.Lock()
        self.next_slots = {}

    async def acquire(self, model):
        with self.lock:
            now = self.clock()
            slot = max(now, self.next_slots.get(model, now))
            self.next_slots[model] = slot + self.interval
        # Cancellation may waste a reserved slot, but can never create a burst.
        delay = slot - now
        if delay > 0:
            await self.sleep(delay)


SHARED_BATCH_PACER = GenerationPacer()
