from pathlib import Path

import pytest

from basil_brass.roster import parse_roster
from tests.helpers import DEFAULT_EVENT, DEFAULT_GUESTS, make_workbook

TEMPLATE = Path(__file__).resolve().parent.parent / "samples" / "BasilBrass_Input_Template.xlsx"


def errs(data):
    return parse_roster(data).errors


def test_valid_roster():
    r = parse_roster(make_workbook())
    assert r.ok and r.errors == []
    assert r.event.event_id == "EV-01"
    assert r.event.venue_capacity == 60
    assert r.event.reminder_gap_minutes == 15
    assert r.event.rsvp_window_minutes == 45
    assert r.event.host_email == "host@example.com"
    assert [g.guest_id for g in r.guests] == ["G001", "G002", "G003"]
    assert r.guests[0].vip is True and r.guests[1].vip is False


def test_template_file_is_valid():
    r = parse_roster(TEMPLATE.read_bytes())
    assert r.ok, r.errors


def test_emails_are_normalised():
    g = [["G001", " Neha ", " Neha.Joshi@Example.COM ", "yes"]]
    r = parse_roster(make_workbook(guests=g))
    assert r.guests[0].email == "neha.joshi@example.com"
    assert r.guests[0].name == "Neha"
    assert r.guests[0].vip is True


def test_blank_vip_means_no():
    g = [["G001", "A", "a@example.com", None]]
    assert parse_roster(make_workbook(guests=g)).guests[0].vip is False


def test_not_an_excel_file():
    r = parse_roster(b"this is not a workbook")
    assert not r.ok and any("Excel" in e for e in r.errors)


def test_missing_guest_sheet():
    assert any("Guests" in e for e in errs(make_workbook(guest_sheet=None)))


def test_missing_event_sheet():
    assert any("Event" in e for e in errs(make_workbook(event_sheet=None)))


def test_empty_guest_list():
    e = errs(make_workbook(guests=[]))
    assert any("no guests" in x.lower() for x in e)


def test_guest_with_no_email():
    g = DEFAULT_GUESTS + [["G004", "No Mail", None, "No"]]
    e = errs(make_workbook(guests=g))
    assert any("G004" in x and "email" in x.lower() for x in e)


def test_guest_with_invalid_email():
    g = [["G001", "A", "not-an-email", "No"]]
    assert any("G001" in x for x in errs(make_workbook(guests=g)))


def test_event_with_no_host_email():
    ev = list(DEFAULT_EVENT)
    ev[3] = None
    r = parse_roster(make_workbook(event=ev))
    assert not r.ok and any("host" in x.lower() for x in r.errors)
    assert r.host_email_usable is False


def test_host_email_usable_when_other_errors():
    r = parse_roster(make_workbook(guests=[]))
    assert not r.ok and r.host_email_usable is True and r.event.host_email == "host@example.com"


def test_duplicate_guest_ids_and_emails():
    g = [["G001", "A", "a@example.com", "No"], ["G001", "B", "b@example.com", "No"],
         ["G002", "C", "a@example.com", "No"]]
    e = errs(make_workbook(guests=g))
    assert any("duplicate guest id" in x.lower() for x in e)
    assert any("duplicate email" in x.lower() for x in e)


def test_bad_vip_value():
    g = [["G001", "A", "a@example.com", "maybe"]]
    assert any("vip" in x.lower() for x in errs(make_workbook(guests=g)))


@pytest.mark.parametrize("idx,val", [(2, 0), (2, -5), (2, "abc"), (2, None), (2, 10.5),
                                     (4, 0), (4, "x"), (5, 0), (5, None), (5, 121)])
def test_bad_numbers(idx, val):
    ev = list(DEFAULT_EVENT)
    ev[idx] = val
    assert not parse_roster(make_workbook(event=ev)).ok


def test_numeric_strings_and_floats_accepted():
    ev = ["EV-02", "X", "60.0", "h@example.com", "15", 45.0]
    r = parse_roster(make_workbook(event=ev))
    assert r.ok and r.event.venue_capacity == 60 and r.event.rsvp_window_minutes == 45


def test_missing_event_id_and_name():
    ev = list(DEFAULT_EVENT)
    ev[0] = None
    r = parse_roster(make_workbook(event=ev))
    assert not r.ok and any("event_id" in x for x in r.errors)


def test_event_id_must_be_safe_for_subject():
    ev = list(DEFAULT_EVENT)
    ev[0] = "EV 01\nBcc: x"
    assert not parse_roster(make_workbook(event=ev)).ok


def test_event_sheet_needs_exactly_one_row():
    assert not parse_roster(make_workbook(event_rows=[])).ok
    assert not parse_roster(make_workbook(event_rows=[DEFAULT_EVENT, DEFAULT_EVENT])).ok


def test_missing_columns():
    r = parse_roster(make_workbook(guest_header=["guest_id", "name", "email"]))
    assert any("vip" in x for x in r.errors)


def test_multiple_errors_all_reported():
    g = [["G001", "A", None, "No"], ["G002", "B", "bad", "No"]]
    ev = list(DEFAULT_EVENT)
    ev[2] = 0
    assert len(errs(make_workbook(guests=g, event=ev))) >= 3


def test_blank_rows_ignored():
    g = DEFAULT_GUESTS + [[None, None, None, None]]
    assert parse_roster(make_workbook(guests=g)).ok
