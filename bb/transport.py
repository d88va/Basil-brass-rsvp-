"""Email transports. Memory (demo/tests) and Gmail (OAuth refresh token, HTTPS API)."""
from __future__ import annotations

import base64
import re
from email import message_from_bytes
from email.message import EmailMessage
from email.utils import parseaddr
from typing import Any, Dict, List, Optional

from . import config


class Transport:
    def send(self, to: str, subject: str, body: str) -> None:
        raise NotImplementedError

    def poll(self) -> List[Dict[str, str]]:
        """Return new inbound mail, oldest first: dicts with message_id, from_email, subject, body and,
        when the mail server says so, received_ts (when the mail really arrived, epoch seconds)."""
        raise NotImplementedError

    def ack(self, message_id: str) -> None:
        """Called once a message is safely stored (Gmail marks it read)."""


class MemoryTransport(Transport):
    def __init__(self):
        self.sent: List[Dict[str, str]] = []
        self.inbox: List[Dict[str, str]] = []
        self.fail_next = 0
        self.clock = None  # optional: stamps each delivered reply with its true arrival time
        self._n = 0

    def send(self, to, subject, body):
        if self.fail_next:
            self.fail_next -= 1
            raise RuntimeError("simulated send failure")
        self.sent.append({"to": to, "subject": subject, "body": body})

    def deliver(self, from_email: str, subject: str, body: str) -> None:
        self._n += 1
        msg = {"message_id": f"mem-{self._n}", "from_email": from_email.lower(), "subject": subject, "body": body}
        if self.clock is not None:
            msg["received_ts"] = self.clock.now()
        self.inbox.append(msg)

    def poll(self):
        out, self.inbox = self.inbox, []
        return out


def _strip_html(h: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", h)).strip()


def extract_text(raw: bytes) -> Dict[str, str]:
    msg = message_from_bytes(raw)
    text, html = "", ""
    for part in msg.walk():
        if part.is_multipart():
            continue
        ctype = part.get_content_type()
        try:
            payload = part.get_payload(decode=True) or b""
            s = payload.decode(part.get_content_charset() or "utf-8", errors="replace")
        except Exception:
            continue
        if ctype == "text/plain" and not text:
            text = s
        elif ctype == "text/html" and not html:
            html = s
    return {"from_email": parseaddr(msg.get("From", ""))[1].lower(),
            "subject": str(msg.get("Subject", "")), "body": text or _strip_html(html)}


class GmailTransport(Transport):
    """Gmail HTTP API. Needs GMAIL_ADDRESS, GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, GOOGLE_REFRESH_TOKEN.
    Scope gmail.modify: it must read guest replies, so send-only is not enough for this app."""

    API = "https://gmail.googleapis.com/gmail/v1/users/me"

    def __init__(self, client=None):
        import httpx
        self.http = client or httpx.Client(timeout=20)
        self.address = config.env("GMAIL_ADDRESS")
        self._token = ""
        self._token_exp = 0.0

    def _access_token(self) -> str:
        import time
        if self._token and time.time() < self._token_exp - 60:
            return self._token
        r = self.http.post("https://oauth2.googleapis.com/token", data={
            "client_id": config.env("GOOGLE_CLIENT_ID"), "client_secret": config.env("GOOGLE_CLIENT_SECRET"),
            "refresh_token": config.env("GOOGLE_REFRESH_TOKEN"), "grant_type": "refresh_token"})
        r.raise_for_status()
        j = r.json()
        self._token = j["access_token"]
        self._token_exp = time.time() + int(j.get("expires_in", 3600))
        return self._token

    def _h(self) -> Dict[str, str]:
        return {"Authorization": f"Bearer {self._access_token()}"}

    def send(self, to, subject, body):
        m = EmailMessage()
        m["To"], m["From"], m["Subject"] = to, self.address, subject
        m.set_content(body)
        raw = base64.urlsafe_b64encode(m.as_bytes()).decode()
        r = self.http.post(f"{self.API}/messages/send", headers=self._h(), json={"raw": raw})
        r.raise_for_status()

    def poll(self):
        r = self.http.get(f"{self.API}/messages", headers=self._h(),
                          params={"q": "in:inbox is:unread", "maxResults": 50})
        r.raise_for_status()
        out = []
        for ref in r.json().get("messages", []):
            m = self.http.get(f"{self.API}/messages/{ref['id']}", headers=self._h(), params={"format": "raw"})
            m.raise_for_status()
            raw = base64.urlsafe_b64decode(m.json()["raw"] + "==")
            d = extract_text(raw)
            d["message_id"] = f"gmail-{ref['id']}"
            try:
                d["received_ts"] = int(m.json()["internalDate"]) / 1000.0
            except (KeyError, ValueError):
                pass
            out.append(d)
        out.sort(key=lambda x: x.get("received_ts", 0))  # the API lists newest first
        return out

    def ack(self, message_id: str) -> None:
        gid = message_id.replace("gmail-", "", 1)
        self.http.post(f"{self.API}/messages/{gid}/modify", headers=self._h(),
                       json={"removeLabelIds": ["UNREAD"]}).raise_for_status()


def _internaldate(header) -> Optional[float]:
    """Epoch seconds from an IMAP INTERNALDATE field, or None."""
    import re
    from datetime import datetime
    if isinstance(header, bytes):
        header = header.decode("ascii", "ignore")
    m = re.search(r'INTERNALDATE "([^"]+)"', header or "")
    if not m:
        return None
    try:
        return datetime.strptime(m.group(1).strip(), "%d-%b-%Y %H:%M:%S %z").timestamp()
    except ValueError:
        return None


class ImapSmtpTransport(Transport):
    """Gmail with an app password: send over SMTP (465), read replies over IMAP (993).
    Needs GMAIL_ADDRESS and GMAIL_APP_PASSWORD (Google account with 2-Step Verification)."""

    def __init__(self):
        self.address = config.env("GMAIL_ADDRESS")
        self.password = config.env("GMAIL_APP_PASSWORD").replace(" ", "")
        self._imap = None
        self._uids: Dict[str, bytes] = {}

    def send(self, to, subject, body):
        import smtplib
        m = EmailMessage()
        m["To"], m["From"], m["Subject"] = to, self.address, subject
        m.set_content(body)
        with smtplib.SMTP_SSL("smtp.gmail.com", 465, timeout=20) as s:
            s.login(self.address, self.password)
            s.send_message(m)

    def _close(self):
        try:
            if self._imap is not None:
                self._imap.logout()
        except Exception:  # noqa: BLE001
            pass
        self._imap = None

    def poll(self):
        import imaplib
        self._close()
        self._imap = imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=20)
        self._imap.login(self.address, self.password)
        self._imap.select("INBOX")
        typ, data = self._imap.uid("SEARCH", None, "UNSEEN")
        out = []
        for uid in (data[0].split() if typ == "OK" and data and data[0] else [])[:50]:
            typ, parts = self._imap.uid("FETCH", uid, "(INTERNALDATE BODY.PEEK[])")  # PEEK: do not mark read yet
            if typ != "OK" or not parts or not isinstance(parts[0], tuple):
                continue
            raw = parts[0][1]
            d = extract_text(raw)
            mid = (message_from_bytes(raw).get("Message-ID") or "").strip() or f"uid-{uid.decode()}"
            d["message_id"] = f"imap-{mid}"
            meta = b" ".join(x for x in ([parts[0][0]] + [y for y in parts[1:] if isinstance(y, bytes)]))
            ts = _internaldate(meta)
            if ts:
                d["received_ts"] = ts
            self._uids[d["message_id"]] = uid
            out.append(d)
        return out

    def ack(self, message_id: str) -> None:
        uid = self._uids.pop(message_id, None)
        if uid is not None and self._imap is not None:
            self._imap.uid("STORE", uid, "+FLAGS", "(\\Seen)")  # mark read only after it is stored


def make_transport() -> Transport:
    if config.adapter() != "gmail":
        return MemoryTransport()
    return ImapSmtpTransport() if config.env("GMAIL_APP_PASSWORD") else GmailTransport()
