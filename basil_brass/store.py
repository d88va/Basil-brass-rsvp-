"""Thin data-access helpers over SQLite."""
from __future__ import annotations

import json
from typing import Iterable, Optional

from .db import Database
from .roster import EventInfo, GuestRow


def create_event(db: Database, info: EventInfo, status: str, now: float,
                 errors: Optional[list[str]] = None) -> int:
    return db.insert_id(
        "INSERT INTO events(event_id,event_name,capacity,host_email,reminder_gap_minutes,window_minutes,"
        "status,created_at,errors_json) VALUES(?,?,?,?,?,?,?,?,?)",
        (info.event_id, info.event_name, info.venue_capacity, info.host_email.lower(),
         info.reminder_gap_minutes, info.rsvp_window_minutes, status, now,
         json.dumps(errors) if errors else None))


def add_guests(db: Database, eid: int, guests: Iterable[GuestRow]) -> None:
    with db.tx():
        for g in guests:
            db.execute("INSERT INTO guests(eid,guest_id,name,email,vip) VALUES(?,?,?,?,?)",
                       (eid, g.guest_id, g.name, g.email.lower(), 1 if g.vip else 0))


def get_event(db: Database, eid: int):
    return db.one("SELECT * FROM events WHERE id=?", (eid,))


def find_active_event(db: Database, event_id: str):
    return db.one("SELECT * FROM events WHERE event_id=? AND status IN ('RUNNING','CLOSED')", (event_id,))


def running_events(db: Database):
    return db.all("SELECT * FROM events WHERE status='RUNNING' ORDER BY id")


def all_events(db: Database):
    return db.all("SELECT * FROM events ORDER BY id DESC")


def guests_of(db: Database, eid: int):
    return db.all("SELECT * FROM guests WHERE eid=? ORDER BY guest_id", (eid,))


def get_guest(db: Database, eid: int, guest_id: str):
    return db.one("SELECT * FROM guests WHERE eid=? AND guest_id=?", (eid, guest_id))


def guest_by_email(db: Database, eid: int, email: str):
    return db.one("SELECT * FROM guests WHERE eid=? AND email=?", (eid, (email or "").strip().lower()))


def count_outbox(db: Database, eid: int, guest_id: str, kind: str) -> int:
    row = db.one("SELECT COUNT(*) c FROM outbox WHERE eid=? AND guest_id=? AND kind=? "
                 "AND status IN ('sent','pending','unknown')", (eid, guest_id, kind))
    return row["c"]
