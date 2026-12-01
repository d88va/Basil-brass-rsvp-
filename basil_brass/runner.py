"""Background threads: inbox poller and scheduler tick (invariants 10 and 11)."""
from __future__ import annotations

import logging
import threading

from .engine import Engine

log = logging.getLogger("basil_brass.runner")

MAX_TICK_SECONDS = 10.0
MIN_POLL_SECONDS, MAX_POLL_SECONDS = 10.0, 15.0
FLOOR_REAL_SECONDS = 0.005


class Runner:
    """Intervals are expressed in virtual seconds and divided by the clock's TIME_SCALE, so a scaled test
    clock ticks and polls proportionally faster."""

    def __init__(self, engine: Engine, scale: float = 1.0, poll_seconds: float = 10.0, tick_seconds: float = 10.0):
        self.engine = engine
        tick = min(float(tick_seconds), MAX_TICK_SECONDS)
        poll = min(max(float(poll_seconds), MIN_POLL_SECONDS), MAX_POLL_SECONDS)
        self.tick_real = max(FLOOR_REAL_SECONDS, tick / scale)
        self.poll_real = max(FLOOR_REAL_SECONDS, poll / scale)
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []

    def _loop(self, fn, interval: float, name: str) -> None:
        while not self._stop.is_set():
            try:
                fn()
            except Exception:
                log.exception("%s failed", name)
            self._stop.wait(interval)

    def start(self) -> None:
        self._stop.clear()
        for fn, iv, name in ((self.engine.ingest, self.poll_real, "poll"), (self.engine.tick, self.tick_real, "tick")):
            t = threading.Thread(target=self._loop, args=(fn, iv, name), name=f"bb-{name}", daemon=True)
            t.start()
            self._threads.append(t)

    def stop(self) -> None:
        self._stop.set()
        for t in self._threads:
            t.join(timeout=5)
        self._threads.clear()


def run_cycle(engine: Engine, duration_seconds: float = 50.0, interval_seconds: float = 10.0,
              owner: str = "cron") -> dict:
    """One serverless cron invocation: poll the inbox and tick every `interval_seconds` for about
    `duration_seconds`. Cron fires every minute, so together the invocations cover the clock continuously
    (poll 10 s, tick 10 s). A DB lease stops overlapping invocations from working at the same time."""
    import time
    import uuid
    me = f"{owner}-{uuid.uuid4().hex[:8]}"
    ttl = duration_seconds + 20
    if not engine.db.try_lease("cycle", me, ttl):
        return {"skipped": "another invocation holds the lease"}
    started = time.time()
    rounds = errors = 0
    try:
        while True:
            t = time.time()
            try:
                engine.ingest()
                engine.tick()
            except Exception:
                errors += 1
                log.exception("cycle round failed")
            rounds += 1
            engine.db.try_lease("cycle", me, ttl)  # extend
            if time.time() - started + interval_seconds > duration_seconds:
                break
            time.sleep(max(0.0, interval_seconds - (time.time() - t)))
    finally:
        engine.db.release_lease("cycle", me)
    return {"rounds": rounds, "errors": errors, "seconds": round(time.time() - started, 1)}
