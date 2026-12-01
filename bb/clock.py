"""Every read of time goes through a Clock. TIME_SCALE lets a long window run in seconds."""
from __future__ import annotations

import time


class Clock:
    def now(self) -> float:  # virtual epoch seconds
        raise NotImplementedError

    def sleep(self, virtual_seconds: float) -> None:
        raise NotImplementedError


class RealClock(Clock):
    def __init__(self, scale: float = 1.0):
        self.scale = scale
        self._real0 = time.time()
        self._virt0 = self._real0

    def now(self) -> float:
        return self._virt0 + (time.time() - self._real0) * self.scale

    def sleep(self, virtual_seconds: float) -> None:
        time.sleep(max(0.0, virtual_seconds) / self.scale)


class ManualClock(Clock):
    def __init__(self, start: float = 1_700_000_000.0):
        self.t = start

    def now(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds

    def sleep(self, virtual_seconds: float) -> None:
        self.advance(virtual_seconds)
