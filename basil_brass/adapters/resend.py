"""Resend transport: HTTPS API send + polling of Resend's received-email list (no SMTP/IMAP, no webhook).

Inbound mail needs Resend Receiving enabled on the sending domain (MX record). The reply address of every
outbound mail is the From address, so guests' replies land in Resend and are read by poll().
"""
from __future__ import annotations

import html as htmllib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from email.utils import parseaddr
from typing import Callable, Optional

from .base import EmailAdapter, InboundMessage

API = "https://api.resend.com"
MAX_PAGES = 5
DETAIL_PAUSE = 0.55  # Resend's default limit is 2 requests/second


class ResendError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(f"Resend HTTP {status}: {message}")
        self.status = status


def html_to_text(s: str) -> str:
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>", "\n", s)
    s = re.sub(r"<[^>]+>", " ", s)
    s = htmllib.unescape(s).replace("\xa0", " ")
    return re.sub(r"[ \t]+", " ", re.sub(r"\n\s*\n+", "\n\n", s)).strip()


class ResendAdapter(EmailAdapter):
    def __init__(self, api_key: str, from_addr: str):
        self.api_key, self.from_addr = api_key, from_addr
        self._seen: set[str] = set()       # message ids already handed to the engine and acknowledged
        self._known: Optional[Callable[[str], bool]] = None
        self._sleep = time.sleep

    def set_known(self, fn: Callable[[str], bool]) -> None:
        """Engine hook: lets poll() skip fetching bodies for mail already stored in the database."""
        self._known = fn

    # ------------------------------------------------------------------ http
    def _request(self, method: str, path: str, payload=None, params=None):
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {self.api_key}", "Content-Type": "application/json",
            "User-Agent": "basil-brass-rsvp/1.0"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as exc:
            raise ResendError(exc.code, exc.read().decode("utf-8", "replace")[:300]) from None
        except urllib.error.URLError as exc:
            raise ResendError(0, str(exc.reason)) from None

    # ------------------------------------------------------------------ outbound
    def send(self, to: str, subject: str, body: str) -> None:
        self._request("POST", "/emails", {"from": self.from_addr, "to": [to], "subject": subject, "text": body})

    # ------------------------------------------------------------------ inbound
    def _is_known(self, mid: str) -> bool:
        return mid in self._seen or bool(self._known and self._known(mid))

    def poll(self) -> list[InboundMessage]:
        items, after = [], None
        for _ in range(MAX_PAGES):
            params = {"limit": 100, **({"after": after} if after else {})}
            page = self._request("GET", "/emails/receiving", params=params)
            data = page.get("data") or []
            items.extend(data)
            reached_old = any(self._is_known(d.get("message_id") or d["id"]) for d in data)
            if not page.get("has_more") or not data or reached_old:
                break
            after = data[-1]["id"]

        out: list[InboundMessage] = []
        for d in items:
            mid = d.get("message_id") or d["id"]
            if self._is_known(mid):
                continue
            self._sleep(DETAIL_PAUSE)
            try:
                full = self._request("GET", f"/emails/receiving/{d['id']}")
            except ResendError as exc:
                if exc.status == 429:  # rate limited: deliver what we have, the rest is picked up next poll
                    break
                continue
            body = full.get("text") or html_to_text(full.get("html") or "")
            out.append(InboundMessage(mid, parseaddr(str(d.get("from", "")))[1].strip().lower(),
                                      str(d.get("subject") or ""), body))
        return out

    def mark_processed(self, message_ids: list[str]) -> None:
        self._seen.update(message_ids)
