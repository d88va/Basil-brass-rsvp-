"""One-time Gmail OAuth connect flow (admin-only, off unless ENABLE_GMAIL_SETUP=1).

Replaces running scripts/get_gmail_token.py by hand: the page sends you to Google, Google redirects back here,
and the refresh token is shown once. Nothing is stored or logged; the token only appears in that one response.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

SCOPE = "https://www.googleapis.com/auth/gmail.modify"
AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
PROFILE_URL = "https://gmail.googleapis.com/gmail/v1/users/me/profile"


class SetupError(Exception):
    """A message that is safe to show on the page (never contains secrets)."""


@dataclass
class GmailSetup:
    client_id: str
    client_secret: str
    address: str = ""

    @property
    def configured(self) -> bool:
        return bool(self.client_id and self.client_secret)

    def auth_url(self, redirect_uri: str, state: str) -> str:
        q = {"client_id": self.client_id, "redirect_uri": redirect_uri, "response_type": "code", "scope": SCOPE,
             "access_type": "offline", "prompt": "consent", "state": state}
        if self.address:
            q["login_hint"] = self.address
        return AUTH_URL + "?" + urllib.parse.urlencode(q)

    # -- network (overridable in tests) --------------------------------------------------------------
    def _post_form(self, url: str, data: dict) -> dict:
        req = urllib.request.Request(url, data=urllib.parse.urlencode(data).encode(), method="POST")
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as exc:
            try:
                reason = json.loads(exc.read()).get("error", "")
            except Exception:  # noqa: BLE001
                reason = ""
            raise SetupError(f"Google rejected the request (HTTP {exc.code}{': ' + reason if reason else ''}). "
                             "Check that the Client ID and secret belong to the same client and that the redirect "
                             "URI is registered on it.") from None
        except urllib.error.URLError as exc:
            raise SetupError(f"Could not reach Google: {exc.reason}") from None

    def _get_json(self, url: str, token: str) -> dict:
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {token}"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())

    # -- flow -----------------------------------------------------------------------------------------
    def exchange(self, code: str, redirect_uri: str) -> dict:
        d = self._post_form(TOKEN_URL, {"code": code, "client_id": self.client_id, "client_secret": self.client_secret,
                                        "redirect_uri": redirect_uri, "grant_type": "authorization_code"})
        if not d.get("refresh_token"):
            raise SetupError("Google returned no refresh token. Remove this app at "
                             "myaccount.google.com/permissions (Third-party access) and connect again.")
        return d

    def account_email(self, access_token: str) -> str:
        try:
            return str(self._get_json(PROFILE_URL, access_token).get("emailAddress", ""))
        except Exception:  # noqa: BLE001  (only used to double-check which account was connected)
            return ""
