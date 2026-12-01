"""Deterministic (ManualClock) tests of the whole timeline: initial send, reminders, close, restart."""
from basil_brass import store
from tests.fakes import NO, OPT_OUT, MAYBE, yes
from tests.helpers import DEFAULT_EVENT, DEFAULT_GUESTS, make_workbook

NEHA, RAJ, ASHA = "neha.joshi@example.com", "raj.mehta@example.com", "asha.rao@example.com"
HOST = "host@example.com"
ROSTER = {NEHA, RAJ, ASHA, HOST}


def submit(env, guests=DEFAULT_GUESTS, event=DEFAULT_EVENT):
    return env.engine.submit_roster(make_workbook(guests, event))


def run(env, minutes, step=10):
    for _ in range(int(minutes * 60 / step)):
        env.clock.advance(step)
        env.engine.ingest()
        env.engine.tick()


def subjects(env, addr):
    return [m.subject for m in env.adapter.to(addr)]


def count(env, addr, needle):
    return sum(needle in s for s in subjects(env, addr))


def event(env):
    return store.all_events(env.db)[0]


def test_valid_upload_sends_initial_email_to_every_guest_and_starts_timer(env):
    r = submit(env)
    assert r.ok and r.event_id == "EV-01"
    assert sorted(m.to for m in env.adapter.sent) == sorted([NEHA, RAJ, ASHA])
    assert all(m.subject.startswith("[EV-01] ") for m in env.adapter.sent)
    ev = event(env)
    assert ev["first_email_at"] == env.clock.now()
    assert ev["deadline_at"] == env.clock.now() + 45 * 60
    assert ev["status"] == "RUNNING"


def test_initial_email_asks_the_three_questions(env):
    submit(env)
    body = env.adapter.sent[0].body.lower()
    assert "coming" in body and "bringing" in body and "dietary" in body


def test_validation_failure_emails_host_only_and_starts_no_timers(env):
    r = submit(env, guests=[])
    assert not r.ok and r.host_notified
    assert [(m.to, m.subject) for m in env.adapter.sent] == [(HOST, "[EV-01] Guest list could not be processed")]
    assert "no guests" in env.adapter.sent[0].body.lower()
    ev = event(env)
    assert ev["status"] == "VALIDATION_FAILED" and ev["first_email_at"] is None and ev["deadline_at"] is None
    run(env, 120)
    assert len(env.adapter.sent) == 1  # nothing ever goes out later


def test_validation_failure_with_unusable_host_email_sends_nothing(env):
    ev = list(DEFAULT_EVENT)
    ev[3] = None
    r = submit(env, event=ev)
    assert not r.ok and not r.host_notified and r.errors
    assert env.adapter.sent == []
    assert store.all_events(env.db) == []


def test_validation_failure_unknown_event_id_still_prefixed(env):
    ev = list(DEFAULT_EVENT)
    ev[0] = None
    r = submit(env, event=ev)
    assert r.host_notified and env.adapter.sent[0].subject.startswith("[UNKNOWN] ")


def test_duplicate_active_event_id_is_rejected_without_sending(env):
    submit(env)
    n = len(env.adapter.sent)
    r = submit(env)
    assert not r.ok and "already" in r.errors[0].lower()
    assert len(env.adapter.sent) == n


def test_failed_upload_can_be_corrected_and_resubmitted(env):
    assert not submit(env, guests=[]).ok
    assert submit(env).ok


def test_reminders_every_gap_max_two_then_close(env):
    submit(env)
    run(env, 14)
    assert len(env.adapter.sent) == 3                       # initial only
    run(env, 1)                                             # t = 15:00
    assert [count(env, a, "Reminder") for a in (NEHA, RAJ, ASHA)] == [1, 1, 1]
    run(env, 14)
    assert count(env, RAJ, "Reminder") == 1
    run(env, 1)                                             # t = 30:00
    assert [count(env, a, "Reminder") for a in (NEHA, RAJ, ASHA)] == [2, 2, 2]
    run(env, 30)
    for a in (NEHA, RAJ, ASHA):
        assert count(env, a, "Reminder") == 2               # never a third
    assert count(env, HOST, "Final headcount") == 1
    assert set(m.to for m in env.adapter.sent) <= ROSTER


def test_reminder_timing_is_measured_from_each_guests_last_email(env):
    env.adapter.fail_next = 1                               # Neha's initial email fails
    submit(env)
    assert count(env, NEHA, "invited") == 0
    run(env, 1)                                             # retried on the next ticks
    assert count(env, NEHA, "invited") == 1
    retried_at = store.get_guest(env.db, 1, "G001")["last_email_at"]
    assert retried_at > event(env)["first_email_at"]
    run(env, 14)                                            # t ~ 15:00 after upload
    assert count(env, RAJ, "Reminder") == 1 and count(env, NEHA, "Reminder") == 0
    env.clock.set(retried_at + 15 * 60 - 10)
    env.engine.tick()
    assert count(env, NEHA, "Reminder") == 0
    env.clock.set(retried_at + 15 * 60)
    env.engine.tick()
    assert count(env, NEHA, "Reminder") == 1


def test_replied_guests_get_no_reminders(env):
    env.clf.script = {"A": yes(), "B": NO}
    submit(env)
    env.adapter.push_reply(RAJ, "A")
    env.adapter.push_reply(ASHA, "B")
    run(env, 45)
    assert count(env, RAJ, "Reminder") == 0 and count(env, ASHA, "Reminder") == 0
    assert count(env, NEHA, "Reminder") == 2


def test_declined_guest_never_emailed_again(env):
    env.clf.script = {"sorry": NO}
    submit(env)
    env.adapter.push_reply(RAJ, "sorry")
    run(env, 60)
    assert len(env.adapter.to(RAJ)) == 1  # the initial email only


def test_opted_out_guest_never_emailed_again(env):
    env.clf.script = {"stop": OPT_OUT}
    submit(env)
    env.adapter.push_reply(ASHA, "stop")
    run(env, 60)
    assert len(env.adapter.to(ASHA)) == 1


def test_final_headcount_email_format(env):
    env.clf.script = {"wife": yes(1, [("vegetarian", 1)]), "sorry": NO}
    submit(env)
    env.adapter.push_reply(NEHA, "wife")
    env.adapter.push_reply(RAJ, "sorry")
    run(env, 46)
    finals = [m for m in env.adapter.to(HOST) if m.subject == "[EV-01] Final headcount"]
    assert len(finals) == 1
    lines = finals[0].body.splitlines()
    assert "G001 | ATTENDING | 2" in lines
    assert "G002 | DECLINED | 0" in lines
    assert "G003 | NO_REPLY | 0" in lines
    assert lines.index("G001 | ATTENDING | 2") < lines.index("G003 | NO_REPLY | 0")
    assert "Total headcount (including plus-ones): 2" in finals[0].body
    assert "vegetarian: 1" in finals[0].body
    assert event(env)["status"] == "CLOSED"


def test_window_closes_within_a_minute_of_deadline_and_nothing_after(env):
    submit(env)
    deadline = event(env)["deadline_at"]
    run(env, 46)
    ev = event(env)
    assert ev["status"] == "CLOSED" and 0 <= ev["closed_at"] - deadline < 60
    n = len(env.adapter.sent)
    env.adapter.push_reply(RAJ, "yes")
    run(env, 30)
    assert len(env.adapter.sent) == n


def test_vip_without_reply_is_escalated_once_non_vip_is_not(env):
    submit(env)
    run(env, 60)
    esc = [m for m in env.adapter.to(HOST) if "ESCALATION" in m.subject]
    assert [m.subject for m in esc] == ["[EV-01] ESCALATION [G001]"]
    final = [m for m in env.adapter.to(HOST) if "Final" in m.subject][0]
    assert "G001 | NO_REPLY | 0" in final.body


def test_unclear_vip_is_escalated(env):
    env.clf.script = {"maybe": MAYBE}
    submit(env)
    env.adapter.push_reply(NEHA, "maybe")
    run(env, 5)
    env.adapter.push_reply(NEHA, "maybe")
    run(env, 50)
    assert [m.subject for m in env.adapter.to(HOST) if "ESCALATION" in m.subject] == ["[EV-01] ESCALATION [G001]"]
    assert count(env, NEHA, "clarification") == 1 and count(env, NEHA, "Reminder") == 0


def test_clarifying_guest_gets_no_reminders_and_is_not_attending(env):
    env.clf.script = {"maybe": MAYBE}
    submit(env)
    env.adapter.push_reply(RAJ, "maybe")
    run(env, 60)
    assert [m.subject for m in env.adapter.to(RAJ)] == [
        "[EV-01] You're invited: Annual Client Dinner", "[EV-01] Quick clarification on your RSVP"]
    final = [m for m in env.adapter.to(HOST) if "Final" in m.subject][0]
    assert "G002 | NO_REPLY | 0" in final.body


def test_waitlist_notice_sent_once_to_waitlisted_only(env):
    event_row = list(DEFAULT_EVENT)
    event_row[2] = 3  # capacity
    env.clf.script = {"A": yes(1), "B": yes(1)}
    submit(env, event=event_row)
    env.adapter.push_reply(RAJ, "A")    # 2 seats
    env.adapter.push_reply(ASHA, "B")   # 2 more: does not fit
    run(env, 60)
    assert count(env, ASHA, "waitlist") == 1 and count(env, RAJ, "waitlist") == 0
    body = [m for m in env.adapter.to(ASHA) if "waitlist" in m.subject][0].body
    assert "WAITLIST" in body
    final = [m for m in env.adapter.to(HOST) if "Final" in m.subject][0]
    assert "G002 | ATTENDING | 2" in final.body and "G003 | WAITLISTED | 0" in final.body
    assert "Total headcount (including plus-ones): 2" in final.body


def test_restart_mid_window_never_double_sends(env):
    env.clf.script = {"A": yes()}
    submit(env)
    env.adapter.push_reply(RAJ, "A")
    run(env, 20)
    env.restart()
    run(env, 10)
    env.restart()
    run(env, 30)
    assert count(env, NEHA, "invited") == 1 and count(env, NEHA, "Reminder") == 2
    assert count(env, ASHA, "Reminder") == 2 and count(env, RAJ, "Reminder") == 0
    assert count(env, HOST, "Final headcount") == 1 and count(env, HOST, "ESCALATION") == 1
    assert event(env)["status"] == "CLOSED"


def test_restart_after_close_does_not_resend(env):
    submit(env)
    run(env, 50)
    n = len(env.adapter.sent)
    env.restart()
    run(env, 30)
    assert len(env.adapter.sent) == n


def test_restart_before_any_tick_still_closes_on_time(env):
    submit(env)
    env.restart()
    run(env, 46)
    assert event(env)["status"] == "CLOSED"


def test_final_send_failure_is_retried_exactly_once_more(env):
    env.clf.script = {"A": yes()}
    submit(env)
    env.adapter.push_reply(NEHA, "A")   # VIP replied, so no escalation email precedes the final
    run(env, 44.5)
    env.adapter.fail_next = 1           # the final headcount send fails once
    run(env, 1.5)
    assert count(env, HOST, "Final headcount") == 1
    assert event(env)["status"] == "CLOSED"


def test_every_email_in_a_full_run_is_allowlisted_and_prefixed(env):
    env.clf.script = {"A": yes(2), "sorry": NO, "stop": OPT_OUT, "maybe": MAYBE}
    submit(env)
    env.adapter.push_reply(NEHA, "A")
    env.adapter.push_reply(RAJ, "maybe")
    run(env, 5)
    env.adapter.push_reply(RAJ, "stop")
    run(env, 60)
    assert {m.to for m in env.adapter.sent} <= ROSTER
    assert all(m.subject.startswith("[EV-01] ") for m in env.adapter.sent)
    assert "caterer" not in " ".join(m.to for m in env.adapter.sent)
