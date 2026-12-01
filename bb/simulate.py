"""Demo: python -m bb.simulate  — runs a 45-minute event on a manual clock and prints every email."""
from __future__ import annotations

from . import classify
from .clock import ManualClock
from .db import DB
from .engine import Engine
from .transport import MemoryTransport

import io
import openpyxl


def sample_xlsx() -> bytes:
    wb = openpyxl.Workbook()
    g = wb.active
    g.title = "Guests"
    g.append(["guest_id", "name", "email", "vip"])
    for r in [("G001", "Neha Joshi", "neha@example.com", "Yes"), ("G002", "Arjun Rao", "arjun@example.com", "No"),
              ("G003", "Meera Iyer", "meera@example.com", "No"), ("G004", "Rohan Shah", "rohan@example.com", "Yes"),
              ("G005", "Kabir Sethi", "kabir@example.com", "No"), ("G006", "Isha Nair", "isha@example.com", "No")]:
        g.append(list(r))
    e = wb.create_sheet("Event")
    e.append(["event_id", "event_name", "venue_capacity", "host_email", "reminder_gap_minutes", "rsvp_window_minutes"])
    e.append(["EV-01", "Annual Client Dinner", 5, "host@example.com", 15, 45])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def main() -> None:
    clock, tr = ManualClock(), MemoryTransport()
    eng = Engine(DB(url="", path=":memory:"), tr, clock, classifier=classify.keyword_classify)
    print(eng.upload(sample_xlsx()))
    eng.tick()
    replies = {2: [("neha@example.com", "Yes! Will bring my wife. She is vegetarian")],
               5: [("arjun@example.com", "Sorry, can't make it")],
               8: [("meera@example.com", "maybe, let me check")],
               12: [("kabir@example.com", "Yes, bringing two. One vegan"), ("isha@example.com", "please stop emailing me")],
               20: [("meera@example.com", "yes, bringing 1")]}
    for minute in range(1, 50):
        for _ in range(6):
            clock.advance(10)
            for who, text in replies.get(minute, []):
                tr.deliver(who, "Re: [EV-01] invite", text)
            replies.pop(minute, None)
            eng.tick()
    for m in tr.sent:
        print(f"\nTO: {m['to']}\nSUBJECT: {m['subject']}\n{m['body']}")


if __name__ == "__main__":
    main()
