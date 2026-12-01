from fastapi.testclient import TestClient

from bb.app import create_app
from tests.helpers import make_xlsx, new_engine

G = [("G001", "Asha", "asha@x.com", "Yes")]


def test_upload_page_flow():
    eng, tr, _ = new_engine()
    c = TestClient(create_app(eng))
    assert c.get("/").status_code == 200
    r = c.post("/upload", files={"file": ("r.xlsx", make_xlsx(G))}, follow_redirects=True)
    assert r.status_code == 200 and "Dinner" in r.text and len(tr.sent) == 1
    assert c.get("/template.xlsx").status_code == 200
    bad = c.post("/upload", files={"file": ("r.xlsx", make_xlsx([], event=["EV-02", "X", 5, "h@x.com", 15, 45]))})
    assert bad.status_code == 422 and "empty" in bad.text


def test_cron_needs_secret(monkeypatch):
    eng, _, _ = new_engine()
    c = TestClient(create_app(eng))
    assert c.get("/api/cron").status_code == 401
    monkeypatch.setenv("CRON_SECRET", "s3")
    monkeypatch.setenv("CRON_SECONDS", "0")
    assert c.get("/api/cron", headers={"Authorization": "Bearer s3"}).status_code == 200


def test_password_required_for_real_adapter(monkeypatch):
    eng, _, _ = new_engine()
    monkeypatch.setenv("ADAPTER", "gmail")
    c = TestClient(create_app(eng))
    assert c.get("/").status_code == 503
    monkeypatch.setenv("ADMIN_PASSWORD", "pw")
    assert c.get("/").status_code == 401
    assert c.get("/", auth=("u", "pw")).status_code == 200


def test_public_mode_no_password_and_caps(monkeypatch):
    eng, tr, _ = new_engine()
    monkeypatch.setenv("ADAPTER", "gmail")
    monkeypatch.setenv("ADMIN_PASSWORD", "pw")
    monkeypatch.setenv("PUBLIC_ACCESS", "1")
    monkeypatch.setenv("MAX_GUESTS_PUBLIC", "2")
    c = TestClient(create_app(eng))
    assert c.get("/").status_code == 200
    big = [("G1", "A", "a@x.com", "No"), ("G2", "B", "b@x.com", "No"), ("G3", "C", "c@x.com", "No")]
    r = c.post("/upload", files={"file": ("r.xlsx", make_xlsx(big))})
    assert r.status_code == 422 and "at most 2" in r.text and tr.sent == []
    monkeypatch.setenv("CRON_SECRET", "s")
    assert c.get("/api/cron").status_code == 401  # cron stays protected


def test_explanation_pages_and_masking():
    eng, tr, _ = new_engine()
    c = TestClient(create_app(eng))
    c.post("/upload", files={"file": ("r.xlsx", make_xlsx([("G001", "Asha", "asha@x.com", "No")]))})
    tr.deliver("asha@x.com", "Re: [EV-01]", "yes, bringing my wife")
    eng.tick()
    for path in ["/how-it-works", "/requirements", "/assessment", "/tests", "/assumptions", "/build-log", "/under-the-hood"]:
        r = c.get(path)
        assert r.status_code == 200, path
    hood = c.get("/under-the-hood").text
    assert "a•••@x.com" in hood and "asha@x.com" not in hood and "Reply reader" in hood
    assert "automated tests" in c.get("/tests").text
    assert c.get("/about", follow_redirects=False).status_code in (302, 307)


def test_event_page_running_and_closed():
    from tests.helpers import run
    eng, tr, clock = new_engine()
    c = TestClient(create_app(eng))
    guests = [("G001", "Asha", "asha@x.com", "Yes"), ("G002", "Bala", "bala@x.com", "No"), ("G003", "Chitra", "chitra@x.com", "No")]
    r = c.post("/upload", files={"file": ("r.xlsx", make_xlsx(guests, event=["EV-09", "Gala", 2, "host@example.com", 5, 20]))}, follow_redirects=True)
    assert "RUNNING" in r.text and "Window closes in" in r.text and "Your call: G001 Asha (VIP)" in r.text
    tr.deliver("bala@x.com", "Re: [EV-09]", "yes, bringing my wife. vegetarian")
    tr.deliver("chitra@x.com", "Re: [EV-09]", "yes")
    eng.tick()
    run(eng, clock, 30)
    page = c.get("/events/EV-09").text
    assert "CLOSED" in page and "Final headcount, including plus-ones" in page
    assert "G002 | ATTENDING | 2" in page and "G003 | WAITLISTED | 0" in page and "G001 | NO_REPLY | 0" in page
    assert "How the seats were decided" in page and "vegetarian: 1" in page


def test_requirements_filter_and_static():
    eng, _, _ = new_engine()
    c = TestClient(create_app(eng))
    assert "Partial" in c.get("/requirements?status=partial").text
    assert "Roster" not in c.get("/requirements?status=partial").text.split("Area")[1]
    assert c.get("/static/bb.css").status_code == 200
