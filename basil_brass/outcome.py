"""Turns stored guest state into the final per-guest status, headcount, dietary counts and escalations.
Deterministic; no LLM involvement (invariant 1)."""
from __future__ import annotations

import json
from dataclasses import dataclass, field

from . import store
from .allocation import Party, allocate
from .db import Database


@dataclass
class GuestOutcome:
    guest_id: str
    name: str
    email: str
    vip: bool
    status: str        # ATTENDING | DECLINED | WAITLISTED | NO_REPLY
    headcount: int     # guest + plus-ones when ATTENDING, else 0


@dataclass
class Outcome:
    guests: list[GuestOutcome] = field(default_factory=list)
    total: int = 0
    dietary: dict[str, int] = field(default_factory=dict)
    escalations: list[str] = field(default_factory=list)
    waitlisted: list[str] = field(default_factory=list)


def compute_outcome(db: Database, eid: int) -> Outcome:
    ev = store.get_event(db, eid)
    rows = store.guests_of(db, eid)
    parties = [Party(r["guest_id"], bool(r["vip"]), r["yes_seq"] or 0, 1 + r["plus_ones"])
               for r in rows if r["state"] == "YES"]
    seats = allocate(parties, ev["capacity"])

    out = Outcome()
    for r in rows:
        st = r["state"]
        if st == "YES":
            status = seats[r["guest_id"]]
        elif st in ("NO", "OPTED_OUT"):
            status = "DECLINED"
        else:  # PENDING, CLARIFYING, UNCLEAR_FINAL: no usable answer => not counted
            status = "NO_REPLY"
        head = (1 + r["plus_ones"]) if status == "ATTENDING" else 0
        out.guests.append(GuestOutcome(r["guest_id"], r["name"], r["email"], bool(r["vip"]), status, head))
        out.total += head
        if status == "WAITLISTED":
            out.waitlisted.append(r["guest_id"])
        if status == "NO_REPLY" and r["vip"]:
            out.escalations.append(r["guest_id"])
        if status == "ATTENDING":
            for req, n in json.loads(r["dietary_json"]):
                out.dietary[req] = out.dietary.get(req, 0) + max(1, min(int(n), head))
    out.dietary = dict(sorted(out.dietary.items()))
    return out
