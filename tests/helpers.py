import io

import openpyxl

from bb import classify
from bb.clock import ManualClock
from bb.db import DB
from bb.engine import Engine
from bb.transport import MemoryTransport


def make_xlsx(guests, event=None, drop=None):
    wb = openpyxl.Workbook()
    g = wb.active
    g.title = "Guests"
    g.append(["guest_id", "name", "email", "vip"])
    for r in guests:
        g.append(list(r))
    e = wb.create_sheet("Event")
    e.append(["event_id", "event_name", "venue_capacity", "host_email", "reminder_gap_minutes", "rsvp_window_minutes"])
    e.append(list(event or ["EV-01", "Dinner", 10, "host@example.com", 15, 45]))
    if drop:
        del wb[drop]
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def new_engine():
    clock, tr = ManualClock(), MemoryTransport()
    eng = Engine(DB(url="", path=":memory:"), tr, clock, classifier=classify.keyword_classify)
    return eng, tr, clock


def subjects(tr, to=None):
    return [m["subject"] for m in tr.sent if to is None or m["to"] == to]


def run(eng, clock, minutes, step=10):
    for _ in range(int(minutes * 60 / step)):
        clock.advance(step)
        eng.tick()
