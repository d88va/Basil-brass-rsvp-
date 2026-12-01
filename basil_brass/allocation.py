"""Seating and waitlisting. Pure deterministic Python (invariant 1)."""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Party:
    guest_id: str
    vip: bool
    yes_seq: int   # order in which the guest's YES was recorded
    size: int      # guest + plus-ones


def allocate(parties: list[Party], capacity: int) -> dict[str, str]:
    """VIPs first, then others by reply order. A party is seated whole or not at all.

    A party that does not fit is waitlisted; later (smaller) parties that do fit are still seated, so
    the venue is filled as far as possible without ever exceeding capacity.
    """
    remaining = capacity
    result: dict[str, str] = {}
    for p in sorted(parties, key=lambda p: (not p.vip, p.yes_seq, p.guest_id)):
        if p.size <= remaining:
            result[p.guest_id] = "ATTENDING"
            remaining -= p.size
        else:
            result[p.guest_id] = "WAITLISTED"
    return result
