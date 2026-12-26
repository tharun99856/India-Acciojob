from __future__ import annotations

import asyncio
import heapq
import itertools
import time
from collections import deque

PRIORITY_WRITE = 0
PRIORITY_READ = 1
PRIORITY_SWEEP = 2


class KeyLimiter:
    def __init__(self, rate: int, per: float = 60.0):
        self.rate = max(1, rate)
        self.per = per
        self.calls: deque[float] = deque()
        self.waiters: list = []
        self.paused_until = 0.0
        self._seq = itertools.count()
        self._task: asyncio.Task | None = None

    def pause(self, seconds: float) -> None:
        self.paused_until = max(self.paused_until, time.monotonic() + max(0.0, seconds))

    async def acquire(self, priority: int = PRIORITY_READ) -> None:
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        heapq.heappush(self.waiters, (priority, next(self._seq), fut))
        if self._task is None or self._task.done():
            self._task = loop.create_task(self._run())
        try:
            await fut
        except asyncio.CancelledError:
            fut.cancel()
            raise

    async def _run(self) -> None:
        while self.waiters:
            now = time.monotonic()
            while self.calls and now - self.calls[0] >= self.per:
                self.calls.popleft()
            wait = 0.0
            if now < self.paused_until:
                wait = self.paused_until - now
            elif len(self.calls) >= self.rate:
                wait = self.per - (now - self.calls[0]) + 0.01
            if wait > 0:
                await asyncio.sleep(wait)
                continue
            _, _, fut = heapq.heappop(self.waiters)
            if fut.done():
                continue
            self.calls.append(now)
            fut.set_result(None)


class LimiterRegistry:
    def __init__(self, rate: int):
        self.rate = rate
        self._by_key: dict[str, KeyLimiter] = {}

    def for_key(self, key_id: str) -> KeyLimiter:
        lim = self._by_key.get(key_id)
        if lim is None:
            lim = self._by_key[key_id] = KeyLimiter(self.rate)
        return lim
