from basil_brass.clock import ManualClock, RealClock, load_clock
from basil_brass.db import Database
from basil_brass import store
from basil_brass.roster import EventInfo, GuestRow


def test_manual_clock():
    c = ManualClock(100.0)
    assert c.now() == 100.0
    c.advance(60)
    assert c.now() == 160.0


def test_real_clock_scale(monkeypatch):
    t = [1000.0]
    monkeypatch.setattr("basil_brass.clock.time.time", lambda: t[0])
    c = RealClock(scale=60.0, anchor_real=1000.0, anchor_virtual=5000.0)
    assert c.now() == 5000.0
    t[0] += 1.0  # one real second == one virtual minute
    assert c.now() == 5060.0
    assert c.scale == 60.0


def test_scale_one_is_wall_clock(monkeypatch):
    monkeypatch.setattr("basil_brass.clock.time.time", lambda: 42.0)
    assert RealClock(scale=1.0).now() == 42.0


def test_load_clock_persists_anchor_across_restart(tmp_path, monkeypatch):
    t = [1000.0]
    monkeypatch.setattr("basil_brass.clock.time.time", lambda: t[0])
    db = Database(str(tmp_path / "c.db"))
    c1 = load_clock(db, 60.0)
    v0 = c1.now()
    t[0] += 10
    db2 = Database(str(tmp_path / "c.db"))  # "restart"
    c2 = load_clock(db2, 60.0)
    assert c2.now() == v0 + 600  # virtual time kept running while the process was down


def test_load_clock_scale_change_resets(tmp_path, monkeypatch):
    monkeypatch.setattr("basil_brass.clock.time.time", lambda: 1000.0)
    db = Database(str(tmp_path / "c.db"))
    load_clock(db, 60.0)
    c = load_clock(db, 1.0)
    assert c.scale == 1.0 and c.now() == 1000.0


def test_state_survives_restart(tmp_path):
    p = str(tmp_path / "s.db")
    db = Database(p)
    info = EventInfo("EV-01", "N", 10, "h@example.com", 15, 45)
    eid = store.create_event(db, info, "RUNNING", 1.0)
    store.add_guests(db, eid, [GuestRow("G001", "A", "a@example.com", True)])
    db2 = Database(p)
    assert store.get_event(db2, eid)["event_id"] == "EV-01"
    assert store.guests_of(db2, eid)[0]["vip"] == 1


def test_active_event_id_unique_but_failed_uploads_repeat(tmp_path):
    db = Database(str(tmp_path / "u.db"))
    info = EventInfo("EV-01", "N", 10, "h@example.com", 15, 45)
    store.create_event(db, info, "VALIDATION_FAILED", 1.0)
    store.create_event(db, info, "VALIDATION_FAILED", 2.0)
    store.create_event(db, info, "RUNNING", 3.0)
    import pytest
    with pytest.raises(db.IntegrityError):
        store.create_event(db, info, "RUNNING", 4.0)
    assert store.find_active_event(db, "EV-01") is not None
