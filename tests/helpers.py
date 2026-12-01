"""Test helpers: build roster workbooks in memory."""
from io import BytesIO

import openpyxl

GUEST_HEADER = ["guest_id", "name", "email", "vip"]
EVENT_HEADER = [
    "event_id", "event_name", "venue_capacity", "host_email",
    "reminder_gap_minutes", "rsvp_window_minutes",
]
DEFAULT_EVENT = ["EV-01", "Annual Client Dinner", 60, "host@example.com", 15, 45]
DEFAULT_GUESTS = [
    ["G001", "Neha Joshi", "neha.joshi@example.com", "Yes"],
    ["G002", "Raj Mehta", "raj.mehta@example.com", "No"],
    ["G003", "Asha Rao", "asha.rao@example.com", "No"],
]


def make_workbook(guests=DEFAULT_GUESTS, event=DEFAULT_EVENT, *, guest_sheet="Guests",
                  event_sheet="Event", guest_header=GUEST_HEADER, event_header=EVENT_HEADER,
                  event_rows=None) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    if guest_sheet is not None:
        ws = wb.create_sheet(guest_sheet)
        ws.append(list(guest_header))
        for g in guests:
            ws.append(list(g))
    if event_sheet is not None:
        ws = wb.create_sheet(event_sheet)
        ws.append(list(event_header))
        rows = event_rows if event_rows is not None else ([event] if event is not None else [])
        for r in rows:
            ws.append(list(r))
    buf = BytesIO()
    wb.save(buf)
    return buf.getvalue()
