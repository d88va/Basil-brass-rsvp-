"""Deterministic seating. VIPs first, then others in the order they replied.
A party (guest + plus-ones) is seated whole or waitlisted; a smaller later party may still fit."""
from __future__ import annotations

from typing import Dict, List, Set, Tuple


def allocate(capacity: int, parties: List[Dict]) -> Tuple[Set[str], List[str]]:
    """parties: dicts with guest_id, vip (0/1), seq (reply order), seats (>=1).
    Returns (seated guest_ids, waitlisted guest_ids in priority order)."""
    ordered = sorted(parties, key=lambda p: (0 if p["vip"] else 1, p["seq"], p["guest_id"]))
    left = capacity
    seated: Set[str] = set()
    waitlist: List[str] = []
    for p in ordered:
        if p["seats"] <= left:
            seated.add(p["guest_id"])
            left -= p["seats"]
        else:
            waitlist.append(p["guest_id"])
    return seated, waitlist
