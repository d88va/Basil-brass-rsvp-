from bb import roster
from tests.helpers import make_xlsx

G = [("G001", "A", "a@x.com", "Yes"), ("G002", "B", "b@x.com", "No")]


def test_valid():
    ev, guests, errs = roster.parse(make_xlsx(G))
    assert not errs and ev["capacity"] == 10 and [g["vip"] for g in guests] == [1, 0]


def test_missing_sheet():
    _, _, errs = roster.parse(make_xlsx(G, drop="Event"))
    assert any("Event" in e for e in errs)


def test_empty_list():
    _, _, errs = roster.parse(make_xlsx([]))
    assert any("empty" in e for e in errs)


def test_guest_without_email():
    _, _, errs = roster.parse(make_xlsx([("G001", "A", None, "No")]))
    assert any("G001" in e and "email" in e for e in errs)


def test_no_host_email():
    _, _, errs = roster.parse(make_xlsx(G, event=["EV-01", "D", 10, None, 15, 45]))
    assert any("host_email" in e for e in errs)


def test_duplicates_and_bad_numbers():
    _, _, errs = roster.parse(make_xlsx(G + [("G001", "C", "a@x.com", "No")], event=["EV-01", "D", 0, "h@x.com", "x", 45]))
    assert any("more than once" in e for e in errs) and any("already used" in e for e in errs)
    assert any("venue_capacity" in e for e in errs) and any("reminder_gap_minutes" in e for e in errs)


def test_not_excel():
    _, _, errs = roster.parse(b"hello")
    assert errs
