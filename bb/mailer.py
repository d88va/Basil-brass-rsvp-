"""The ONLY path to the transport. Every outbound rule is enforced here, whatever the caller does:
 - recipient is a roster guest of that event, or the host (allowlist; the caterer can never be reached)
 - subject always starts with [EVENT_ID]
 - declined / opted-out guests are never emailed
 - max 2 reminders and 1 clarification per guest
 - an event whose file failed validation sends to the host only
 - each email has an idempotency key claimed before sending (never double-send)"""
from __future__ import annotations

from typing import Optional

from . import config
from .clock import Clock
from .db import DB
from .transport import Transport

GUEST_KINDS = {"initial", "reminder", "clarification", "waitlist"}
HOST_KINDS = {"final", "escalation", "validation"}


class Mailer:
    def __init__(self, db: DB, transport: Transport, clock: Clock):
        self.db, self.transport, self.clock = db, transport, clock

    def send(self, event_id: str, kind: str, subject: str, body: str,
             guest_id: Optional[str] = None, idem: Optional[str] = None) -> str:
        """Returns 'sent', 'failed' (will be retried) or 'skipped: <reason>'."""
        ev = self.db.one("SELECT * FROM events WHERE event_id=?", (event_id,))
        if not ev:
            return "skipped: unknown event"
        idem = idem or f"{event_id}:{guest_id or 'host'}:{kind}"
        guest = None
        if kind in GUEST_KINDS:
            if ev["status"] == "VALIDATION_FAILED":
                return "skipped: event failed validation"
            guest = self.db.one("SELECT * FROM guests WHERE event_id=? AND guest_id=?", (event_id, guest_id))
            if not guest:
                return "skipped: recipient is not on the roster"
            if guest["status"] in ("NO", "OPTED_OUT"):
                return "skipped: guest declined or opted out"
            if kind == "reminder" and guest["reminders"] >= config.MAX_REMINDERS:
                return "skipped: reminder cap reached"
            if kind == "clarification" and guest["clarifications"] >= config.MAX_CLARIFICATIONS:
                return "skipped: clarification cap reached"
            to = guest["email"]
        elif kind in HOST_KINDS:
            to = (ev["host_email"] or "").lower()
            if not to:
                return "skipped: no host email"
        else:
            return "skipped: unknown kind"

        allowed = {g["email"] for g in self.db.q("SELECT email FROM guests WHERE event_id=?", (event_id,))}
        allowed.add((ev["host_email"] or "").lower())
        if to not in allowed:
            return "skipped: recipient not allowed"

        full_subject = f"[{event_id}] {subject}"
        now = self.clock.now()
        n = self.db.x("INSERT INTO outbox (idem_key,event_id,guest_id,kind,to_email,subject,body,status,created_at) "
                      "VALUES (?,?,?,?,?,?,?,'claimed',?) ON CONFLICT (idem_key) DO NOTHING",
                      (idem, event_id, guest_id, kind, to, full_subject, body, now))
        if n == 0:  # already exists: only a previously failed send may be retried
            n = self.db.x("UPDATE outbox SET status='claimed' WHERE idem_key=? AND status='failed'", (idem,))
            if n == 0:
                return "skipped: already sent"
        try:
            self.transport.send(to, full_subject, body)
        except Exception as e:  # noqa: BLE001
            self.db.x("UPDATE outbox SET status='failed', error=? WHERE idem_key=?", (str(e)[:300], idem))
            return "failed"
        self.db.x("UPDATE outbox SET status='sent', sent_at=? WHERE idem_key=?", (self.clock.now(), idem))
        if guest is not None:
            col = {"reminder": ", reminders=reminders+1", "clarification": ", clarifications=clarifications+1"}.get(kind, "")
            self.db.x(f"UPDATE guests SET last_email_at=?{col} WHERE event_id=? AND guest_id=?",
                      (self.clock.now(), event_id, guest_id))
        return "sent"
