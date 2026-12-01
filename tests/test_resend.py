import pytest

from basil_brass.adapters.resend import ResendAdapter, ResendError
from basil_brass.config import Config, build_adapter
from basil_brass.engine import Engine


class FakeAPI:
    """Stands in for ResendAdapter._request."""

    def __init__(self):
        self.calls = []
        self.inbox = []      # list of dicts like Resend's list items (newest first)
        self.bodies = {}     # id -> retrieve payload
        self.fail_detail = {}  # id -> status code

    def __call__(self, method, path, payload=None, params=None):
        self.calls.append((method, path, payload, params))
        if method == "POST" and path == "/emails":
            return {"id": "sent-1"}
        if path == "/emails/receiving":
            return {"object": "list", "has_more": False, "data": list(self.inbox)}
        eid = path.rsplit("/", 1)[1]
        if eid in self.fail_detail:
            raise ResendError(self.fail_detail[eid], "boom")
        return self.bodies[eid]


def adapter(api):
    a = ResendAdapter("re_key", "RSVP <rsvp@example.com>")
    a._request = api
    a._sleep = lambda s: None
    return a


def item(i, frm="Neha <Neha.Joshi@Example.com>", subj="Re: [EV-01] RSVP"):
    return {"id": f"id{i}", "from": frm, "subject": subj, "message_id": f"<m{i}@x>"}


def test_send_posts_plain_text_to_one_recipient():
    api = FakeAPI()
    adapter(api).send("guest@example.com", "[EV-01] Hello", "Body")
    method, path, payload, _ = api.calls[0]
    assert (method, path) == ("POST", "/emails")
    assert payload == {"from": "RSVP <rsvp@example.com>", "to": ["guest@example.com"],
                       "subject": "[EV-01] Hello", "text": "Body"}


def test_poll_fetches_bodies_and_normalises():
    api = FakeAPI()
    api.inbox = [item(1)]
    api.bodies["id1"] = {"text": "Yes, bringing my wife.", "html": None}
    msgs = adapter(api).poll()
    assert len(msgs) == 1
    assert msgs[0].from_addr == "neha.joshi@example.com"
    assert msgs[0].message_id == "<m1@x>"
    assert "bringing my wife" in msgs[0].body


def test_html_only_body_is_stripped_to_text():
    api = FakeAPI()
    api.inbox = [item(1)]
    api.bodies["id1"] = {"text": None, "html": "<p>Yes&nbsp;please</p><script>x()</script><br>Thanks"}
    body = adapter(api).poll()[0].body
    assert "<" not in body and "x()" not in body and "Yes" in body and "Thanks" in body


def test_seen_messages_are_not_refetched_after_mark_processed():
    api = FakeAPI()
    api.inbox = [item(1)]
    api.bodies["id1"] = {"text": "yes"}
    a = adapter(api)
    msgs = a.poll()
    a.mark_processed([m.message_id for m in msgs])
    api.calls.clear()
    assert a.poll() == []
    assert all(c[1] == "/emails/receiving" for c in api.calls)  # list only, no detail fetch


def test_unacknowledged_messages_are_returned_again():
    api = FakeAPI()
    api.inbox = [item(1)]
    api.bodies["id1"] = {"text": "yes"}
    a = adapter(api)
    assert len(a.poll()) == 1
    assert len(a.poll()) == 1  # not consumed until mark_processed


def test_known_in_db_hook_skips_detail_fetch():
    api = FakeAPI()
    api.inbox = [item(1), item(2)]
    api.bodies["id2"] = {"text": "no"}
    a = adapter(api)
    a.set_known(lambda mid: mid == "<m1@x>")
    msgs = a.poll()
    assert [m.message_id for m in msgs] == ["<m2@x>"]
    assert not any(c[1].endswith("/id1") for c in api.calls)


def test_rate_limit_stops_batch_but_keeps_earlier_messages():
    api = FakeAPI()
    api.inbox = [item(1), item(2)]
    api.bodies["id1"] = {"text": "yes"}
    api.fail_detail["id2"] = 429
    msgs = adapter(api).poll()
    assert [m.message_id for m in msgs] == ["<m1@x>"]


def test_other_detail_error_skips_only_that_message():
    api = FakeAPI()
    api.inbox = [item(1), item(2)]
    api.fail_detail["id1"] = 500
    api.bodies["id2"] = {"text": "yes"}
    assert [m.message_id for m in adapter(api).poll()] == ["<m2@x>"]


def test_send_error_propagates_so_mailer_marks_failed():
    def boom(*a, **k):
        raise ResendError(422, "bad")
    a = ResendAdapter("k", "rsvp@example.com")
    a._request = boom
    with pytest.raises(ResendError):
        a.send("x@example.com", "[EV-01] s", "b")


def test_build_adapter_resend_requires_credentials():
    with pytest.raises(RuntimeError):
        build_adapter(Config(adapter="resend"))
    a = build_adapter(Config(adapter="resend", resend_api_key="k", resend_from="rsvp@example.com"))
    assert isinstance(a, ResendAdapter)


def test_engine_wires_known_hook(env):
    api = FakeAPI()
    a = adapter(api)
    Engine(env.db, a, env.mailer, env.clock, env.clf)
    env.db.execute("INSERT INTO messages(msg_key,eid,guest_id,received_at,body,status) VALUES(?,?,?,?,?,?)",
                   ("<m1@x>", None, None, 0.0, "", "ignored"))
    api.inbox = [item(1)]
    assert a.poll() == []  # already stored in the database: no detail fetch, nothing returned
