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
