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
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from . import config, content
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
    app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")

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

    def page(request: Request, name: str, active: str, ctx: Optional[dict] = None, status_code: int = 200):
        latest = None
        try:
            row = eng().db.one("SELECT event_id FROM events ORDER BY uploaded_at DESC LIMIT 1")
            latest = row["event_id"] if row else None
        except Exception:  # noqa: BLE001
            pass
        data = {"active": active, "latest_event": latest}
        data.update(ctx or {})
        return templates.TemplateResponse(request, name, data, status_code=status_code)

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request, _=Depends(admin)):
        events = eng().db.q("SELECT * FROM events ORDER BY uploaded_at DESC")
        return page(request, "home.html", "upload", {"events": events, "adapter": config.adapter()})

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
                return page(request, "rejected.html", "upload",
                            {"r": {"errors": [msg], "host_notified": False, "event_id": ""}}, 422)
        result = e.upload(data)
        if result["ok"]:
            e.tick()  # send the first emails straight away
            return RedirectResponse(f"/events/{result['event_id']}", status_code=303)
        return page(request, "rejected.html", "upload", {"r": result}, 422)

    @app.get("/events/{event_id}", response_class=HTMLResponse)
    def event_page(event_id: str, request: Request, _=Depends(admin)):
        e = eng()
        ev = e.db.one("SELECT * FROM events WHERE event_id=?", (event_id,))
        if not ev:
            raise HTTPException(404, "No such event")
        if ev["status"] in ("RUNNING", "CLOSING") and config.adapter() != "memory":
            try:  # a late scheduler must not leave a live event stale while someone is watching it
                e.try_tick()
            except Exception:  # noqa: BLE001
                pass
            ev = e.db.one("SELECT * FROM events WHERE event_id=?", (event_id,))
        return page(request, "event.html", "event", event_context(e, ev))

    @app.get("/api/events/{event_id}")
    def event_json(event_id: str, _=Depends(admin)):
        e = eng()
        ev = e.db.one("SELECT * FROM events WHERE event_id=?", (event_id,))
        if not ev:
            raise HTTPException(404, "No such event")
        return {"event": ev, "guests": e.db.q("SELECT * FROM guests WHERE event_id=? ORDER BY position", (event_id,))}

    @app.get("/about", response_class=HTMLResponse)
    def about(request: Request):
        return RedirectResponse("/how-it-works")

    @app.get("/how-it-works", response_class=HTMLResponse)
    def how(request: Request):
        return page(request, "how.html", "build", {"page": "how-it-works", "pipeline": content.PIPELINE,
                                                   "spokes": content.SPOKES, "guards": content.GUARDS})

    @app.get("/requirements", response_class=HTMLResponse)
    def requirements(request: Request, status: str = "all"):
        counts = {k: sum(1 for r in content.REQUIREMENTS if r[2] == k) for k in content.STATUS}
        rows = content.REQUIREMENTS if status not in content.STATUS else [r for r in content.REQUIREMENTS if r[2] == status]
        return page(request, "requirements.html", "build", {
            "page": "requirements", "rows": rows, "status": content.STATUS, "counts": counts,
            "total": len(content.REQUIREMENTS), "cur": status if status in content.STATUS else "all"})

    @app.get("/assessment", response_class=HTMLResponse)
    def assessment(request: Request):
        return page(request, "assessment.html", "build", {"page": "assessment", "rubric": content.RUBRIC,
                                                          "open_items": content.OPEN_ITEMS})

    @app.get("/tests", response_class=HTMLResponse)
    def tests_page(request: Request):
        return page(request, "tests.html", "build", {"page": "tests", "groups": content.TEST_GROUPS,
                                                     "live": content.LIVE_TESTS, "count": content.TEST_COUNT})

    @app.get("/assumptions", response_class=HTMLResponse)
    def assumptions(request: Request):
        return page(request, "assumptions.html", "build", {"page": "assumptions", "groups": content.ASSUMPTION_GROUPS})

    @app.get("/build-log", response_class=HTMLResponse)
    def build_log(request: Request):
        return page(request, "buildlog.html", "build", {"page": "build-log", "items": content.BUILD_LOG_TAGGED,
                                                        "tag_cls": content.TAG_CLS, "tag_color": content.TAG_COLOR})

    @app.get("/under-the-hood", response_class=HTMLResponse)
    def under_the_hood(request: Request):
        return page(request, "hood.html", "build", dict(backend_snapshot(eng()), page="under-the-hood"))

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
            return templates.TemplateResponse(request, "setup.html", {"uri": redirect_uri(request), "active": "", "latest_event": None})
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
        resp = templates.TemplateResponse(request, "token.html", {"token": tok, "error": None if tok else r.text[:300], "active": "", "latest_event": None})
        resp.headers["Cache-Control"] = "no-store"
        return resp

    return app


def mask_email(e: Optional[str]) -> str:
    if not e or "@" not in e:
        return ""
    name, dom = e.split("@", 1)
    return f"{name[:1]}•••@{dom}"


def _t(ts) -> str:
    from datetime import datetime, timezone
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%d %b %H:%M:%S UTC") if ts else "-"


def backend_snapshot(e: Engine) -> dict:
    """Live numbers for the 'under the hood' page. Emails are masked and no message text is shown."""
    import time
    db = e.db
    count = lambda sql: {r["k"]: r["n"] for r in db.q(sql)}
    lease = db.one("SELECT expires_at FROM lease WHERE name='cycle'")
    last_sent = db.one("SELECT MAX(sent_at) AS t FROM outbox WHERE status='sent'")["t"]
    last_msg = db.one("SELECT MAX(received_at) AS t FROM messages")["t"]
    msgs = []
    for m in db.q("SELECT event_id, guest_id, from_email, received_at, processed, classification FROM messages ORDER BY received_at DESC LIMIT 10"):
        c = json.loads(m["classification"]) if m["classification"] else {}
        msgs.append({"event": m["event_id"] or "(not on a roster)", "guest": m["guest_id"] or "", "from": mask_email(m["from_email"]),
                     "at": _t(m["received_at"]), "attendance": c.get("attendance", "-"), "plus_ones": c.get("plus_ones", "-"),
                     "via": c.get("via", "-"), "processed": bool(m["processed"])})
    mails = [{"at": _t(o["created_at"]), "event": o["event_id"], "kind": o["kind"], "to": mask_email(o["to_email"]),
              "subject": o["subject"], "status": o["status"]}
             for o in db.q("SELECT created_at,event_id,kind,to_email,subject,status FROM outbox ORDER BY created_at DESC LIMIT 15")]
    classifier = "Anthropic" if config.env("ANTHROPIC_API_KEY") else ("Gemini" if config.env("GEMINI_API_KEY") else "offline keyword rules")
    return {
        "events": count("SELECT status AS k, COUNT(*) AS n FROM events GROUP BY status"),
        "guests": count("SELECT status AS k, COUNT(*) AS n FROM guests GROUP BY status"),
        "outbox": count("SELECT kind||' / '||status AS k, COUNT(*) AS n FROM outbox GROUP BY kind, status"),
        "messages_total": db.one("SELECT COUNT(*) AS n FROM messages")["n"],
        "messages_pending": db.one("SELECT COUNT(*) AS n FROM messages WHERE processed=0")["n"],
        "last_sent": _t(last_sent), "last_msg": _t(last_msg),
        "scheduler_running": bool(lease and lease["expires_at"] > time.time()),
        "mails": mails, "msgs": msgs,
        "cfg": {"Database": "Neon Postgres" if db.pg else "SQLite (local file)", "Mail transport": config.adapter() + (" (app password, SMTP+IMAP)" if config.adapter() == "gmail" and config.env("GMAIL_APP_PASSWORD") else ""),
                "Reply reader": classifier, "Open demo mode": "on" if config.env("PUBLIC_ACCESS") == "1" else "off",
                "Time scale": f"{config.time_scale():g}x", "Reminders / clarifications cap": f"{config.MAX_REMINDERS} / {config.MAX_CLARIFICATIONS}"},
    }


def event_context(e: Engine, ev: dict) -> dict:
    """Everything the event page shows, computed from the database (never by the model)."""
    from .report import final_body
    db = e.db
    guests = db.q("SELECT * FROM guests WHERE event_id=? ORDER BY position", (ev["event_id"],))
    for g in guests:
        g["diet"] = json.loads(g["dietary"] or "{}")
    outbox = [{"at": _t(o["created_at"]), "kind": o["kind"], "to": mask_email(o["to_email"]), "subject": o["subject"],
               "status": o["status"]} for o in db.q("SELECT * FROM outbox WHERE event_id=? ORDER BY created_at DESC LIMIT 100", (ev["event_id"],))]
    now = e.clock.now()
    running = ev["status"] == "RUNNING"
    seats_yes = sum(1 + g["plus_ones"] for g in guests if g["status"] == "YES")
    replied = sum(1 for g in guests if g["status"] != "PENDING")
    closed = ev["status"] in ("CLOSING", "CLOSED")
    st = ev["status"]
    stages = [
        {"title": "Invited", "state": "done" if ev["started_at"] else "now", "when": f"{len(guests)} guests emailed" + (f" at {_t(ev['started_at'])}" if ev["started_at"] else "")},
        {"title": "Replies coming in", "state": "done" if closed else ("now" if ev["started_at"] else "todo"), "when": f"{replied} of {len(guests)} have replied"},
        {"title": "Window closes", "state": "done" if st == "CLOSED" else ("now" if st == "CLOSING" else "todo"), "when": (_t(ev["deadline_at"]) + " · seats decided here") if ev["deadline_at"] else "Starts with the first email"},
        {"title": "Final headcount sent", "state": "done" if st == "CLOSED" else "todo", "when": "One email to the host"},
    ]
    if st == "RUNNING" and stages[1]["state"] == "now":
        pass
    vips = []
    for g in guests:
        if g["vip"] and ((running and g["status"] in ("PENDING", "UNCLEAR")) or (closed and g["final_status"] == "NO_REPLY")):
            vips.append({"guest_id": g["guest_id"], "name": g["name"], "status": g["status"]})
    ctx = {"ev": ev, "guests": guests, "outbox": outbox, "seats_yes": seats_yes, "stages": stages, "vips": vips,
           "errors": json.loads(ev["errors"]) if ev["errors"] else [],
           "remaining": max(0, (ev["deadline_at"] or now) - now) if running else 0,
           "deadline_txt": _t(ev["deadline_at"]) if ev["deadline_at"] else "-",
           "seat_blocks": [], "tally": [], "decide": [], "final_email": ""}
    if closed:
        seated = [g for g in guests if g["final_status"] == "ATTENDING"]
        ctx["seat_blocks"] = [g["guest_id"] for g in seated for _ in range(g["final_seats"] or 0)]
        count = lambda k: sum(1 for g in guests if g["final_status"] == k)
        ctx["tally"] = [(len(seated), "attending parties"), (count("WAITLISTED"), "waitlisted"), (count("DECLINED"), "declined"), (count("NO_REPLY"), "no reply")]
        ctx["final_email"] = final_body(guests, ev["total_headcount"] or 0)
        left = ev["capacity"]
        order = sorted([g for g in guests if g["status"] == "YES"], key=lambda g: (0 if g["vip"] else 1, g["reply_seq"], g["guest_id"]))
        for g in order:
            need = 1 + g["plus_ones"]
            tag = " (VIP)" if g["vip"] else ""
            if need <= left:
                left -= need
                ctx["decide"].append(f"{g['guest_id']}{tag} asked for {need} seat{'s' if need != 1 else ''}: seated. {left} left.")
            else:
                ctx["decide"].append(f"{g['guest_id']}{tag} needs {need} seat{'s' if need != 1 else ''} but only {left} remain: waitlisted and told so.")
    return ctx
