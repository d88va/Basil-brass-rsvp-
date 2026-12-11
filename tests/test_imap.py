from email.message import EmailMessage

from bb import transport as t


class FakeImap:
    def __init__(self, raw):
        self.raw, self.flags = raw, []

    def login(self, *a): pass
    def select(self, *a): return "OK", [b"1"]
    def logout(self): pass

    def uid(self, cmd, *args):
        if cmd == "SEARCH":
            return "OK", [b"7"]
        if cmd == "FETCH":
            assert "PEEK" in args[1]
            return "OK", [(b'7 (INTERNALDATE "01-Dec-2026 13:55:18 +0000" BODY[] {n}', self.raw), b")"]
        if cmd == "STORE":
            self.flags.append(args)
            return "OK", []


def test_poll_and_ack(monkeypatch):
    m = EmailMessage()
    m["From"], m["Subject"], m["Message-ID"] = "Asha <asha@x.com>", "Re: [EV-01]", "<abc@x>"
    m.set_content("yes, bringing my wife")
    fake = FakeImap(m.as_bytes())
    monkeypatch.setenv("GMAIL_ADDRESS", "bot@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "abcd efgh ijkl mnop")
    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda *a, **k: fake)
    tr = t.ImapSmtpTransport()
    msgs = tr.poll()
    assert msgs[0]["from_email"] == "asha@x.com" and "wife" in msgs[0]["body"] and fake.flags == []
    tr.ack(msgs[0]["message_id"])
    assert fake.flags  # marked read only after ack


def test_make_transport_prefers_app_password(monkeypatch):
    monkeypatch.setenv("ADAPTER", "gmail")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "x")
    assert isinstance(t.make_transport(), t.ImapSmtpTransport)
    monkeypatch.delenv("GMAIL_APP_PASSWORD")
    assert isinstance(t.make_transport(), t.GmailTransport)


def test_own_address_mail_is_ignored(monkeypatch):
    from tests.helpers import make_xlsx, new_engine
    monkeypatch.setenv("GMAIL_ADDRESS", "bot@gmail.com")
    eng, tr, _ = new_engine()
    eng.upload(make_xlsx([("G001", "A", "bot@gmail.com", "No")]))
    eng.tick()
    tr.deliver("bot@gmail.com", "[EV-01] You're invited", "Are you coming?")
    eng.tick()
    assert eng.db.one("SELECT status FROM guests")["status"] == "PENDING"


def test_internaldate_is_used_as_arrival_time(monkeypatch):
    m = EmailMessage()
    m["From"], m["Subject"], m["Message-ID"] = "Asha <asha@x.com>", "Re: [EV-01]", "<abc@x>"
    m.set_content("yes")
    monkeypatch.setenv("GMAIL_ADDRESS", "bot@gmail.com")
    monkeypatch.setenv("GMAIL_APP_PASSWORD", "x")
    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda *a, **k: FakeImap(m.as_bytes()))
    got = t.ImapSmtpTransport().poll()[0]
    assert got["received_ts"] == 1796133318.0           # 2026-12-01 13:55:18 UTC
    assert t._internaldate(b'x INTERNALDATE "bad"') is None
