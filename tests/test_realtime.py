"""End-to-end with real threads and a scaled real clock: a 45-minute window in ~4.5 seconds."""
import time

from basil_brass import store
from basil_brass.adapters.mock import MockAdapter
from basil_brass.clock import RealClock
from basil_brass.db import Database
from basil_brass.engine import Engine
from basil_brass.fake_classifier import KeywordClassifier
from basil_brass.mailer import Mailer
from basil_brass.runner import Runner
from tests.helpers import DEFAULT_EVENT, make_workbook

SCALE = 600.0  # 1 real second == 10 virtual minutes


def test_scaled_real_time_window_close_and_reminders(tmp_path):
    db = Database(str(tmp_path / "rt.db"))
    clock = RealClock(SCALE, anchor_real=time.time(), anchor_virtual=1_700_000_000.0)
    adapter = MockAdapter()
    mailer = Mailer(db, adapter, clock)
    engine = Engine(db, adapter, mailer, clock, KeywordClassifier())
    guests = [["G001", "Neha", "neha.joshi@example.com", "Yes"],
              ["G002", "Raj", "raj.mehta@example.com", "No"],
              ["G003", "Asha", "asha.rao@example.com", "No"]]
    runner = Runner(engine, scale=SCALE, poll_seconds=10, tick_seconds=10)
    runner.start()
    try:
        res = engine.submit_roster(make_workbook(guests, DEFAULT_EVENT))
        assert res.ok
        time.sleep(0.2)
        adapter.push_reply("raj.mehta@example.com", "Yes, count me in, will bring my wife. She is vegan.")
        deadline = time.time() + 20
        ev = store.all_events(db)[0]
        while time.time() < deadline and store.get_event(db, ev["id"])["status"] != "CLOSED":
            time.sleep(0.05)
    finally:
        runner.stop()

    ev = store.get_event(db, ev["id"])
    assert ev["status"] == "CLOSED"
    assert 0 <= ev["closed_at"] - ev["deadline_at"] < 60  # fired within one virtual minute of the deadline
    rem = lambda a: sum("Reminder" in m.subject for m in adapter.to(a))
    assert rem("neha.joshi@example.com") == 2 and rem("asha.rao@example.com") == 2
    assert rem("raj.mehta@example.com") == 0
    finals = [m for m in adapter.to("host@example.com") if "Final headcount" in m.subject]
    assert len(finals) == 1 and "G002 | ATTENDING | 2" in finals[0].body
    assert "vegan: 1" in finals[0].body
