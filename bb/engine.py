"""Deterministic engine. All state is in the database; every step is safe to repeat."""
from __future__ import annotations

import json
import re
import time
from typing import Any, Dict, List, Optional

from . import classify as clf
from . import config, roster, seating
from .clock import Clock
from .db import DB
from .mailer import Mailer
from .report import final_body
from .transport import Transport

MAX_CLASSIFY_ATTEMPTS = 3


class Engine:
    def __init__(self, db: DB, transport: Transport, clock: Clock, classifier=None):
        self.db, self.transport, self.clock = db, transport, clock
        self.mailer = Mailer(db, transport, clock)
        self.classifier = classifier or clf.classify

    # ------------------------------------------------------------ upload
    def upload(self, data: bytes) -> Dict[str, Any]:
        event, guests, errors = roster.parse(data)
        now = self.clock.now()
        eid = (event or {}).get("event_id") or ""
        if not eid or not roster.ID_RE.match(eid):
            eid = "UNKNOWN"
        existing = self.db.one("SELECT status FROM events WHERE event_id=?", (eid,))
        if existing and existing["status"] != "VALIDATION_FAILED":
            return {"ok": False, "event_id": eid, "errors": [f"Event {eid} has already been uploaded ({existing['status']}). "
                                                              "Nothing was sent."]}
        self.db.x("DELETE FROM guests WHERE event_id=?", (eid,))
        self.db.x("DELETE FROM events WHERE event_id=?", (eid,))
        if errors:
            self.db.x("INSERT INTO events (event_id,name,capacity,host_email,gap_minutes,window_minutes,status,errors,uploaded_at)"
                      " VALUES (?,?,?,?,?,?,'VALIDATION_FAILED',?,?)",
                      (eid, (event or {}).get("name"), (event or {}).get("capacity"), (event or {}).get("host_email"),
                       (event or {}).get("gap_minutes"), (event or {}).get("window_minutes"), json.dumps(errors), now))
            host_ok = bool(event) and roster.valid_email(event["host_email"])
            if host_ok:
                body = "Your guest list could not be processed, and nothing was sent to any guest.\n\nWhat to fix:\n" + \
                       "\n".join(f"- {e}" for e in errors) + "\n\nFix the file and upload it again."
                self.mailer.send(eid, "validation", "Guest list could not be processed", body)
            return {"ok": False, "event_id": eid, "errors": errors, "host_notified": host_ok}
        self.db.x("INSERT INTO events (event_id,name,capacity,host_email,gap_minutes,window_minutes,status,uploaded_at)"
                  " VALUES (?,?,?,?,?,?,'RUNNING',?)",
                  (eid, event["name"], event["capacity"], event["host_email"].lower(), event["gap_minutes"],
                   event["window_minutes"], now))
        for g in guests:
            self.db.x("INSERT INTO guests (event_id,guest_id,position,name,email,vip) VALUES (?,?,?,?,?,?)",
                      (eid, g["guest_id"], g["position"], g["name"], g["email"], g["vip"]))
        return {"ok": True, "event_id": eid, "guests": len(guests), "errors": []}

    # ------------------------------------------------------------ tick
    def tick(self) -> None:
        """One scheduler step: poll inbox, process replies, send due mail, close windows."""
        self.reclaim_stale_outbox()
        self.poll()
        self.process_messages()
        for ev in self.db.q("SELECT * FROM events WHERE status IN ('RUNNING','CLOSING')"):
            if ev["status"] == "RUNNING":
                self.advance(ev)
            ev = self.db.one("SELECT * FROM events WHERE event_id=?", (ev["event_id"],))
            if ev["status"] == "CLOSING":
                self.finish_close(ev)

    def reclaim_stale_outbox(self) -> None:
        # a row stuck 'claimed' means we died mid-send: never resend (at-most-once), mark unknown
        self.db.x("UPDATE outbox SET status='unknown' WHERE status='claimed' AND created_at < ?", (self.clock.now() - 300,))

    # ------------------------------------------------------------ outbound
    def advance(self, ev: Dict[str, Any]) -> None:
        eid, now = ev["event_id"], self.clock.now()
        guests = self.db.q("SELECT * FROM guests WHERE event_id=? ORDER BY position", (eid,))
        # 1. first email to everyone (window starts when the first one is actually sent)
        for g in guests:
            if g["last_email_at"] is None:
                self.mailer.send(eid, "initial", f"You're invited: {ev['name']}", self.initial_body(ev, g),
                                 g["guest_id"])
        if ev["started_at"] is None:
            first = self.db.one("SELECT MIN(sent_at) AS t FROM outbox WHERE event_id=? AND kind='initial' AND status='sent'", (eid,))
            if not first or first["t"] is None:
                return
            self.db.x("UPDATE events SET started_at=?, deadline_at=? WHERE event_id=?",
                      (first["t"], first["t"] + ev["window_minutes"] * 60, eid))
            ev = self.db.one("SELECT * FROM events WHERE event_id=?", (eid,))
        # 2. deadline reached: close
        if now >= ev["deadline_at"]:
            self.close(ev)
            return
        # 3. clarifications (one per guest) and reminders (max 2, gap measured from last email to that guest)
        for g in self.db.q("SELECT * FROM guests WHERE event_id=? ORDER BY position", (eid,)):
            if g["clar_pending"]:
                r = self.mailer.send(eid, "clarification", "Quick question about your RSVP",
                                     self.clarify_body(ev, g), g["guest_id"])
                if r == "sent" or r.startswith("skipped"):
                    self.db.x("UPDATE guests SET clar_pending=0 WHERE event_id=? AND guest_id=?", (eid, g["guest_id"]))
            elif (g["status"] == "PENDING" and g["clarifications"] == 0 and g["reminders"] < config.MAX_REMINDERS
                  and g["last_email_at"] is not None and now - g["last_email_at"] >= ev["gap_minutes"] * 60):
                n = g["reminders"] + 1
                self.mailer.send(eid, "reminder", f"Reminder: {ev['name']}", self.reminder_body(ev, g),
                                 g["guest_id"], idem=f"{eid}:{g['guest_id']}:reminder{n}")

    def initial_body(self, ev, g) -> str:
        return (f"Hi {g['name']},\n\nYou are invited to {ev['name']}. Please reply to this email and tell us:\n"
                "1. Are you coming?\n2. Are you bringing anyone? If so, how many people?\n"
                "3. Do you or your guests have any dietary requirements?\n\nThank you,\nBasil & Brass Events")

    def reminder_body(self, ev, g) -> str:
        return (f"Hi {g['name']},\n\nA gentle reminder: we have not heard back about {ev['name']}. Could you reply with "
                "whether you are coming, how many guests you are bringing, and any dietary requirements?\n\n"
                "If you would rather not hear from us, just say so and we will stop.\n\nBasil & Brass Events")

    def clarify_body(self, ev, g) -> str:
        return (f"Hi {g['name']},\n\nThanks for replying about {ev['name']}. We could not tell for sure: are you coming, "
                "yes or no? If yes, how many people in total are you bringing, and any dietary requirements?\n\n"
                "Basil & Brass Events")

    # ------------------------------------------------------------ inbound
    def poll(self) -> None:
        own = config.env("GMAIL_ADDRESS").lower()
        batch = sorted(enumerate(self.transport.poll()), key=lambda im: (im[1].get("received_ts") or 0, im[0]))
        now = self.clock.now()
        for i, (_, m) in enumerate(batch):
            if own and m["from_email"].lower() == own:
                try:  # the system never takes replies from its own address (e.g. its own sent mail)
                    self.transport.ack(m["message_id"])
                except Exception:  # noqa: BLE001
                    pass
                continue
            guests = self.db.q("SELECT g.*, e.status AS ev_status FROM guests g JOIN events e ON e.event_id=g.event_id "
                               "WHERE g.email=? AND e.status='RUNNING'", (m["from_email"].lower(),))
            target = None
            if len(guests) == 1:
                target = guests[0]
            elif len(guests) > 1:
                tag = re.search(r"\[([A-Za-z0-9_-]+)\]", m.get("subject", ""))
                target = next((g for g in guests if tag and g["event_id"] == tag.group(1)), None)
            # replies from anyone not on a running roster (host, caterer, strangers) are ignored
            # A reply counts by when it was SENT, not when a late scheduler happened to read it. The mail server's
            # arrival time is used when it is trustworthy (real time); the poll index keeps same-second replies in order.
            ts = m.get("received_ts") if config.time_scale() == 1 else None
            at = (min(ts, now) if ts else now) + i * 1e-6
            self.db.x("INSERT INTO messages (message_id,event_id,guest_id,from_email,subject,body,received_at,processed) "
                      "VALUES (?,?,?,?,?,?,?,?) ON CONFLICT (message_id) DO NOTHING",
                      (m["message_id"], target["event_id"] if target else None, target["guest_id"] if target else None,
                       m["from_email"], m.get("subject", ""), m.get("body", ""), at, 0 if target else 1))
            try:
                self.transport.ack(m["message_id"])
            except Exception:  # noqa: BLE001
                pass

    def process_messages(self) -> None:
        for m in self.db.q("SELECT * FROM messages WHERE processed=0 ORDER BY received_at, message_id"):
            ev = self.db.one("SELECT * FROM events WHERE event_id=?", (m["event_id"],))
            if not ev or ev["status"] != "RUNNING" or (ev["deadline_at"] and m["received_at"] >= ev["deadline_at"]):
                self.db.x("UPDATE messages SET processed=1 WHERE message_id=?", (m["message_id"],))
                continue  # arrived after the window closed: ignored
            if m["classification"]:
                result = json.loads(m["classification"])
            else:
                try:
                    result = self.classifier(m["body"])
                except Exception:  # noqa: BLE001
                    n = m["attempts"] + 1
                    self.db.x("UPDATE messages SET attempts=? WHERE message_id=?", (n, m["message_id"]))
                    if n < MAX_CLASSIFY_ATTEMPTS:
                        continue  # retry on a later poll
                    result = dict(clf.UNCLEAR)
                self.db.x("UPDATE messages SET classification=? WHERE message_id=?", (json.dumps(result), m["message_id"]))
            self.apply(m["event_id"], m["guest_id"], result)
            self.db.x("UPDATE messages SET processed=1 WHERE message_id=?", (m["message_id"],))

    def apply(self, eid: str, gid: str, r: Dict[str, Any]) -> None:
        g = self.db.one("SELECT * FROM guests WHERE event_id=? AND guest_id=?", (eid, gid))
        if not g or g["status"] == "OPTED_OUT":
            return
        att = r["attendance"]
        if att == "opt_out":
            self.db.x("UPDATE guests SET status='OPTED_OUT', clar_pending=0 WHERE event_id=? AND guest_id=?", (eid, gid))
        elif att == "no":
            self.db.x("UPDATE guests SET status='NO', plus_ones=0, dietary='{}', clar_pending=0 WHERE event_id=? AND guest_id=?", (eid, gid))
        elif att == "yes":
            diet: Dict[str, int] = {}
            for d in r.get("dietary", []):
                diet[d["requirement"]] = min(diet.get(d["requirement"], 0) + d["count"], r["plus_ones"] + 1)
            seq = g["reply_seq"]
            if g["status"] != "YES" or not seq:
                top = self.db.one("SELECT COALESCE(MAX(reply_seq),0) AS m FROM guests WHERE event_id=?", (eid,))["m"]
                seq = top + 1
            self.db.x("UPDATE guests SET status='YES', plus_ones=?, dietary=?, reply_seq=?, clar_pending=0 "
                      "WHERE event_id=? AND guest_id=?", (r["plus_ones"], json.dumps(diet), seq, eid, gid))
        else:  # unclear
            if g["status"] in ("YES", "NO"):
                return  # they already gave a clear answer; a vague follow-up changes nothing
            if g["clarifications"] == 0:
                self.db.x("UPDATE guests SET clar_pending=1 WHERE event_id=? AND guest_id=?", (eid, gid))
            else:  # still unclear after the one clarification: counted as not attending
                self.db.x("UPDATE guests SET status='UNCLEAR' WHERE event_id=? AND guest_id=?", (eid, gid))

    # ------------------------------------------------------------ close
    def close(self, ev: Dict[str, Any]) -> None:
        """Compute final statuses and seating once, then move to CLOSING (emails are retried until sent)."""
        eid = ev["event_id"]
        guests = self.db.q("SELECT * FROM guests WHERE event_id=?", (eid,))
        parties = [{"guest_id": g["guest_id"], "vip": g["vip"], "seq": g["reply_seq"], "seats": 1 + g["plus_ones"]}
                   for g in guests if g["status"] == "YES"]
        seated, _ = seating.allocate(ev["capacity"], parties)
        total = 0
        for g in guests:
            if g["status"] == "YES":
                if g["guest_id"] in seated:
                    fs, seats = "ATTENDING", 1 + g["plus_ones"]
                    total += seats
                else:
                    fs, seats = "WAITLISTED", 0
            elif g["status"] in ("NO", "OPTED_OUT"):
                fs, seats = "DECLINED", 0
            else:
                fs, seats = "NO_REPLY", 0
            self.db.x("UPDATE guests SET final_status=?, final_seats=? WHERE event_id=? AND guest_id=?",
                      (fs, seats, eid, g["guest_id"]))
        self.db.x("UPDATE events SET status='CLOSING', closed_at=?, total_headcount=? WHERE event_id=?",
                  (self.clock.now(), total, eid))

    def finish_close(self, ev: Dict[str, Any]) -> None:
        eid = ev["event_id"]
        guests = self.db.q("SELECT * FROM guests WHERE event_id=? ORDER BY position", (eid,))
        ok = True
        for g in guests:
            if g["final_status"] == "WAITLISTED":
                r = self.mailer.send(eid, "waitlist", f"{ev['name']}: you are on the waitlist",
                                     f"Hi {g['name']},\n\nThank you for replying. The venue is full, so you are on the "
                                     f"waitlist for {ev['name']} and are not confirmed. We will only be able to offer a seat "
                                     "if one opens up.\n\nBasil & Brass Events", g["guest_id"])
                ok &= r == "sent" or r.startswith("skipped")
        for g in guests:
            if g["vip"] and g["final_status"] == "NO_REPLY":
                why = "has not replied" if g["status"] == "PENDING" else "replied but the answer stayed unclear"
                r = self.mailer.send(eid, "escalation", f"ESCALATION [{g['guest_id']}]",
                                     f"VIP {g['name']} ({g['email']}) {why} and the RSVP window has closed. They are NOT "
                                     "counted in the headcount. Whether to hold a seat is your call.", g["guest_id"],
                                     idem=f"{eid}:{g['guest_id']}:escalation")
                ok &= r == "sent" or r.startswith("skipped")
        r = self.mailer.send(eid, "final", "Final headcount", final_body(guests, ev["total_headcount"]))
        ok &= r == "sent" or r.startswith("skipped")
        if ok:
            self.db.x("UPDATE events SET status='CLOSED' WHERE event_id=?", (eid,))

    # ------------------------------------------------------------ runner
    def acquire_lease(self, seconds: float) -> bool:
        now = time.time()
        self.db.x("INSERT INTO lease (name,expires_at) VALUES ('cycle',0) ON CONFLICT (name) DO NOTHING")
        return self.db.x("UPDATE lease SET expires_at=? WHERE name='cycle' AND expires_at < ?", (now + seconds, now)) == 1

    def try_tick(self, seconds: float = 30.0) -> bool:
        """Run one tick if no other cycle holds the lease. Lets a page view keep a running event fresh
        even when the scheduler is late."""
        if not self.acquire_lease(seconds):
            return False
        try:
            self.tick()
        finally:
            self.release_lease()
        return True

    def release_lease(self) -> None:
        self.db.x("UPDATE lease SET expires_at=0 WHERE name='cycle'")

    def cycle(self, seconds: float = 50.0, tick_every: float = 10.0) -> int:
        """Run ticks every `tick_every` (virtual) seconds for about `seconds` real seconds."""
        if not self.acquire_lease(seconds + 20):
            return 0
        n, scale = 0, config.time_scale()
        try:
            end = time.time() + seconds
            while True:
                self.tick()
                n += 1
                if time.time() + tick_every / scale >= end:
                    break
                self.clock.sleep(tick_every)
        finally:
            self.release_lease()
        return n
