import base64
from email.message import EmailMessage

import pytest

from basil_brass.adapters.gmail_oauth import GmailOAuthAdapter, OAuthError
from basil_brass.config import Config, build_adapter


def raw_mail(frm="Neha <Neha.Joshi@Example.com>", subj="Re: [EV-01] RSVP", body="Yes, bringing my wife.", mid="<a@x>"):
    m = EmailMessage()
    m["From"], m["Subject"], m["Message-ID"] = frm, subj, mid
    m.set_content(body)
    return base64.urlsafe_b64encode(m.as_bytes()).decode()


class FakeGoogle:
    def __init__(self):
        self.calls = []
        self.unread = []          # gmail ids
        self.raws = {}
        self.token_calls = 0

    def token(self, data):
        self.token_calls += 1
        assert data["grant_type"] == "refresh_token" and data["refresh_token"] == "rt"
        return {"access_token": f"at{self.token_calls}", "expires_in": 3600}

    def api(self, method, path, token, payload=None, params=None):
        self.calls.append((method, path, token, payload, params))
        if method == "POST" and path == "/messages/send":
            return {"id": "sent1"}
        if method == "GET" and path == "/messages":
            return {"messages": [{"id": i} for i in self.unread]} if self.unread else {}
        if method == "GET" and path.startswith("/messages/"):
            return {"id": path.rsplit("/", 1)[1], "raw": self.raws[path.rsplit("/", 1)[1]]}
        if method == "POST" and path.endswith("/modify"):
            return {}
        raise AssertionError(path)


def make(g, now=[1000.0]):
    a = GmailOAuthAdapter("me@gmail.com", "cid", "csecret", "rt")
    a._token_request, a._api_request = g.token, g.api
    a._now = lambda: now[0]
    return a, now


def test_send_builds_raw_message_with_bearer_token():
    g = FakeGoogle()
    a, _ = make(g)
    a.send("guest@example.com", "[EV-01] Hello", "Body")
    method, path, token, payload, _ = g.calls[0]
    assert (method, path, token) == ("POST", "/messages/send", "at1")
    import email
    msg = email.message_from_bytes(base64.urlsafe_b64decode(payload["raw"]))
    assert msg["To"] == "guest@example.com" and msg["From"] == "me@gmail.com"
    assert msg["Subject"] == "[EV-01] Hello" and "Bcc" not in msg and "Cc" not in msg


def test_access_token_is_cached_then_refreshed_when_expiring():
    g = FakeGoogle()
    a, now = make(g)
    a.send("a@example.com", "s", "b")
    a.send("b@example.com", "s", "b")
    assert g.token_calls == 1
    now[0] += 3600
    a.send("c@example.com", "s", "b")
    assert g.token_calls == 2


def test_poll_returns_parsed_unread_and_mark_processed_clears_unread_label():
    g = FakeGoogle()
    g.unread, g.raws = ["g1"], {"g1": raw_mail()}
    a, _ = make(g)
    msgs = a.poll()
    assert len(msgs) == 1 and msgs[0].from_addr == "neha.joshi@example.com"
    assert msgs[0].message_id == "<a@x>" and "bringing my wife" in msgs[0].body
    list_call = next(c for c in g.calls if c[1] == "/messages")
    assert "is:unread" in list_call[4]["q"]
    a.mark_processed(["<a@x>"])
    mod = g.calls[-1]
    assert mod[1] == "/messages/g1/modify" and mod[3] == {"removeLabelIds": ["UNREAD"]}


def test_unacknowledged_message_is_returned_again():
    g = FakeGoogle()
    g.unread, g.raws = ["g1"], {"g1": raw_mail()}
    a, _ = make(g)
    assert len(a.poll()) == 1 and len(a.poll()) == 1


def test_empty_inbox():
    a, _ = make(FakeGoogle())
    assert a.poll() == []


def test_token_failure_raises_so_mailer_marks_send_failed():
    g = FakeGoogle()
    a, _ = make(g)

    def bad(data):
        raise OAuthError("invalid_grant")
    a._token_request = bad
    with pytest.raises(OAuthError):
        a.send("a@example.com", "s", "b")


def test_build_adapter_gmail_oauth_requires_all_credentials():
    with pytest.raises(RuntimeError):
        build_adapter(Config(adapter="gmail_oauth", gmail_address="me@gmail.com"))
    a = build_adapter(Config(adapter="gmail_oauth", gmail_address="me@gmail.com", google_client_id="i",
                             google_client_secret="s", google_refresh_token="r"))
    assert isinstance(a, GmailOAuthAdapter)
