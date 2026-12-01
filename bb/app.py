"""FastAPI app: upload page, live status page, cron endpoint, one-time Gmail connect page."""
from __future__ import annotations

import hmac
import io
import json
import secrets
from pathlib import Path
from typing import Optional
from urllib.parse import urlencode

import httpx
import openpyxl
from fastapi import Depends, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.templating import Jinja2Templates

from . import config
from .clock import RealClock
from .db import DB
from .engine import Engine
from .transport import make_transport

templates = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
basic = HTTPBasic(auto_error=False)
SCOPE = "https://www.googleapis.com/auth/gmail.modify"


def create_app(engine: Optional[Engine] = None) -> FastAPI:
    app = FastAPI(title="Basil & Brass headcount")
    state = {"engine": engine}

    def eng() -> Engine:
        if state["engine"] is None:
            state["engine"] = Engine(DB(), make_transport(), RealClock(config.time_scale()))
        return state["engine"]

    def admin(creds: Optional[HTTPBasicCredentials] = Depends(basic)) -> None:
        if config.env("PUBLIC_ACCESS") == "1":
            return  # open demo mode: no login (uploads are capped, see upload())
        pw = config.env("ADMIN_PASSWORD")
        if not pw:
            if config.adapter() == "memory":
                return  # demo mode: nothing real can be emailed
            raise HTTPException(503, "Set ADMIN_PASSWORD before using a real mail adapter.")
        if not creds or not hmac.compare_digest(creds.password.encode(), pw.encode()):
            raise HTTPException(401, "Password required", headers={"WWW-Authenticate": 'Basic realm="Basil & Brass"'})

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request, _=Depends(admin)):
        e = eng()
        events = e.db.q("SELECT * FROM events ORDER BY uploaded_at DESC")
        return templates.TemplateResponse(request, "home.html", {"events": events, "adapter": config.adapter()})

    @app.post("/upload", response_class=HTMLResponse)
    async def upload(request: Request, file: UploadFile = File(...), _=Depends(admin)):
        e = eng()
        data = await file.read()
        if config.env("PUBLIC_ACCESS") == "1":  # open mode: cap abuse of the sender account
            from . import roster
            _, guests, _ = roster.parse(data)
            running = e.db.one("SELECT COUNT(*) AS n FROM events WHERE status IN ('RUNNING','CLOSING')")["n"]
            limit = int(config.env("MAX_GUESTS_PUBLIC", "30"))
            msg = None
            if len(guests) > limit:
                msg = f"Open demo mode accepts at most {limit} guests per event."
            elif running >= int(config.env("MAX_RUNNING_PUBLIC", "2")):
                msg = "Open demo mode allows only 2 running events at a time. Wait for one to close."
            if msg:
                return templates.TemplateResponse(request, "rejected.html",
                                                  {"r": {"errors": [msg], "host_notified": False}}, status_code=422)
        result = e.upload(data)
        if result["ok"]:
            e.tick()  # send the first emails straight away
            return RedirectResponse(f"/events/{result['event_id']}", status_code=303)
        return templates.TemplateResponse(request, "rejected.html", {"r": result}, status_code=422)

    @app.get("/events/{event_id}", response_class=HTMLResponse)
    def event_page(event_id: str, request: Request, _=Depends(admin)):
        e = eng()
        ev = e.db.one("SELECT * FROM events WHERE event_id=?", (event_id,))
        if not ev:
            raise HTTPException(404, "No such event")
        guests = e.db.q("SELECT * FROM guests WHERE event_id=? ORDER BY position", (event_id,))
        for g in guests:
            g["diet"] = json.loads(g["dietary"] or "{}")
        outbox = e.db.q("SELECT * FROM outbox WHERE event_id=? ORDER BY created_at DESC LIMIT 100", (event_id,))
        now = e.clock.now()
        seats_yes = sum(1 + g["plus_ones"] for g in guests if g["status"] == "YES")
        return templates.TemplateResponse(request, "event.html", {
            "ev": ev, "guests": guests, "outbox": outbox, "now": now,
            "errors": json.loads(ev["errors"]) if ev["errors"] else [], "seats_yes": seats_yes,
            "remaining": max(0, (ev["deadline_at"] or now) - now) if ev["status"] == "RUNNING" else 0})

    @app.get("/api/events/{event_id}")
    def event_json(event_id: str, _=Depends(admin)):
        e = eng()
        ev = e.db.one("SELECT * FROM events WHERE event_id=?", (event_id,))
        if not ev:
            raise HTTPException(404, "No such event")
        return {"event": ev, "guests": e.db.q("SELECT * FROM guests WHERE event_id=? ORDER BY position", (event_id,))}

    @app.get("/about", response_class=HTMLResponse)
    def about(request: Request):
        return templates.TemplateResponse(request, "about.html")

    @app.get("/template.xlsx")
    def template():
        wb = openpyxl.Workbook()
        g = wb.active
        g.title = "Guests"
        g.append(["guest_id", "name", "email", "vip"])
        g.append(["G001", "Neha Joshi", "neha.joshi@example.com", "Yes"])
        ev = wb.create_sheet("Event")
        ev.append(["event_id", "event_name", "venue_capacity", "host_email", "reminder_gap_minutes", "rsvp_window_minutes"])
        ev.append(["EV-01", "Annual Client Dinner", 60, "host@example.com", 15, 45])
        buf = io.BytesIO()
        wb.save(buf)
        return Response(buf.getvalue(), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": "attachment; filename=BasilBrass_Input_Template.xlsx"})

    @app.api_route("/api/cron", methods=["GET", "POST"])
    def cron(request: Request):
        secret = config.env("CRON_SECRET")
        auth = request.headers.get("authorization", "")
        if not secret or not hmac.compare_digest(auth.encode(), f"Bearer {secret}".encode()):
            raise HTTPException(401, "Bad or missing CRON_SECRET")
        ticks = eng().cycle(seconds=float(config.env("CRON_SECONDS", "50")))
        return {"ok": True, "ticks": ticks}

    # ---- one-time "Connect Gmail": shows the refresh token once, stores nothing ----
    def redirect_uri(request: Request) -> str:
        proto = request.headers.get("x-forwarded-proto", request.url.scheme)
        host = request.headers.get("x-forwarded-host", request.headers.get("host", ""))
        return f"{proto}://{host}/setup/gmail/callback"

    @app.get("/setup/gmail", response_class=HTMLResponse)
    def gmail_start(request: Request, go: int = 0, _=Depends(admin)):
        if config.env("ENABLE_GMAIL_SETUP") != "1":
            raise HTTPException(404, "Set ENABLE_GMAIL_SETUP=1 to use this page.")
        if not go:
            return templates.TemplateResponse(request, "setup.html", {"uri": redirect_uri(request)})
        state_tok = secrets.token_urlsafe(24)
        url = "https://accounts.google.com/o/oauth2/v2/auth?" + urlencode({
            "client_id": config.env("GOOGLE_CLIENT_ID"), "redirect_uri": redirect_uri(request), "response_type": "code",
            "scope": SCOPE, "access_type": "offline", "prompt": "consent", "state": state_tok,
            "login_hint": config.env("GMAIL_ADDRESS")})
        r = RedirectResponse(url)
        r.set_cookie("bb_state", state_tok, httponly=True, secure=request.url.scheme == "https", max_age=600)
        return r

    @app.get("/setup/gmail/callback", response_class=HTMLResponse)
    def gmail_callback(request: Request, code: str = "", state: str = "", _=Depends(admin)):
        if config.env("ENABLE_GMAIL_SETUP") != "1":
            raise HTTPException(404)
        if not code or not state or not hmac.compare_digest(state, request.cookies.get("bb_state", "")):
            raise HTTPException(400, "Bad state; start again from /setup/gmail")
        r = httpx.post("https://oauth2.googleapis.com/token", data={
            "code": code, "client_id": config.env("GOOGLE_CLIENT_ID"), "client_secret": config.env("GOOGLE_CLIENT_SECRET"),
            "redirect_uri": redirect_uri(request), "grant_type": "authorization_code"}, timeout=20)
        tok = r.json().get("refresh_token") if r.status_code == 200 else None
        resp = templates.TemplateResponse(request, "token.html", {"token": tok, "error": None if tok else r.text[:300]})
        resp.headers["Cache-Control"] = "no-store"
        return resp

    return app
