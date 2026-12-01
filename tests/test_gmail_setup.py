from urllib.parse import parse_qs, urlparse

from fastapi.testclient import TestClient

from basil_brass.app import create_app
from basil_brass.oauth_setup import GmailSetup, SetupError

HOST = "https://rsvp.example.vercel.app"
SECRET = "GOCSPX-very-secret"


def make_setup():
    s = GmailSetup("cid.apps.googleusercontent.com", SECRET, "me@gmail.com")
    s.calls = []

    def post(url, data):
        s.calls.append(("post", data))
        return {"access_token": "at", "refresh_token": "1//the-refresh-token"}

    s._post_form = post
    s._get_json = lambda url, token: {"emailAddress": "me@gmail.com"}
    return s


def client(env, setup="default", **kw):
    setup = make_setup() if setup == "default" else setup
    app = create_app(engine=env.engine, start_runner=False, gmail_setup=setup, **kw)
    return TestClient(app, base_url=HOST, follow_redirects=False)


def test_setup_routes_do_not_exist_unless_enabled(env):
    c = client(env, setup=None)
    for p in ("/setup/gmail", "/setup/gmail/start", "/setup/gmail/callback"):
        assert c.get(p).status_code == 404


def test_setup_needs_admin_password_and_public_mode_does_not_open_it(env):
    c = client(env, admin_password="pw", public_access=True)
    assert c.get("/setup/gmail").status_code == 401
    assert c.get("/setup/gmail", auth=("a", "pw")).status_code == 200
    assert client(env, serverless=True).get("/setup/gmail").status_code == 503   # no password on serverless
    assert client(env, serverless=True, public_access=True).get("/setup/gmail").status_code == 503
    assert client(env).get("/setup/gmail").status_code == 200                    # local dev, no password


def test_setup_page_shows_redirect_uri_but_never_the_client_secret(env):
    r = client(env).get("/setup/gmail")
    assert f"{HOST}/setup/gmail/callback" in r.text
    assert SECRET not in r.text


def test_start_redirects_to_google_with_offline_access_and_sets_state_cookie(env):
    r = client(env).get("/setup/gmail/start")
    assert r.status_code == 302
    u = urlparse(r.headers["location"])
    q = parse_qs(u.query)
    assert u.netloc == "accounts.google.com"
    assert q["client_id"] == ["cid.apps.googleusercontent.com"]
    assert q["redirect_uri"] == [f"{HOST}/setup/gmail/callback"]
    assert q["access_type"] == ["offline"] and q["prompt"] == ["consent"]
    assert q["scope"] == ["https://www.googleapis.com/auth/gmail.modify"]
    assert q["login_hint"] == ["me@gmail.com"]
    cookie = r.headers["set-cookie"].lower()
    assert q["state"][0] in r.headers["set-cookie"] and "httponly" in cookie


def test_callback_rejects_wrong_state_without_exchanging(env):
    setup = make_setup()
    c = client(env, setup=setup)
    c.get("/setup/gmail/start")
    r = c.get("/setup/gmail/callback", params={"code": "abc", "state": "forged"})
    assert r.status_code == 400 and setup.calls == []
    assert client(env, setup=setup).get("/setup/gmail/callback", params={"code": "abc", "state": "x"}).status_code == 400


def test_callback_shows_refresh_token_once_and_never_caches_it(env):
    setup = make_setup()
    c = client(env, setup=setup)
    state = parse_qs(urlparse(c.get("/setup/gmail/start").headers["location"]).query)["state"][0]
    r = c.get("/setup/gmail/callback", params={"code": "abc", "state": state})
    assert r.status_code == 200
    assert "1//the-refresh-token" in r.text and "me@gmail.com" in r.text
    assert "no-store" in r.headers["cache-control"]
    kind, data = setup.calls[0]
    assert data["code"] == "abc" and data["redirect_uri"] == f"{HOST}/setup/gmail/callback"
    assert data["grant_type"] == "authorization_code" and data["client_secret"] == SECRET
    assert env.db.all("SELECT * FROM meta WHERE value LIKE ?", ("%the-refresh-token%",)) == []  # nothing persisted


def test_callback_warns_when_connected_account_differs(env):
    setup = make_setup()
    setup._get_json = lambda url, token: {"emailAddress": "someone.else@gmail.com"}
    c = client(env, setup=setup)
    state = parse_qs(urlparse(c.get("/setup/gmail/start").headers["location"]).query)["state"][0]
    r = c.get("/setup/gmail/callback", params={"code": "abc", "state": state})
    assert "someone.else@gmail.com" in r.text and "does not match" in r.text


def test_callback_reports_google_error_and_missing_refresh_token(env):
    setup = make_setup()
    c = client(env, setup=setup)
    state = parse_qs(urlparse(c.get("/setup/gmail/start").headers["location"]).query)["state"][0]
    r = c.get("/setup/gmail/callback", params={"error": "access_denied", "state": state})
    assert r.status_code == 400 and "access_denied" in r.text and setup.calls == []

    def no_refresh(url, data):
        return {"access_token": "at"}
    setup._post_form = no_refresh
    state = parse_qs(urlparse(c.get("/setup/gmail/start").headers["location"]).query)["state"][0]
    r = c.get("/setup/gmail/callback", params={"code": "abc", "state": state})
    assert r.status_code == 400 and "permissions" in r.text.lower()


def test_setup_unconfigured_client_is_explained(env):
    s = GmailSetup("", "", "")
    r = client(env, setup=s).get("/setup/gmail")
    assert r.status_code == 200 and "GOOGLE_CLIENT_ID" in r.text
    assert client(env, setup=s).get("/setup/gmail/start").status_code == 400


def test_exchange_error_message_does_not_leak_secret():
    s = GmailSetup("cid", SECRET, "")

    def boom(url, data):
        raise SetupError("Google rejected the code: invalid_grant")
    s._post_form = boom
    try:
        s.exchange("c", "http://x/cb")
    except SetupError as exc:
        assert SECRET not in str(exc)
