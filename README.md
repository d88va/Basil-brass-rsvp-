# Basil & Brass: Final Headcount

Built for the MESA Term 2 mid-term (Basil & Brass Events, Pune). The host uploads an Excel guest list; the
system emails every guest, chases the quiet ones, reads free-text replies, seats VIPs first up to venue capacity,
waitlists the rest, and emails the **host** one `Final headcount` when the RSVP window closes. It never contacts the caterer.

## Two rules
1. **The model only reads replies.** It turns free text into `{attendance, plus_ones, dietary}`. Every count, seat, timer and email decision is plain code (`seating.py`, `engine.py`, `mailer.py`), and model output that does not fit the schema becomes "unclear".
2. **The host decides the hard calls.** A silent VIP is not counted and the host gets `ESCALATION [G004]` at once.

## Files
| Piece | File |
|---|---|
| Excel read + validation | `bb/roster.py` |
| Seating (VIP first, then reply order, plus-ones take seats) | `bb/seating.py` |
| Reply classification (Anthropic / Gemini / offline keywords) | `bb/classify.py` |
| The only way out to email: allowlist, `[EVENT_ID]` subject, reminder caps, no mail to decliners | `bb/mailer.py` |
| Gmail (OAuth) and in-memory transports | `bb/transport.py` |
| Scheduler tick, replies, close, final email, escalation | `bb/engine.py` |
| Final email format | `bb/report.py` |
| Web pages + `/api/cron` + one-time Gmail connect | `bb/app.py`, `bb/templates/` |

## Run locally (no keys needed)
```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m pytest                       # 28 tests
.venv/bin/python -m bb.simulate                  # a whole event, printed
.venv/bin/uvicorn --factory bb.app:create_app --port 8000
```
Default `ADAPTER=memory` sends no real mail.

## Deploy: GitHub + Neon + Vercel + Google
1. Push this folder to GitHub. 2. Create a Neon project and copy the **pooled** connection string. 3. Import the repo in Vercel.
4. Google Cloud: enable the Gmail API, create a **Web application** OAuth client with redirect URI `https://<your-site>/setup/gmail/callback`, set the consent screen to *In production* (otherwise the token expires in 7 days).
5. In Vercel set the env vars below, with `ENABLE_GMAIL_SETUP=1`; visit `/setup/gmail`, approve the "unverified app" warning, copy the refresh token into `GOOGLE_REFRESH_TOKEN`, then remove `ENABLE_GMAIL_SETUP`.
6. Vercel has no always-on process. Call `GET /api/cron` (header `Authorization: Bearer <CRON_SECRET>`) **every minute** from a free pinger such as cron-job.org; each call polls the inbox and ticks every 10 s for ~50 s. Hobby-plan cron is daily only, so the external pinger is needed.

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | Neon pooled URL (empty = local SQLite) |
| `ADAPTER` | `gmail` for real mail |
| `ADMIN_PASSWORD` | HTTP Basic password for the pages (required with `gmail`) |
| `CRON_SECRET` | protects `/api/cron` |
| `GMAIL_ADDRESS`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN` | Gmail |
| `GEMINI_API_KEY` or `ANTHROPIC_API_KEY` | reply classification (none = offline keyword fallback) |

Gmail scope is `gmail.modify`, not send-only, because the system must read guest replies.

## Assumptions
- Sheets are `Guests` and `Event` with the template's columns. `vip` is Yes/No; blank means No.
- A bad file stops everything: the host gets one email listing the problems (if the host email is usable), guests get nothing.
- Re-uploading an event ID that is running or closed is rejected; after a failed validation the fixed file can be uploaded again.
- The window starts when the first guest email is actually sent. It closes on the first tick at or after the deadline (ticks every 10 s). Replies polled after that are ignored.
- Reminders go to guests with no reply, `reminder_gap_minutes` after that guest's last email, max 2. A guest awaiting clarification gets no reminders.
- "Maybe"/unclear gets one clarification; still unclear means not attending, reported `NO_REPLY`. A VIP in that state is escalated too.
- A later clear yes/no replaces an earlier one until the window closes. Opting out is permanent.
- Parties are seated whole or not at all. VIPs first, then by the order their YES was recorded; a smaller later party can still take leftover seats.
- Waitlisted guests are told once, at close. Declined guests are shown as `DECLINED` (including opt-outs).
- Dietary counts are per person, attending guests only.
- Email is recorded before sending and never resent; a crash mid-send is marked `unknown`, not retried.
- Replies from addresses not on a running roster (including the caterer) are ignored.

## Not yet verified
Gmail, Neon, Vercel and the live Gemini/Anthropic calls are written but not yet run against the real services; only the logic and the mock transport are tested.
