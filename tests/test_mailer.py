import pytest

from basil_brass import store


def send(env, eid, to, subject="Hello", kind="initial", key=None, guest_id=None):
    return env.mailer.send(eid, to, subject, "body", kind=kind,
                           idem_key=key or f"{kind}:{to}", guest_id=guest_id)


def test_allowlist_allows_guest_and_host(env):
    eid = env.seed()
    assert send(env, eid, "neha.joshi@example.com", guest_id="G001") == "sent"
    assert send(env, eid, "host@example.com", kind="final", key="final") == "sent"
    assert [m.to for m in env.adapter.sent] == ["neha.joshi@example.com", "host@example.com"]


@pytest.mark.parametrize("addr", ["caterer@example.com", "someone@evil.com", "", "host@example.com.evil.com"])
def test_allowlist_blocks_everyone_else(env, addr):
    eid = env.seed()
    assert send(env, eid, addr, key="k") == "blocked"
    assert env.adapter.sent == []


def test_allowlist_is_case_insensitive(env):
    eid = env.seed()
    assert send(env, eid, "HOST@Example.com", kind="final", key="f") == "sent"


def test_subject_always_prefixed_with_event_id(env):
    eid = env.seed()
    send(env, eid, "host@example.com", subject="Final headcount", kind="final", key="f")
    send(env, eid, "neha.joshi@example.com", subject="Please RSVP", guest_id="G001")
    assert all(m.subject.startswith("[EV-01] ") for m in env.adapter.sent)
    assert env.adapter.sent[0].subject == "[EV-01] Final headcount"


def test_subject_not_double_prefixed_and_newlines_stripped(env):
    eid = env.seed()
    send(env, eid, "host@example.com", subject="[EV-01] Hi\nBcc: x@y.com", kind="final", key="f")
    assert env.adapter.sent[0].subject == "[EV-01] Hi Bcc: x@y.com"


@pytest.mark.parametrize("state", ["NO", "OPTED_OUT"])
def test_never_email_declined_or_opted_out(env, state):
    eid = env.seed()
    env.db.execute("UPDATE guests SET state=? WHERE eid=? AND guest_id='G002'", (state, eid))
    for kind in ("reminder", "waitlist", "clarification", "initial"):
        assert send(env, eid, "raj.mehta@example.com", kind=kind, key=f"{kind}:1", guest_id="G002") == "blocked"
    assert env.adapter.sent == []


def test_idempotent_same_key_sends_once(env):
    eid = env.seed()
    assert send(env, eid, "neha.joshi@example.com", key="initial:G001", guest_id="G001") == "sent"
    assert send(env, eid, "neha.joshi@example.com", key="initial:G001", guest_id="G001") == "skipped"
    assert len(env.adapter.sent) == 1


def test_idempotent_across_restart(env):
    eid = env.seed()
    send(env, eid, "neha.joshi@example.com", key="initial:G001", guest_id="G001")
    from basil_brass.db import Database
    from basil_brass.mailer import Mailer
    m2 = Mailer(Database(env.path), env.adapter, env.clock)
    assert m2.send(eid, "neha.joshi@example.com", "Hello", "b", kind="initial",
                   idem_key="initial:G001", guest_id="G001") == "skipped"
    assert len(env.adapter.sent) == 1


def test_failed_send_can_be_retried(env):
    eid = env.seed()
    env.adapter.fail_next = 1
    assert send(env, eid, "neha.joshi@example.com", key="initial:G001", guest_id="G001") == "failed"
    assert send(env, eid, "neha.joshi@example.com", key="initial:G001", guest_id="G001") == "sent"
    assert len(env.adapter.sent) == 1


def test_crash_between_intent_and_send_is_never_resent(env):
    eid = env.seed()
    env.db.execute(
        "INSERT INTO outbox(idem_key,eid,guest_id,kind,to_addr,subject,body,status,created_at)"
        " VALUES('initial:G001',?,'G001','initial','neha.joshi@example.com','s','b','pending',1)", (eid,))
    env.mailer.recover()  # what happens at process start
    assert send(env, eid, "neha.joshi@example.com", key="initial:G001", guest_id="G001") == "skipped"
    assert env.adapter.sent == []
    row = env.db.one("SELECT status FROM outbox WHERE idem_key='initial:G001'")
    assert row["status"] == "unknown"


def test_max_two_reminders_and_one_clarification(env):
    eid = env.seed()
    for i in (1, 2, 3, 4):
        r = send(env, eid, "neha.joshi@example.com", kind="reminder", key=f"reminder:G001:{i}", guest_id="G001")
        assert r == ("sent" if i <= 2 else "blocked")
    assert send(env, eid, "neha.joshi@example.com", kind="clarification", key="c1", guest_id="G001") == "sent"
    assert send(env, eid, "neha.joshi@example.com", kind="clarification", key="c2", guest_id="G001") == "blocked"


def test_send_updates_last_email_at(env):
    eid = env.seed()
    env.clock.advance(100)
    send(env, eid, "neha.joshi@example.com", guest_id="G001")
    g = store.get_guest(env.db, eid, "G001")
    assert g["last_email_at"] == env.clock.now()


def test_validation_failed_event_can_only_email_host(env):
    eid = env.seed(guests=[], status="VALIDATION_FAILED")
    assert send(env, eid, "neha.joshi@example.com", key="a") == "blocked"
    assert send(env, eid, "host@example.com", kind="validation", key="b") == "sent"


def test_guest_email_never_sent_for_validation_failed_even_if_guests_present(env):
    eid = env.seed(status="VALIDATION_FAILED")
    assert send(env, eid, "neha.joshi@example.com", key="a", guest_id="G001") == "blocked"
    assert send(env, eid, "host@example.com", kind="validation", key="b") == "sent"
