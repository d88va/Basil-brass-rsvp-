"""Read and validate the Excel roster. Pure: bytes in, (event, guests, errors) out."""
from __future__ import annotations

import io
import re
from typing import Any, Dict, List, Optional, Tuple

import openpyxl

GUEST_COLS = ["guest_id", "name", "email", "vip"]
EVENT_COLS = ["event_id", "event_name", "venue_capacity", "host_email", "reminder_gap_minutes", "rsvp_window_minutes"]
EMAIL_RE = re.compile(r"^[^@\s,;<>]+@[^@\s,;<>]+\.[^@\s,;<>]+$")
ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")
YES = {"yes", "y", "true", "1", "vip"}
NO = {"no", "n", "false", "0", ""}


def valid_email(v: Any) -> bool:
    return isinstance(v, str) and bool(EMAIL_RE.match(v.strip()))


def _cell(v: Any) -> Any:
    if isinstance(v, str):
        return v.strip()
    return v


def _sheet(wb, name: str):
    for ws in wb.worksheets:
        if ws.title.strip().lower() == name:
            return ws
    return None


def _table(ws, cols: List[str], errors: List[str], label: str):
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        errors.append(f"Sheet '{label}' is empty.")
        return None, []
    header = [str(h).strip().lower() if h is not None else "" for h in rows[0]]
    missing = [c for c in cols if c not in header]
    if missing:
        errors.append(f"Sheet '{label}' is missing column(s): {', '.join(missing)}.")
        return None, []
    idx = {c: header.index(c) for c in cols}
    out = []
    for n, r in enumerate(rows[1:], start=2):
        vals = {c: _cell(r[idx[c]]) if idx[c] < len(r) else None for c in cols}
        if all(v in (None, "") for v in vals.values()):
            continue  # blank row
        vals["_row"] = n
        out.append(vals)
    return idx, out


def _pos_int(v: Any) -> Optional[int]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return int(f) if f == int(f) and f > 0 else None


def parse(data: bytes) -> Tuple[Optional[Dict[str, Any]], List[Dict[str, Any]], List[str]]:
    errors: List[str] = []
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    except Exception:
        return None, [], ["The file could not be read as an Excel (.xlsx) workbook."]

    gws, ews = _sheet(wb, "guests"), _sheet(wb, "event")
    if gws is None:
        errors.append("The workbook has no 'Guests' sheet.")
    if ews is None:
        errors.append("The workbook has no 'Event' sheet.")

    event: Optional[Dict[str, Any]] = None
    if ews is not None:
        idx, rows = _table(ews, EVENT_COLS, errors, "Event")
        if idx is not None:
            if len(rows) != 1:
                errors.append(f"The 'Event' sheet must have exactly one row of details (found {len(rows)}).")
            if rows:
                r = rows[0]
                event = {
                    "event_id": str(r["event_id"] or ""), "name": str(r["event_name"] or ""),
                    "capacity": None, "host_email": str(r["host_email"] or ""),
                    "gap_minutes": None, "window_minutes": None,
                }
                if not event["event_id"]:
                    errors.append("Event: event_id is missing.")
                elif not ID_RE.match(event["event_id"]):
                    errors.append("Event: event_id may only contain letters, digits, '-' and '_'.")
                if not event["name"]:
                    errors.append("Event: event_name is missing.")
                if not event["host_email"]:
                    errors.append("Event: host_email is missing, so there is nobody to report to.")
                elif not valid_email(event["host_email"]):
                    errors.append(f"Event: host_email '{event['host_email']}' is not a valid email address.")
                for key, col in (("capacity", "venue_capacity"), ("gap_minutes", "reminder_gap_minutes"),
                                 ("window_minutes", "rsvp_window_minutes")):
                    n = _pos_int(r[col])
                    if n is None:
                        errors.append(f"Event: {col} must be a whole number greater than 0 (got '{r[col] if r[col] is not None else ''}').")
                    event[key] = n

    guests: List[Dict[str, Any]] = []
    if gws is not None:
        idx, rows = _table(gws, GUEST_COLS, errors, "Guests")
        if idx is not None:
            if not rows:
                errors.append("The guest list is empty.")
            seen_id, seen_email = set(), set()
            for pos, r in enumerate(rows):
                row = r["_row"]
                gid, name, email = str(r["guest_id"] or ""), str(r["name"] or ""), str(r["email"] or "")
                label = gid or f"row {row}"
                if not gid:
                    errors.append(f"Guests row {row}: guest_id is missing.")
                elif gid in seen_id:
                    errors.append(f"Guests row {row}: guest_id {gid} appears more than once.")
                seen_id.add(gid)
                if not name:
                    errors.append(f"Guest {label}: name is missing.")
                if not email:
                    errors.append(f"Guest {label}: email is missing.")
                elif not valid_email(email):
                    errors.append(f"Guest {label}: '{email}' is not a valid email address.")
                elif email.lower() in seen_email:
                    errors.append(f"Guest {label}: email {email} is already used by another guest.")
                seen_email.add(email.lower())
                v = str(r["vip"] if r["vip"] is not None else "").strip().lower()
                if v in YES:
                    vip = 1
                elif v in NO:
                    vip = 0
                else:
                    errors.append(f"Guest {label}: vip must be Yes or No (got '{r['vip']}').")
                    vip = 0
                guests.append({"guest_id": gid, "name": name, "email": email.lower(), "vip": vip, "position": pos})
    return event, guests, errors
