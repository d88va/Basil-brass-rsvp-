"""FastAPI: upload page + live status page. Run with:
    .venv/bin/uvicorn --factory basil_brass.app:create_app --port 8000
"""
from __future__ import annotations

import html
import json
import os
import secrets
from contextlib import asynccontextmanager
from typing import Optional

from fastapi import Depends, FastAPI, File, Header, HTTPException, UploadFile
from fastapi.security import HTTPBasic, HTTPBasicCredentials
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import HTMLResponse

from . import store
from .engine import Engine
from .outcome import compute_outcome
from .runner import run_cycle

MAX_UPLOAD_BYTES = 2 * 1024 * 1024
e = html.escape

CSS = """
body{font-family:system-ui,sans-serif;max-width:960px;margin:2rem auto;padding:0 1rem;color:#1c1c1c}
h1{font-size:1.4rem} h2{font-size:1.1rem;margin-top:2rem} table{border-collapse:collapse;width:100%;font-size:.9rem}
th,td{border-bottom:1px solid #ddd;padding:.35rem .5rem;text-align:left} .pill{padding:.1rem .5rem;border-radius:9px;background:#eee}
.RUNNING{background:#d9f2d9}.CLOSED{background:#ddd}.VALIDATION_FAILED{background:#f8d7da}
.err{color:#842029;background:#f8d7da;padding:.5rem 1rem;border-radius:6px} .ok{background:#d9f2d9;padding:.5rem 1rem;border-radius:6px}
nav a{margin-right:1rem}
"""


def page(title: str, body: str, refresh: bool = False) -> str:
    meta = '<meta http-equiv="refresh" content="5">' if refresh else ""
    return (f"<!doctype html><html><head><meta charset='utf-8'>{meta}<title>{e(title)}</title>"
            f"<style>{CSS}</style></head><body><nav><a href='/'>Upload</a><a href='/status'>Live status</a></nav>"
            f"{body}</body></html>")


def event_view(engine: Engine, ev) -> dict:
    now = engine.clock.now()
    out = compute_outcome(engine.db, ev["id"]) if ev["status"] != "VALIDATION_FAILED" else None
    emails = engine.db.all(
        "SELECT created_at, to_addr, subject, kind, status FROM outbox WHERE eid=? ORDER BY seq DESC LIMIT 20",
        (ev["id"],))
    states = {g["guest_id"]: g["state"] for g in store.guests_of(engine.db, ev["id"])}
    return {
        "id": ev["id"], "event_id": ev["event_id"], "event_name": ev["event_name"], "status": ev["status"],
        "capacity": ev["capacity"], "deadline_at": ev["deadline_at"],
        "seconds_to_deadline": (max(0.0, ev["deadline_at"] - now) if ev["deadline_at"] and ev["status"] == "RUNNING" else None),
        "errors": json.loads(ev["errors_json"]) if ev["errors_json"] else [],
        "guests": [{"guest_id": g.guest_id, "name": g.name, "vip": g.vip, "reply_state": states[g.guest_id],
                    "status": g.status, "headcount": g.headcount} for g in out.guests] if out else [],
        "total_headcount": out.total if out else 0,
        "dietary": out.dietary if out else {},
        "emails": [dict(r) for r in emails],
    }


def create_app(engine: Optional[Engine] = None, cfg=None, start_runner: bool = True,
               admin_password: Optional[str] = None, cron_secret: Optional[str] = None,
               serverless: bool = False, public_access: bool = False) -> FastAPI:
    runner = None
    if engine is None:
        from dotenv import load_dotenv
        from .config import build_engine, load_config
        load_dotenv()
        cfg = cfg or load_config()
        engine, runner = build_engine(cfg)
        admin_password = cfg.admin_password if admin_password is None else admin_password
        cron_secret = cfg.cron_secret if cron_secret is None else cron_secret
        serverless = cfg.serverless
        public_access = public_access or cfg.public_access
    if not start_runner or serverless:
        runner = None  # serverless: no background threads; /api/cron drives poll + tick
    admin_password = admin_password or ""
    cron_secret = cron_secret or ""
    basic = HTTPBasic(auto_error=False)

    def require_admin(creds: Optional[HTTPBasicCredentials] = Depends(basic)):
        if public_access:  # explicit opt-in (PUBLIC_ACCESS=1): open demo, guarded by the engine's size caps
            return
        if not admin_password:
            if serverless:  # never expose an open upload form (it can make us email arbitrary people)
                raise HTTPException(503, "ADMIN_PASSWORD is not configured")
            return
        if creds is None or not secrets.compare_digest(creds.password.encode(), admin_password.encode()):
            raise HTTPException(401, "Authentication required", headers={"WWW-Authenticate": "Basic"})

    @asynccontextmanager
    async def lifespan(app):
        if runner:
            runner.start()
        yield
        if runner:
            runner.stop()

    app = FastAPI(title="Basil & Brass RSVP Headcount Agent", lifespan=lifespan)

    @app.get("/", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
    def index():
        return page("Upload guest list", """
<h1>Basil &amp; Brass: upload a guest list</h1>
<p>Upload the event Excel file (sheets <b>Guests</b> and <b>Event</b>). Guests are emailed immediately and
the RSVP window starts.</p>
<form action="/upload" method="post" enctype="multipart/form-data">
<input type="file" name="file" accept=".xlsx" required> <button type="submit">Upload and start</button></form>""")

    @app.post("/upload", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
    async def upload(file: UploadFile = File(...)):
        data = await file.read(MAX_UPLOAD_BYTES + 1)
        if len(data) > MAX_UPLOAD_BYTES:
            raise HTTPException(413, "File too large (max 2 MB).")
        res = await run_in_threadpool(engine.submit_roster, data)
        if res.ok:
            body = (f"<h1>Event {e(res.event_id)} started</h1><p class='ok'>Initial emails sent. "
                    "The RSVP window is now running.</p><p><a href='/status'>Watch live status</a></p>")
        else:
            told = ("The host has been emailed the details." if res.host_notified
                    else "No email was sent (no usable host email address).")
            items = "".join(f"<li>{e(x)}</li>" for x in res.errors)
            body = (f"<h1>Guest list rejected</h1><p class='err'>Nothing was sent to any guest and no timers "
                    f"were started. {e(told)}</p><ul>{items}</ul>")
        return page("Upload result", body)

    @app.get("/api/events", dependencies=[Depends(require_admin)])
    def api_events():
        return [event_view(engine, ev) for ev in store.all_events(engine.db)]

    @app.get("/api/events/{pk}", dependencies=[Depends(require_admin)])
    def api_event(pk: int):
        ev = store.get_event(engine.db, pk)
        if ev is None:
            raise HTTPException(404, "No such event")
        return event_view(engine, ev)

    @app.get("/status", response_class=HTMLResponse, dependencies=[Depends(require_admin)])
    def status():
        parts = ["<h1>Live status</h1>"]
        events = store.all_events(engine.db)
        if not events:
            parts.append("<p>No events yet.</p>")
        for ev in events:
            v = event_view(engine, ev)
            left = ""
            if v["seconds_to_deadline"] is not None:
                s = int(v["seconds_to_deadline"])
                left = f" &middot; closes in {s // 60}m {s % 60:02d}s"
            parts.append(f"<h2>{e(v['event_id'])} &ndash; {e(v['event_name'])} "
                         f"<span class='pill {e(v['status'])}'>{e(v['status'])}</span>{left}</h2>")
            if v["errors"]:
                parts.append("<p class='err'>" + "<br>".join(e(x) for x in v["errors"]) + "</p>")
                continue
            parts.append(f"<p>Capacity {v['capacity']} &middot; headcount so far <b>{v['total_headcount']}</b>"
                         + (" &middot; dietary: " + e(", ".join(f"{k} {n}" for k, n in v["dietary"].items()))
                            if v["dietary"] else "") + "</p>")
            rows = "".join(
                f"<tr><td>{e(g['guest_id'])}</td><td>{e(g['name'])}{' (VIP)' if g['vip'] else ''}</td>"
                f"<td>{e(g['reply_state'])}</td><td>{e(g['status'])}</td><td>{g['headcount']}</td></tr>"
                for g in v["guests"])
            parts.append("<table><tr><th>ID</th><th>Guest</th><th>Reply state</th><th>Status</th><th>Seats</th></tr>"
                         + rows + "</table>")
            erows = "".join(f"<tr><td>{e(m['kind'])}</td><td>{e(m['to_addr'])}</td><td>{e(m['subject'])}</td>"
                            f"<td>{e(m['status'])}</td></tr>" for m in v["emails"])
            parts.append("<details><summary>Recent emails</summary><table><tr><th>Kind</th><th>To</th><th>Subject</th>"
                         "<th>Status</th></tr>" + erows + "</table></details>")
        return page("Live status", "".join(parts), refresh=True)

    @app.get("/api/cron")
    def cron(authorization: Optional[str] = Header(None)):
        if not cron_secret or not authorization or not secrets.compare_digest(
                authorization.encode(), f"Bearer {cron_secret}".encode()):
            raise HTTPException(401, "Unauthorized")
        return run_cycle(engine, duration_seconds=float(os.environ.get("CRON_SECONDS", "50")))

    return app
