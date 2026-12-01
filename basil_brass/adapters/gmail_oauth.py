"""Gmail over OAuth 2.0 (Gmail HTTP API): send + read unread mail with a refresh token. No app password, no SMTP/IMAP.

Scope needed: https://www.googleapis.com/auth/gmail.modify (send, read, clear the UNREAD label).
Get the refresh token once with scripts/get_gmail_token.py.
"""
from __future__ import annotations

import base64
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from email.message import EmailMessage

from .base import EmailAdapter, InboundMessage
from .gmail import parse_rfc822

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://gmail.googleapis.com/gmail/v1/users/me"
MAX_UNREAD = 50


class OAuthError(Exception):
    pass


class GmailOAuthAdapter(EmailAdapter):
    def __init__(self, address: str, client_id: str, client_secret: str, refresh_token: str):
        self.address = address
        self.client_id, self.client_secret, self.refresh_token = client_id, client_secret, refresh_token
        self._access: str | None = None
        self._expires = 0.0
        self._ids: dict[str, str] = {}     # RFC Message-ID -> Gmail message id, for mark_processed
        self._now = time.time

    # ------------------------------------------------------------------ http
    def _token_request(self, data: dict) -> dict:
        req = urllib.request.Request(TOKEN_URL, data=urllib.parse.urlencode(data).encode(), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as exc:
            raise OAuthError(f"token refresh failed: HTTP {exc.code} {exc.read().decode('utf-8', 'replace')[:200]}") from None
        except urllib.error.URLError as exc:
            raise OAuthError(f"token refresh failed: {exc.reason}") from None

    def _api_request(self, method: str, path: str, token: str, payload=None, params=None):
        url = API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(payload).encode() if payload is not None else None
        req = urllib.request.Request(url, data=data, method=method, headers={
            "Authorization": f"Bearer {token}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as exc:
            raise OAuthError(f"Gmail API HTTP {exc.code}: {exc.read().decode('utf-8', 'replace')[:200]}") from None
        except urllib.error.URLError as exc:
            raise OAuthError(f"Gmail API unreachable: {exc.reason}") from None

    def _token(self) -> str:
        if self._access is None or self._now() >= self._expires - 60:
            d = self._token_request({"grant_type": "refresh_token", "refresh_token": self.refresh_token,
                                     "client_id": self.client_id, "client_secret": self.client_secret})
            self._access = d["access_token"]
            self._expires = self._now() + float(d.get("expires_in", 3600))
        return self._access

    def _call(self, method, path, payload=None, params=None):
        return self._api_request(method, path, self._token(), payload, params)

    # ------------------------------------------------------------------ outbound
    def send(self, to: str, subject: str, body: str) -> None:
        msg = EmailMessage()
        msg["From"], msg["To"], msg["Subject"] = self.address, to, subject
        msg.set_content(body)
        raw = base64.urlsafe_b64encode(msg.as_bytes()).decode()
        self._call("POST", "/messages/send", {"raw": raw})

    # ------------------------------------------------------------------ inbound
    def poll(self) -> list[InboundMessage]:
        listing = self._call("GET", "/messages", params={"q": "is:unread in:inbox", "maxResults": MAX_UNREAD})
        out: list[InboundMessage] = []
        for ref in listing.get("messages") or []:
            full = self._call("GET", f"/messages/{ref['id']}", params={"format": "raw"})
            im = parse_rfc822(base64.urlsafe_b64decode(full["raw"] + "=" * (-len(full["raw"]) % 4)))
            mid = im.message_id or f"<gmail-{ref['id']}@api>"
            self._ids[mid] = ref["id"]
            out.append(InboundMessage(mid, im.from_addr, im.subject, im.body))
        return out

    def mark_processed(self, message_ids: list[str]) -> None:
        for mid in message_ids:
            gid = self._ids.pop(mid, None)
            if gid:
                self._call("POST", f"/messages/{gid}/modify", {"removeLabelIds": ["UNREAD"]})
