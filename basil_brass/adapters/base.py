from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass(frozen=True)
class InboundMessage:
    message_id: str
    from_addr: str      # lower-cased bare address
    subject: str
    body: str           # plain-text body, untrusted


class EmailAdapter(ABC):
    """Transport only. Never call send() directly: go through Mailer.send() (invariant 2)."""

    @abstractmethod
    def send(self, to: str, subject: str, body: str) -> None:
        """Raise on failure."""

    @abstractmethod
    def poll(self) -> list[InboundMessage]:
        """Return unprocessed inbound messages. Not consumed until mark_processed()."""

    @abstractmethod
    def mark_processed(self, message_ids: list[str]) -> None: ...
