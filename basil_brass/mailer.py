"""The single outbound gate (invariants 2, 3, 4, 5, 6, 8).

Every email in the system goes through Mailer.send(). It enforces, deterministically:
  * recipient allowlist  = host email + this event's roster guest emails (host only if validation failed)
  * host-kind mail goes to the host only, guest-kind mail goes to roster guests only
  * subject always starts with "[<EVENT_ID>] "
  * declined / opted-out guests are never emailed
  * max 2 reminders and max 1 clarification per guest
  * idempotency via an outbox row keyed by `idem_key` (never double-send, restart safe)
"""
from __future__ import annotations

import logging
import uuid

from . import store
from .adapters.base import EmailAdapter
from .clock import Clock
from .db import Database

log = logging.getLogger("basil_brass.mailer")

HOST_KINDS = {"final", "escalation", "validation"}
GUEST_KINDS = {"initial", "reminder", "clarification", "waitlist"}
MAX_REMINDERS = 2
MAX_CLARIFICATIONS = 1
STALE_PENDING_SECONDS = 300
SILENCED_STATES = ("NO", "OPTED_OUT")


class Mailer:
    def __init__(self, db: Database, adapter: EmailAdapter, clock: Clock):
        self.db, self.adapter, self.clock = db, adapter, clock

    def recover(self) -> int:
        """At process start: a 'pending' row means we crashed between intent and confirmation. We cannot
        know whether it went out, so we mark it 'unknown' and never resend (at-most-once). Only rows older
        than STALE_PENDING_SECONDS are touched, because on serverless another live invocation may be mid-send."""
        cur = self.db.execute("UPDATE outbox SET status='unknown' WHERE status='pending' AND created_at < ?",
                              (self.clock.now() - STALE_PENDING_SECONDS,))
        return cur.rowcount

    def _block(self, eid, guest_id, kind, to, subject, reason) -> str:
        log.error("BLOCKED outbound email kind=%s to=%r: %s", kind, to, reason)
        self.db.execute(
            "INSERT INTO outbox(idem_key,eid,guest_id,kind,to_addr,subject,body,status,created_at,error)"
            " VALUES(?,?,?,?,?,?,?,'blocked',?,?)",
            (f"blocked:{uuid.uuid4().hex}", eid, guest_id, kind, to or "", subject, "", self.clock.now(), reason))
        return "blocked"

    def send(self, eid: int, to: str, subject: str, body: str, *, kind: str, idem_key: str,
             guest_id: str | None = None) -> str:
        """Returns 'sent' | 'skipped' | 'blocked' | 'failed'."""
        ev = store.get_event(self.db, eid)
        if ev is None:
            return self._block(eid, guest_id, kind, to, subject, "unknown event")
        to_n = (to or "").strip().lower()
        subject = " ".join((subject or "").split())
        prefix = f"[{ev['event_id']}] "
        if not subject.startswith(prefix):
            subject = prefix + subject

        with self.db.tx():
            host = ev["host_email"].lower()
            if kind in HOST_KINDS:
                if to_n != host:
                    return self._block(eid, guest_id, kind, to, subject, "host-kind mail to non-host")
                guest = None
            elif kind in GUEST_KINDS:
                if ev["status"] == "VALIDATION_FAILED":
                    return self._block(eid, guest_id, kind, to, subject, "validation failed: host only")
                guest = store.guest_by_email(self.db, eid, to_n)
                if guest is None:
                    return self._block(eid, guest_id, kind, to, subject, "recipient not on roster allowlist")
                if guest["state"] in SILENCED_STATES:
                    return self._block(eid, guest["guest_id"], kind, to, subject,
                                       f"guest is {guest['state']}: never email again")
                if kind == "reminder" and store.count_outbox(self.db, eid, guest["guest_id"], "reminder") >= MAX_REMINDERS:
                    return self._block(eid, guest["guest_id"], kind, to, subject, "max reminders reached")
                if kind == "clarification" and store.count_outbox(self.db, eid, guest["guest_id"], "clarification") >= MAX_CLARIFICATIONS:
                    return self._block(eid, guest["guest_id"], kind, to, subject, "max clarifications reached")
            else:
                return self._block(eid, guest_id, kind, to, subject, f"unknown kind {kind!r}")

            gid = guest["guest_id"] if guest else None
            # Atomic claim: exactly one caller (even across processes) wins the right to send this key.
            claimed = self.db.execute(
                "INSERT INTO outbox(idem_key,eid,guest_id,kind,to_addr,subject,body,status,created_at)"
                " VALUES(?,?,?,?,?,?,?,'pending',?) ON CONFLICT(idem_key) DO NOTHING",
                (idem_key, eid, gid, kind, to_n, subject, body, self.clock.now())).rowcount == 1
            if not claimed:  # already exists: only a definite earlier failure may be retried
                claimed = self.db.execute(
                    "UPDATE outbox SET status='pending', error=NULL WHERE idem_key=? AND status='failed'",
                    (idem_key,)).rowcount == 1
            if not claimed:
                return "skipped"

        try:
            self.adapter.send(to_n, subject, body)
        except Exception as exc:  # transport failure: safe to retry later
            log.warning("send failed key=%s: %s", idem_key, exc)
            self.db.execute("UPDATE outbox SET status='failed', error=? WHERE idem_key=?", (str(exc)[:500], idem_key))
            return "failed"
        now = self.clock.now()
        with self.db.tx():
            self.db.execute("UPDATE outbox SET status='sent', sent_at=? WHERE idem_key=?", (now, idem_key))
            if gid:
                self.db.execute("UPDATE guests SET last_email_at=? WHERE eid=? AND guest_id=?", (now, eid, gid))
        return "sent"
