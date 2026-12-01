from fastapi.testclient import TestClient

from basil_brass.app import create_app
from tests.helpers import DEFAULT_EVENT, DEFAULT_GUESTS, make_workbook

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def client(env):
    return TestClient(create_app(engine=env.engine, start_runner=False))


def upload(c, data, name="roster.xlsx"):
    return c.post("/upload", files={"file": (name, data, XLSX)})


def test_upload_page_renders(env):
    r = client(env).get("/")
    assert r.status_code == 200 and "<form" in r.text and 'type="file"' in r.text


def test_valid_upload_starts_event_and_sends_emails(env):
    c = client(env)
    r = upload(c, make_workbook())
    assert r.status_code == 200 and "EV-01" in r.text and "started" in r.text.lower()
    assert len(env.adapter.sent) == 3


def test_invalid_upload_shows_errors_and_emails_host_only(env):
    c = client(env)
    r = upload(c, make_workbook(guests=[]))
    assert r.status_code == 200 and "no guests" in r.text.lower()
    assert [m.to for m in env.adapter.sent] == ["host@example.com"]


def test_non_excel_upload(env):
    r = upload(client(env), b"garbage", name="x.txt")
    assert r.status_code == 200 and "Excel" in r.text and env.adapter.sent == []


def test_oversized_upload_rejected(env):
    r = upload(client(env), b"x" * (3 * 1024 * 1024))
    assert r.status_code == 413 and env.adapter.sent == []


def test_status_page_and_api(env):
    c = client(env)
    upload(c, make_workbook())
    page = c.get("/status")
    assert page.status_code == 200 and "EV-01" in page.text and "G001" in page.text
    api = c.get("/api/events").json()
    assert api[0]["event_id"] == "EV-01" and api[0]["status"] == "RUNNING"
    one = c.get(f"/api/events/{api[0]['id']}").json()
    assert {g["guest_id"] for g in one["guests"]} == {"G001", "G002", "G003"}
    assert one["total_headcount"] == 0 and one["seconds_to_deadline"] > 0
    assert c.get("/api/events/9999").status_code == 404


def test_status_page_escapes_guest_names(env):
    guests = [["G001", "<script>alert(1)</script>", "a@example.com", "No"]]
    c = client(env)
    upload(c, make_workbook(guests=guests))
    assert "<script>alert(1)" not in c.get("/status").text
