"""Orchestration: inbound reply handling (Phase 3) and scheduling / closing (Phase 4).

All decisions here are deterministic. The classifier is only ever asked to turn text into the schema.
"""
from __future__ import annotations

import hashlib
import json
import logging
import threading
from dataclasses import dataclass, field
from typing import Optional

from . import store, templates
from .adapters.base import EmailAdapter, InboundMessage
from .classifier import UNCLEAR, Classification, Classifier, prepare_body
from .clock import Clock
from .db import Database
from .mailer import MAX_REMINDERS, Mailer
from .outcome import compute_outcome
from .roster import EVENT_ID_RE, EventInfo, RosterResult, parse_roster

log = logging.getLogger("basil_brass.engine")

MAX_CLASSIFY_ATTEMPTS = 3


@dataclass
class SubmitResult:
    ok: bool
    errors: list[str] = field(default_factory=list)
    event_pk: Optional[int] = None
    event_id: Optional[str] = None
    host_notified: bool = False


class Engine:
    def __init__(self, db: Database, adapter: EmailAdapter, mailer: Mailer, clock: Clock,
                 classifier: Classifier):
        self.db, self.adapter, self.mailer, self.clock, self.classifier = db, adapter, mailer, clock, classifier
        self.lock = threading.RLock()
        self.max_guests: int | None = None          # public-demo safeguards (None = unlimited)
        self.max_running_events: int | None = None
        if hasattr(adapter, "set_known"):  # API-polling transports skip fetching mail we already stored
            adapter.set_known(lambda key: bool(self.db.one("SELECT 1 FROM messages WHERE msg_key=?", (key,))))

    # ------------------------------------------------------------------ inbound
    def ingest(self) -> int:
        """Poll the inbox, persist new messages, classify and apply them. Returns messages applied."""
        with self.lock:
            msgs = self.adapter.poll()
            for m in msgs:
                self._store_message(m)
            if msgs:
                self.adapter.mark_processed([m.message_id for m in msgs])
            return self._process_new()

    def _route(self, m: InboundMessage):
        cands = []
        for ev in store.running_events(self.db):
            g = store.guest_by_email(self.db, ev["id"], m.from_addr)
            if g is not None:
                cands.append((ev, g))
        if len(cands) > 1:
            tagged = [c for c in cands if f"[{c[0]['event_id']}]" in (m.subject or "")]
            cands = tagged if len(tagged) == 1 else []
        return cands[0] if len(cands) == 1 else (None, None)

    def _store_message(self, m: InboundMessage) -> None:
        key = m.message_id or hashlib.sha1(f"{m.from_addr}|{m.subject}|{m.body}".encode()).hexdigest()
        if self.db.one("SELECT 1 FROM messages WHERE msg_key=?", (key,)):
            return
        ev, g = self._route(m)
        body = prepare_body(m.body)
        self.db.execute(
            "INSERT INTO messages(msg_key,eid,guest_id,received_at,body,status) VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(msg_key) DO NOTHING",
            (key, ev["id"] if ev else None, g["guest_id"] if g else None, self.clock.now(), body,
             "new" if g else "ignored"))

    def _process_new(self) -> int:
        applied = 0
        for row in self.db.all("SELECT * FROM messages WHERE status='new' ORDER BY seq"):
            ev = store.get_event(self.db, row["eid"])
            now = self.clock.now()
            if ev["status"] != "RUNNING" or ev["deadline_at"] is None or now > ev["deadline_at"]:
                self.db.execute("UPDATE messages SET status='late' WHERE msg_key=?", (row["msg_key"],))
                continue
            try:
                cls = self.classifier.classify(row["body"])
            except Exception as exc:
                attempts = row["attempts"] + 1
                log.warning("classification failed (%s/%s): %s", attempts, MAX_CLASSIFY_ATTEMPTS, exc)
                self.db.execute("UPDATE messages SET attempts=? WHERE msg_key=?", (attempts, row["msg_key"]))
                if attempts < MAX_CLASSIFY_ATTEMPTS:
                    continue
                cls = UNCLEAR
            need_clarification = self._apply(ev, row["guest_id"], cls, now)
            self.db.execute("UPDATE messages SET status='done', result_json=? WHERE msg_key=?",
                            (json.dumps([cls.attendance, cls.plus_ones, cls.dietary]), row["msg_key"]))
            applied += 1
            if need_clarification:
                self._send_clarification(ev, row["guest_id"])
        return applied

    def _apply(self, ev, guest_id: str, cls: Classification, now: float) -> bool:
        """Deterministic state transition. Returns True if a clarification email should be sent."""
        eid = ev["id"]
        with self.db.tx():
            g = store.get_guest(self.db, eid, guest_id)
            state = g["state"]
            if state == "OPTED_OUT":
                return False  # sticky
            att = cls.attendance
            if att == "opt_out":
                self._set(eid, guest_id, "OPTED_OUT", 0, [], now, clear_seq=True)
            elif att == "no":
                self._set(eid, guest_id, "NO", 0, [], now, clear_seq=True)
            elif att == "yes":
                seq = g["yes_seq"] if state == "YES" else self.db.one(
                    "SELECT COALESCE(MAX(yes_seq),0)+1 AS n FROM guests WHERE eid=?", (eid,))["n"]
                self._set(eid, guest_id, "YES", cls.plus_ones, cls.dietary, now, seq=seq)
            else:  # maybe / unclear
                if state in ("YES", "NO", "UNCLEAR_FINAL"):
                    return False
                clar_sent = store.count_outbox(self.db, eid, guest_id, "clarification")
                if state == "CLARIFYING" and clar_sent > 0:
                    self._set(eid, guest_id, "UNCLEAR_FINAL", 0, [], now, clear_seq=True)
                    return False
                self._set(eid, guest_id, "CLARIFYING", 0, [], now, clear_seq=True)
                return True
            return False

    def _set(self, eid, guest_id, state, plus_ones, dietary, now, seq=None, clear_seq=False):
        if clear_seq:
            new_seq = None
        elif seq is not None:
            new_seq = seq
        else:
            new_seq = store.get_guest(self.db, eid, guest_id)["yes_seq"]
        self.db.execute(
            "UPDATE guests SET state=?, plus_ones=?, dietary_json=?, replied_at=?, yes_seq=? "
            "WHERE eid=? AND guest_id=?",
            (state, plus_ones, json.dumps([list(d) for d in dietary]), now, new_seq, eid, guest_id))

    def _send_clarification(self, ev, guest_id: str) -> str:
        g = store.get_guest(self.db, ev["id"], guest_id)
        subject, body = templates.clarification(g["name"], ev["event_name"])
        return self.mailer.send(ev["id"], g["email"], subject, body, kind="clarification",
                                idem_key=f"{ev['id']}:clarification:{guest_id}", guest_id=guest_id)

    # ------------------------------------------------------------------ upload
    def submit_roster(self, data: bytes) -> SubmitResult:
        with self.lock:
            res = parse_roster(data)
            now = self.clock.now()
            if not res.ok:
                return self._validation_failed(res, now)
            info = res.event
            if self.max_guests and len(res.guests) > self.max_guests:
                return SubmitResult(False, [f"This public demo is limited to {self.max_guests} guests per event "
                                            f"(your file has {len(res.guests)})."], None, info.event_id, False)
            if self.max_running_events and len(store.running_events(self.db)) >= self.max_running_events:
                return SubmitResult(False, [f"This public demo allows {self.max_running_events} running event(s) at a "
                                            "time. Wait for the current one to close."], None, info.event_id, False)
            dup = [f"An event with ID {info.event_id} already exists (running or closed); "
                   "use a different event_id for a new event."]
            if store.find_active_event(self.db, info.event_id):
                return SubmitResult(False, dup, None, info.event_id, False)
            try:
                with self.db.tx():
                    eid = store.create_event(self.db, info, "RUNNING", now)
                    store.add_guests(self.db, eid, res.guests)
            except self.db.IntegrityError:
                return SubmitResult(False, dup, None, info.event_id, False)
            self.send_initial(eid)
            return SubmitResult(True, [], eid, info.event_id, False)

    def _validation_failed(self, res: RosterResult, now: float) -> SubmitResult:
        """Invariant 6: tell the host only, send nothing to guests, start no timers."""
        rid = res.raw_event_id if res.raw_event_id and EVENT_ID_RE.match(res.raw_event_id) else "UNKNOWN"
        if not res.host_email_usable:
            return SubmitResult(False, res.errors, None, rid, False)  # nobody we may email: show on page only
        info = EventInfo(rid, "(invalid upload)", 1, res.raw_host_email, 1, 1)
        eid = store.create_event(self.db, info, "VALIDATION_FAILED", now, res.errors)
        subject, body = templates.validation_failed(res.errors)
        r = self.mailer.send(eid, res.raw_host_email, subject, body, kind="validation",
                             idem_key=f"{eid}:validation")
        return SubmitResult(False, res.errors, eid, rid, r == "sent")

    # ------------------------------------------------------------------ scheduling
    def send_initial(self, eid: int) -> None:
        """Send (or retry) the first email to every guest that hasn't had it. The RSVP window starts
        when the first one goes out."""
        ev = store.get_event(self.db, eid)
        if ev["status"] != "RUNNING":
            return
        todo = self.db.all(
            "SELECT g.* FROM guests g WHERE g.eid=? AND g.state='PENDING' AND NOT EXISTS ("
            " SELECT 1 FROM outbox o WHERE o.eid=g.eid AND o.guest_id=g.guest_id AND o.kind='initial'"
            " AND o.status IN ('sent','unknown')) ORDER BY g.guest_id", (eid,))
        first_at = ev["first_email_at"]
        for g in todo:
            subject, body = templates.initial(g["name"], ev["event_name"], ev["window_minutes"])
            r = self.mailer.send(eid, g["email"], subject, body, kind="initial",
                                 idem_key=f"{eid}:initial:{g['guest_id']}", guest_id=g["guest_id"])
            if r == "sent" and first_at is None:
                first_at = self.clock.now()
                self.db.execute("UPDATE events SET first_email_at=?, deadline_at=? WHERE id=?",
                                (first_at, first_at + ev["window_minutes"] * 60, eid))

    def tick(self) -> None:
        """Called at most every 10 seconds. Idempotent."""
        with self.lock:
            for ev in store.running_events(self.db):
                try:
                    self._tick_event(ev["id"])
                except Exception:
                    log.exception("tick failed for event %s", ev["event_id"])

    def _tick_event(self, eid: int) -> None:
        now = self.clock.now()
        self.send_initial(eid)
        ev = store.get_event(self.db, eid)
        if ev["first_email_at"] is None:
            return  # nothing has gone out yet, so there is no window to run
        if now >= ev["deadline_at"]:
            self._finalize(ev, now)
            return
        self._retry_clarifications(ev)
        self._send_reminders(ev, now)

    def _retry_clarifications(self, ev) -> None:
        for g in store.guests_of(self.db, ev["id"]):
            if g["state"] == "CLARIFYING" and store.count_outbox(self.db, ev["id"], g["guest_id"], "clarification") == 0:
                self._send_clarification(ev, g["guest_id"])

    def _send_reminders(self, ev, now: float) -> None:
        gap = ev["reminder_gap_minutes"] * 60
        for g in store.guests_of(self.db, ev["id"]):
            if g["state"] != "PENDING" or g["last_email_at"] is None or now - g["last_email_at"] < gap:
                continue
            n = store.count_outbox(self.db, ev["id"], g["guest_id"], "reminder")
            if n >= MAX_REMINDERS:
                continue
            subject, body = templates.reminder(g["name"], ev["event_name"], n + 1)
            self.mailer.send(ev["id"], g["email"], subject, body, kind="reminder",
                             idem_key=f"{ev['id']}:reminder:{g['guest_id']}:{n + 1}", guest_id=g["guest_id"])

    def _finalize(self, ev, now: float) -> None:
        """Window closed: escalate silent VIPs, tell waitlisted guests, send the host the final headcount.
        Every send is idempotent, so a failed step is simply retried on the next tick."""
        eid, host = ev["id"], ev["host_email"]
        out = compute_outcome(self.db, eid)
        by_id = {g.guest_id: g for g in out.guests}
        results = []
        for gid in out.escalations:
            subject, body = templates.escalation(gid, by_id[gid].name, ev["event_name"])
            results.append(self.mailer.send(eid, host, subject, body, kind="escalation",
                                            idem_key=f"{eid}:escalation:{gid}"))
        for gid in out.waitlisted:
            g = by_id[gid]
            subject, body = templates.waitlist(g.name, ev["event_name"])
            results.append(self.mailer.send(eid, g.email, subject, body, kind="waitlist",
                                            idem_key=f"{eid}:waitlist:{gid}", guest_id=gid))
        subject, body = templates.final_headcount(ev["event_name"], out)
        results.append(self.mailer.send(eid, host, subject, body, kind="final", idem_key=f"{eid}:final"))
        if "failed" not in results:
            self.db.execute("UPDATE events SET status='CLOSED', closed_at=? WHERE id=?", (now, eid))
