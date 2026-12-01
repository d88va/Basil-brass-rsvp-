"""One-time helper: sign in with the sending Gmail account and print a refresh token.

    GOOGLE_CLIENT_ID=... GOOGLE_CLIENT_SECRET=... .venv/bin/python scripts/get_gmail_token.py

The OAuth client must be type "Desktop app" (or have http://localhost:8765/ as an authorised redirect URI).
The token is printed once to your terminal: put it in Vercel as GOOGLE_REFRESH_TOKEN. Never commit it.
"""
import json
import os
import secrets
import sys
import threading
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, HTTPServer

SCOPE = "https://www.googleapis.com/auth/gmail.modify"
PORT = 8765
REDIRECT = f"http://localhost:{PORT}/"


def main() -> int:
    cid, secret = os.environ.get("GOOGLE_CLIENT_ID"), os.environ.get("GOOGLE_CLIENT_SECRET")
    if not cid or not secret:
        print("Set GOOGLE_CLIENT_ID and GOOGLE_CLIENT_SECRET first.")
        return 1
    state, result = secrets.token_urlsafe(16), {}

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [""])[0] == state and "code" in q:
                result["code"] = q["code"][0]
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            self.wfile.write(b"Done. You can close this tab and return to the terminal.")
            threading.Thread(target=self.server.shutdown, daemon=True).start()

        def log_message(self, *a):
            pass

    url = "https://accounts.google.com/o/oauth2/v2/auth?" + urllib.parse.urlencode({
        "client_id": cid, "redirect_uri": REDIRECT, "response_type": "code", "scope": SCOPE,
        "access_type": "offline", "prompt": "consent", "state": state})
    print("Opening the Google sign-in page. If it does not open, visit:\n" + url)
    webbrowser.open(url)
    HTTPServer(("localhost", PORT), H).serve_forever()
    if "code" not in result:
        print("No authorisation code received.")
        return 1
    data = urllib.parse.urlencode({"code": result["code"], "client_id": cid, "client_secret": secret,
                                   "redirect_uri": REDIRECT, "grant_type": "authorization_code"}).encode()
    with urllib.request.urlopen(urllib.request.Request("https://oauth2.googleapis.com/token", data=data)) as r:
        tok = json.loads(r.read())
    if "refresh_token" not in tok:
        print("Google returned no refresh token. Remove the app at myaccount.google.com/permissions and retry.")
        return 1
    print("\nGOOGLE_REFRESH_TOKEN=" + tok["refresh_token"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
