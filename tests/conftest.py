import os

import pytest

from basil_brass.clock import ManualClock
from basil_brass.db import Database
from basil_brass.adapters.mock import MockAdapter
from basil_brass.engine import Engine
from basil_brass.mailer import Mailer
from basil_brass import store
from tests.fakes import ScriptedClassifier
from basil_brass.roster import EventInfo, GuestRow

T0 = 1_700_000_000.0
PG_URL = os.environ.get("TEST_DATABASE_URL")  # set to run the Env-based tests on Postgres


class Env:
    def __init__(self, tmp_path):
        self.path = PG_URL or str(tmp_path / "t.db")
        self.clock = ManualClock(T0)
        self.adapter = MockAdapter()
        self.clf = ScriptedClassifier()
        self._wire(fresh=True)

    def _wire(self, fresh=False):
        self.db = Database(self.path)
        if fresh and PG_URL:  # Postgres run: start every test from empty tables
            self.db.execute("TRUNCATE events, guests, messages, outbox, meta, leases RESTART IDENTITY CASCADE")
        self.mailer = Mailer(self.db, self.adapter, self.clock)
        self.mailer.recover()
        self.engine = Engine(self.db, self.adapter, self.mailer, self.clock, self.clf)

    def restart(self):
        """Simulate a process restart: new connections/objects over the same SQLite file."""
        self._wire()

    def seed(self, guests=None, *, event_id="EV-01", capacity=60, host="host@example.com",
             gap=15, window=45, status="RUNNING"):
        guests = guests if guests is not None else [
            GuestRow("G001", "Neha Joshi", "neha.joshi@example.com", True),
            GuestRow("G002", "Raj Mehta", "raj.mehta@example.com", False),
            GuestRow("G003", "Asha Rao", "asha.rao@example.com", False),
        ]
        info = EventInfo(event_id, "Annual Client Dinner", capacity, host, gap, window)
        eid = store.create_event(self.db, info, status, self.clock.now())
        store.add_guests(self.db, eid, guests)
        return eid


@pytest.fixture
def env(tmp_path):
    return Env(tmp_path)
