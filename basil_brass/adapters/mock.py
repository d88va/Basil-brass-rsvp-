from __future__ import annotations

import itertools
import threading
from dataclasses import dataclass

from .base import EmailAdapter, InboundMessage


@dataclass(frozen=True)
class SentMail:
    to: str
    subject: str
    body: str


class MockAdapter(EmailAdapter):
    """In-memory transport for tests and the simulator."""

    def __init__(self):
        self.sent: list[SentMail] = []
        self._inbox: list[InboundMessage] = []
        self.fail_next = 0
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def send(self, to: str, subject: str, body: str) -> None:
        with self._lock:
            if self.fail_next > 0:
                self.fail_next -= 1
                raise ConnectionError("mock smtp failure")
            self.sent.append(SentMail(to, subject, body))

    def push_reply(self, from_addr: str, body: str, subject: str = "Re: [EV-01] RSVP",
                   message_id: str | None = None) -> str:
        mid = message_id or f"<mock-{next(self._ids)}@test>"
        with self._lock:
            self._inbox.append(InboundMessage(mid, from_addr.strip().lower(), subject, body))
        return mid

    def poll(self) -> list[InboundMessage]:
        with self._lock:
            return list(self._inbox)

    def mark_processed(self, message_ids: list[str]) -> None:
        with self._lock:
            ids = set(message_ids)
            self._inbox = [m for m in self._inbox if m.message_id not in ids]

    def to(self, addr: str) -> list[SentMail]:
        return [m for m in self.sent if m.to == addr.lower()]
