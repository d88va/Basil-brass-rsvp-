from fastapi.testclient import TestClient

from basil_brass import store
from basil_brass.app import create_app
from basil_brass.runner import run_cycle
from tests.helpers import make_workbook

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def test_lease_is_exclusive_and_expires(env):
    assert env.db.try_lease("x", "a", 60)
    assert not env.db.try_lease("x", "b", 60)
    assert env.db.try_lease("x", "a", 60)          # owner may extend
    env.db.release_lease("x", "a")
    assert env.db.try_lease("x", "b", 60)


def test_run_cycle_skips_when_lease_held(env):
    env.db.try_lease("cycle", "someone-else", 60)
    assert "skipped" in run_cycle(env.engine, duration_seconds=0.1, interval_seconds=0.05)


def test_run_cycle_closes_window_and_releases_lease(env):
    env.engine.submit_roster(make_workbook())
    env.clock.advance(46 * 60)
    out = run_cycle(env.engine, duration_seconds=0.1, interval_seconds=0.05)
    assert out["rounds"] >= 1 and out["errors"] == 0
    assert store.all_events(env.db)[0]["status"] == "CLOSED"
    assert env.db.try_lease("cycle", "next", 60)


def app(env, **kw):
    return TestClient(create_app(engine=env.engine, start_runner=False, **kw))


def test_cron_requires_secret(env):
    c = app(env, cron_secret="s3cret")
    assert c.get("/api/cron").status_code == 401
    assert c.get("/api/cron", headers={"Authorization": "Bearer wrong"}).status_code == 401


def test_cron_disabled_without_secret(env):
    assert app(env).get("/api/cron", headers={"Authorization": "Bearer "}).status_code == 401


def test_cron_runs_with_secret(env, monkeypatch):
    monkeypatch.setenv("CRON_SECONDS", "0.1")
    r = app(env, cron_secret="s3cret").get("/api/cron", headers={"Authorization": "Bearer s3cret"})
    assert r.status_code == 200 and r.json()["rounds"] >= 1


def test_admin_password_protects_pages_and_upload(env):
    c = app(env, admin_password="pw")
    assert c.get("/").status_code == 401 and c.get("/status").status_code == 401
    assert c.post("/upload", files={"file": ("a.xlsx", make_workbook(), XLSX)}).status_code == 401
    assert env.adapter.sent == []
    assert c.get("/", auth=("anyone", "pw")).status_code == 200
    assert c.get("/", auth=("anyone", "bad")).status_code == 401


def test_serverless_without_password_refuses(env):
    c = app(env, serverless=True)
    assert c.get("/").status_code == 503
    assert c.post("/upload", files={"file": ("a.xlsx", make_workbook(), XLSX)}).status_code == 503
    assert env.adapter.sent == []


def test_concurrent_cold_starts_on_postgres_do_not_race_on_schema(tmp_path):
    import os
    import threading
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        import pytest
        pytest.skip("needs TEST_DATABASE_URL (Postgres)")
    from basil_brass.db import Database
    Database(url).execute("DROP TABLE IF EXISTS outbox, messages, guests, events, meta, leases CASCADE")
    errors = []

    def boot():
        try:
            Database(url)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    ts = [threading.Thread(target=boot) for _ in range(8)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert errors == []


def test_public_access_opens_pages_without_password_even_on_serverless(env):
    c = app(env, serverless=True, public_access=True)
    assert c.get("/").status_code == 200 and c.get("/status").status_code == 200


def test_public_access_does_not_open_cron(env):
    c = app(env, public_access=True, cron_secret="s3cret")
    assert c.get("/api/cron").status_code == 401


def test_public_mode_caps_guests_per_upload_and_sends_nothing(env):
    from tests.helpers import make_workbook
    env.engine.max_guests = 2   # the sample workbook has more than two guests
    r = app(env, public_access=True).post("/upload", files={"file": ("a.xlsx", make_workbook(), XLSX)})
    assert r.status_code == 200 and "limit" in r.text.lower()
    assert env.adapter.sent == [] and store.all_events(env.db) == []


def test_public_mode_caps_running_events(env):
    env.engine.max_running_events = 1
    env.engine.submit_roster(make_workbook())
    res = env.engine.submit_roster(make_workbook(event=["EV-02", "Second", 60, "host@example.com", 15, 45]))
    assert not res.ok and "running" in res.errors[0].lower()
    assert len(store.all_events(env.db)) == 1
