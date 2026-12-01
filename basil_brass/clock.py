"""Clock abstraction. Every piece of logic asks a Clock for the time; nothing calls time.time() directly.

Times are 'virtual epoch seconds'. With TIME_SCALE=60 one real second is one virtual minute, so a
45-minute RSVP window runs in 45 real seconds.
"""
from __future__ import annotations

import time
from abc import ABC, abstractmethod


class Clock(ABC):
    scale: float = 1.0

    @abstractmethod
    def now(self) -> float: ...


class RealClock(Clock):
    def __init__(self, scale: float = 1.0, anchor_real: float = 0.0, anchor_virtual: float = 0.0):
        self.scale = float(scale)
        self.anchor_real = anchor_real
        self.anchor_virtual = anchor_virtual

    def now(self) -> float:
        return self.anchor_virtual + (time.time() - self.anchor_real) * self.scale


class ManualClock(Clock):
    """Deterministic clock for tests and the simulator."""

    def __init__(self, start: float = 0.0):
        self._t = float(start)

    def now(self) -> float:
        return self._t

    def advance(self, seconds: float) -> None:
        self._t += seconds

    def set(self, t: float) -> None:
        self._t = float(t)


def load_clock(db, scale: float) -> Clock:
    """Real clock whose scaled anchor is stored in SQLite, so a restart keeps virtual time continuous."""
    scale = float(scale)
    if scale == 1.0:
        return RealClock(1.0)
    row = db.one("SELECT value FROM meta WHERE key='clock_anchor'")
    if row is not None:
        real, virtual, stored = (float(x) for x in row["value"].split(","))
        if stored == scale:
            return RealClock(scale, real, virtual)
    now = time.time()
    db.execute("INSERT INTO meta(key,value) VALUES('clock_anchor',?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (f"{now},{now},{scale}",))
    return RealClock(scale, now, now)
