"""Gmail transport: SMTP send + IMAP poll using an app password."""
from __future__ import annotations

import email
import imaplib
import smtplib
import threading
from email import policy
from email.message import EmailMessage
from email.utils import parseaddr

from .base import EmailAdapter, InboundMessage


def parse_rfc822(raw: bytes) -> InboundMessage:
    msg = email.message_from_bytes(raw, policy=policy.default)
    _, addr = parseaddr(str(msg.get("From", "")))
    part = msg.get_body(preferencelist=("plain",))
    body = part.get_content() if part is not None else ""
    return InboundMessage(
        message_id=str(msg.get("Message-ID", "")).strip(),
        from_addr=addr.strip().lower(),
        subject=str(msg.get("Subject", "")),
        body=body,
    )


class GmailAdapter(EmailAdapter):
    def __init__(self, address: str, app_password: str,
                 smtp_host: str = "smtp.gmail.com", smtp_port: int = 465,
                 imap_host: str = "imap.gmail.com"):
        self.address = address
        self.app_password = app_password
        self.smtp_host, self.smtp_port, self.imap_host = smtp_host, smtp_port, imap_host
        self._uids: dict[str, bytes] = {}   # message_id -> IMAP uid, for mark_processed
        self._smtp = None                   # persistent connection: logging in per email is too slow for 120 guests
        self._smtp_lock = threading.Lock()

    def _close_smtp(self) -> None:
        if self._smtp is not None:
            try:
                self._smtp.quit()
            except Exception:
                pass
            self._smtp = None

    def send(self, to: str, subject: str, body: str) -> None:
        msg = EmailMessage()
        msg["From"] = self.address
        msg["To"] = to
        msg["Subject"] = subject
        msg.set_content(body)
        with self._smtp_lock:
            for attempt in (1, 2):
                if self._smtp is None:
                    s = smtplib.SMTP_SSL(self.smtp_host, self.smtp_port, timeout=30)
                    s.login(self.address, self.app_password)
                    self._smtp = s
                try:
                    self._smtp.send_message(msg)
                    return
                except smtplib.SMTPServerDisconnected:
                    self._close_smtp()      # stale connection: reconnect once
                    if attempt == 2:
                        raise
                except Exception:
                    self._close_smtp()
                    raise

    def _imap(self) -> imaplib.IMAP4_SSL:
        m = imaplib.IMAP4_SSL(self.imap_host, timeout=30)
        m.login(self.address, self.app_password)
        m.select("INBOX")
        return m

    def poll(self) -> list[InboundMessage]:
        out: list[InboundMessage] = []
        m = self._imap()
        try:
            typ, data = m.uid("SEARCH", None, "UNSEEN")
            for uid in (data[0].split() if typ == "OK" and data and data[0] else []):
                typ, parts = m.uid("FETCH", uid, "(BODY.PEEK[])")
                if typ != "OK" or not parts or not isinstance(parts[0], tuple):
                    continue
                im = parse_rfc822(parts[0][1])
                mid = im.message_id or f"<uid-{uid.decode()}@imap>"
                self._uids[mid] = uid
                out.append(InboundMessage(mid, im.from_addr, im.subject, im.body))
        finally:
            try:
                m.logout()
            except Exception:
                pass
        return out

    def mark_processed(self, message_ids: list[str]) -> None:
        uids = [self._uids.pop(i) for i in message_ids if i in self._uids]
        if not uids:
            return
        m = self._imap()
        try:
            for uid in uids:
                m.uid("STORE", uid, "+FLAGS", "\\Seen")
        finally:
            try:
                m.logout()
            except Exception:
                pass
