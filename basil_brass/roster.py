"""Roster workbook parsing and validation. Pure, deterministic, no I/O besides the bytes given."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from io import BytesIO
from typing import Any, Optional

import openpyxl

EMAIL_RE = re.compile(r"^[A-Za-z0-9._%+\-']+@[A-Za-z0-9\-]+(\.[A-Za-z0-9\-]+)+$")
EVENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_\-]{0,31}$")
MAX_WINDOW_MINUTES = 120  # owner expects the window to close within two hours of upload

GUEST_COLS = ["guest_id", "name", "email", "vip"]
EVENT_COLS = ["event_id", "event_name", "venue_capacity", "host_email",
              "reminder_gap_minutes", "rsvp_window_minutes"]


@dataclass
class GuestRow:
    guest_id: str
    name: str
    email: str
    vip: bool


@dataclass
class EventInfo:
    event_id: str
    event_name: str
    venue_capacity: int
    host_email: str
    reminder_gap_minutes: int
    rsvp_window_minutes: int


@dataclass
class RosterResult:
    errors: list[str] = field(default_factory=list)
    event: Optional[EventInfo] = None
    guests: list[GuestRow] = field(default_factory=list)
    # Raw best-effort values so a failure email can still be addressed/labelled.
    raw_event_id: Optional[str] = None
    raw_host_email: Optional[str] = None

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def host_email_usable(self) -> bool:
        return bool(self.raw_host_email and EMAIL_RE.match(self.raw_host_email))


def is_valid_email(value: str) -> bool:
    return bool(value and EMAIL_RE.match(value))


def _text(v: Any) -> str:
    return "" if v is None else str(v).strip()


def _int(v: Any) -> Optional[int]:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, int):
        return v
    if isinstance(v, float):
        return int(v) if v.is_integer() else None
    s = str(v).strip()
    if not s:
        return None
    try:
        f = float(s)
    except ValueError:
        return None
    return int(f) if f.is_integer() else None


def _find_sheet(wb, name: str):
    for ws in wb.worksheets:
        if ws.title.strip().lower() == name:
            return ws
    return None


def _rows(ws, required: list[str], label: str, errors: list[str]):
    """Return list of (row_number, {col: value}) for non-blank rows."""
    it = ws.iter_rows(values_only=True)
    header = next(it, None)
    if header is None:
        errors.append(f"Sheet '{label}' is empty (no header row).")
        return None
    cols = {_text(h).lower(): i for i, h in enumerate(header) if h is not None}
    missing = [c for c in required if c not in cols]
    if missing:
        errors.append(f"Sheet '{label}' is missing column(s): {', '.join(missing)}.")
        return None
    out = []
    for n, row in enumerate(it, start=2):
        if all(_text(c) == "" for c in row):
            continue
        out.append((n, {c: (row[cols[c]] if cols[c] < len(row) else None) for c in required}))
    return out


def parse_roster(data: bytes) -> RosterResult:
    res = RosterResult()
    errors = res.errors
    try:
        wb = openpyxl.load_workbook(BytesIO(data), data_only=True)
    except Exception:
        errors.append("The file could not be read as an Excel (.xlsx) workbook.")
        return res

    guests_ws = _find_sheet(wb, "guests")
    event_ws = _find_sheet(wb, "event")
    if guests_ws is None:
        errors.append("Missing sheet: 'Guests'.")
    if event_ws is None:
        errors.append("Missing sheet: 'Event'.")

    # ---- Event sheet ----
    ev_vals = None
    if event_ws is not None:
        rows = _rows(event_ws, EVENT_COLS, "Event", errors)
        if rows is not None:
            if len(rows) != 1:
                errors.append(f"Sheet 'Event' must have exactly one data row (found {len(rows)}).")
            if rows:
                ev_vals = rows[0][1]
    if ev_vals is not None:
        res.raw_event_id = _text(ev_vals["event_id"]) or None
        res.raw_host_email = _text(ev_vals["host_email"]).lower() or None
        eid = _text(ev_vals["event_id"])
        if not eid:
            errors.append("Event: event_id is missing.")
        elif not EVENT_ID_RE.match(eid):
            errors.append("Event: event_id may only contain letters, digits, '-' and '_' (max 32).")
        ename = _text(ev_vals["event_name"])
        if not ename:
            errors.append("Event: event_name is missing.")
        host = _text(ev_vals["host_email"]).lower()
        if not host:
            errors.append("Event: host_email is missing.")
        elif not is_valid_email(host):
            errors.append(f"Event: host_email '{host}' is not a valid email address.")
        nums = {}
        for col in ("venue_capacity", "reminder_gap_minutes", "rsvp_window_minutes"):
            n = _int(ev_vals[col])
            if n is None or n <= 0:
                errors.append(f"Event: {col} must be a whole number greater than 0.")
            nums[col] = n
        w = nums["rsvp_window_minutes"]
        if w is not None and w > MAX_WINDOW_MINUTES:
            errors.append(f"Event: rsvp_window_minutes ({w}) exceeds the {MAX_WINDOW_MINUTES}-minute limit.")
        if not any(e.startswith("Event:") for e in errors) and ev_vals is not None:
            res.event = EventInfo(eid, ename, nums["venue_capacity"], host,
                                  nums["reminder_gap_minutes"], nums["rsvp_window_minutes"])

    # ---- Guests sheet ----
    if guests_ws is not None:
        rows = _rows(guests_ws, GUEST_COLS, "Guests", errors)
        if rows is not None:
            if not rows:
                errors.append("The Guests sheet has no guests.")
            seen_ids: dict[str, int] = {}
            seen_emails: dict[str, int] = {}
            parsed: list[GuestRow] = []
            for n, r in rows:
                gid = _text(r["guest_id"])
                label = gid or f"row {n}"
                if not gid:
                    errors.append(f"Guests row {n}: guest_id is missing.")
                elif gid in seen_ids:
                    errors.append(f"Duplicate guest id {gid} (rows {seen_ids[gid]} and {n}).")
                else:
                    seen_ids[gid] = n
                name = _text(r["name"])
                if not name:
                    errors.append(f"Guest {label}: name is missing.")
                email = _text(r["email"]).lower()
                if not email:
                    errors.append(f"Guest {label}: email is missing.")
                elif not is_valid_email(email):
                    errors.append(f"Guest {label}: email '{email}' is not a valid email address.")
                elif email in seen_emails:
                    errors.append(f"Duplicate email {email} (rows {seen_emails[email]} and {n}).")
                else:
                    seen_emails[email] = n
                vip_raw = _text(r["vip"]).lower()
                if vip_raw in ("yes", "y", "true", "1"):
                    vip = True
                elif vip_raw in ("", "no", "n", "false", "0"):
                    vip = False
                else:
                    errors.append(f"Guest {label}: vip must be Yes or No (got '{_text(r['vip'])}').")
                    vip = False
                parsed.append(GuestRow(gid, name, email, vip))
            if not errors:
                res.guests = parsed
    if errors:
        res.guests = []  # never hand a partially-valid roster to the engine
    return res
