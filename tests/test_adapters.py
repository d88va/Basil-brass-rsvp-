from email.message import EmailMessage

from basil_brass.adapters.gmail import GmailAdapter, parse_rfc822
from basil_brass.adapters.mock import MockAdapter


def test_mock_roundtrip():
    a = MockAdapter()
    a.send("x@example.com", "[EV-01] hi", "body")
    assert a.sent[0].to == "x@example.com"
    a.push_reply("x@example.com", "yes", message_id="m1")
    msgs = a.poll()
    assert [m.message_id for m in msgs] == ["m1"]
    assert a.poll() == [m for m in msgs]  # not consumed until acknowledged
    a.mark_processed(["m1"])
    assert a.poll() == []


def test_parse_rfc822_plain_and_multipart():
    m = EmailMessage()
    m["From"] = "Neha <Neha.Joshi@Example.com>"
    m["Subject"] = "Re: [EV-01] RSVP"
    m["Message-ID"] = "<abc@x>"
    m.set_content("Yes, bringing my wife.")
    p = parse_rfc822(m.as_bytes())
    assert p.from_addr == "neha.joshi@example.com"
    assert p.message_id == "<abc@x>"
    assert "bringing my wife" in p.body

    m2 = EmailMessage()
    m2["From"] = "a@example.com"
    m2["Subject"] = "s"
    m2["Message-ID"] = "<2@x>"
    m2.set_content("plain part")
    m2.add_alternative("<p>html part</p>", subtype="html")
    assert parse_rfc822(m2.as_bytes()).body.strip() == "plain part"


def test_gmail_send_builds_message(monkeypatch):
    captured = {}

    class FakeSMTP:
        def __init__(self, host, port, timeout=None):
            captured["host"] = host

        def login(self, u, p):
            captured["login"] = (u, p)
            captured["logins"] = captured.get("logins", 0) + 1

        def send_message(self, msg):
            captured["msg"] = msg

        def quit(self):
            pass

    monkeypatch.setattr("basil_brass.adapters.gmail.smtplib.SMTP_SSL", FakeSMTP)
    g = GmailAdapter("me@gmail.com", "app-pass")
    g.send("guest@example.com", "[EV-01] Hello", "Body text")
    msg = captured["msg"]
    assert msg["To"] == "guest@example.com" and msg["From"] == "me@gmail.com"
    assert msg["Subject"] == "[EV-01] Hello"
    assert captured["login"] == ("me@gmail.com", "app-pass")
    assert "Bcc" not in msg and "Cc" not in msg
    g.send("guest2@example.com", "[EV-01] Hello", "Body text")
    assert captured["logins"] == 1  # connection is reused
