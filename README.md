# Basil & Brass: RSVP Headcount Agent

Upload a guest list (Excel). The agent emails every guest, chases non-repliers, classifies free-text replies,
seats VIPs first up to venue capacity, waitlists the rest, and sends the **host** one final headcount email
when the RSVP window closes. It never contacts the caterer.

## Run

```bash
python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt   # or: uv venv --python 3.11
cp .env.example .env                                                      # then fill in secrets
.venv/bin/python -m pytest                                                # full suite (~6 s)
.venv/bin/uvicorn --factory basil_brass.app:create_app --port 8000
```

- Demo: `.venv/bin/python -m basil_brass.simulate --scale 600` runs a 10-guest event (opt-out, "maybe", prompt injection,
  waitlist, silent VIP) on a scaled clock in about 5 s, and prints every email plus the final headcount.
- Upload page: `http://localhost:8000/` · live status: `/status` · JSON: `/api/events`
- `ADAPTER=mock` (default) uses an in-memory mail transport and, without an Anthropic key, an offline keyword
  classifier. `ADAPTER=gmail` needs `GMAIL_ADDRESS` + `GMAIL_APP_PASSWORD` (IMAP must be enabled) and
  `ANTHROPIC_API_KEY`. `.env` is git-ignored; nothing secret is committed.
- `TIME_SCALE=60` makes one real second one virtual minute (a 45-minute window runs in 45 s).
  Tick and poll intervals scale with it. `tests/test_realtime.py` runs the whole flow with real threads at 600x.

## Deploy: GitHub + Vercel + Neon

Storage is SQLite locally and **Neon Postgres** when `DATABASE_URL` is set (same SQL, `basil_brass/db.py`).
Vercel has no always-on process, so there are no background threads there. Instead `GET /api/cron`
(`Authorization: Bearer $CRON_SECRET`) runs one *cycle*: poll the inbox and tick every 10 s for ~50 s, holding a
database lease so overlapping calls cannot double-work. Something must call it **every minute**:

- **Vercel Hobby only allows daily cron**, so use a free external pinger (e.g. cron-job.org, every minute, GET
  `https://<project>.vercel.app/api/cron`, header `Authorization: Bearer <CRON_SECRET>`), or upgrade to Pro and
  add `"crons":[{"path":"/api/cron","schedule":"* * * * *"}]` to `vercel.json`.
- Hobby functions are capped at 60 s, which is why a cycle runs 50 s (`CRON_SECONDS`).
- If cron stops, nothing polls or ticks: replies are not read and the window does not close until it resumes.

Vercel environment variables: `DATABASE_URL` (Neon pooled URL), `ADAPTER=resend`, `RESEND_API_KEY`, `RESEND_FROM`
(or `ADAPTER=gmail` with `GMAIL_ADDRESS`, `GMAIL_APP_PASSWORD`), `ANTHROPIC_API_KEY`, `ADMIN_PASSWORD` (HTTP Basic password for the upload/status pages;
the site refuses to serve them without it), `CRON_SECRET`.

## Architecture (how the invariants are enforced)

| Invariant | Where |
|---|---|
| LLM only classifies | `classifier.py` forces one tool call, validates it strictly (bad output becomes `unclear`). Everything else is `allocation.py`, `outcome.py`, `engine.py`, `mailer.py`. |
| Allowlist, subject prefix, no mail to declined, reminder/clarification caps | `Mailer.send()` is the only path to the transport. It checks all of them itself, independent of callers. |
| Validation failure: host only, no timers | `Engine._validation_failed`; event row is `VALIDATION_FAILED`, never `RUNNING`, and guest-kind mail is blocked for it. |
| Untrusted guest text | Wrapped in `<guest_reply>` with a system prompt telling the model to ignore instructions; quoted history stripped, length capped; output limited to the schema (attendance enum, plus-ones 0-10, sanitised dietary terms). |
| Restart-safe, never double-send | All state in the database (SQLite locally, Postgres on Vercel). Every email has an `idem_key` row in `outbox`, claimed atomically *before* sending. |
| Clock | `clock.py`: `RealClock(scale)`, `ManualClock`. Nothing else reads wall time. Scaled-clock anchor is stored in SQLite. |
| Timing | Tick ≤ 10 s, poll 10-15 s (clamped in `Runner`). Close fires on the first tick at/after the deadline. Reminder timing uses each guest's `last_email_at`. |

## Assumptions

**Input**
1. Sheets are named `Guests` and `Event` (case-insensitive) with the template's column names. Blank rows are ignored.
2. `vip` accepts Yes/No (also y/n/true/false/1/0); blank means No; anything else is a validation error.
3. Validation errors: unreadable file, missing sheet/column, empty guest list, missing/invalid guest email, missing
   name or guest id, duplicate guest id or email, missing/invalid host email, missing event id/name, event id with
   characters other than letters, digits, `-`, `_`, non-positive or non-integer capacity/gap/window, an `Event` sheet without exactly
   one row.
4. **`rsvp_window_minutes` above 120 is rejected**, because the owner expects close within two hours of upload.
5. If the file is invalid but the host email is usable, the host gets one email listing every problem (subject
   `[<EVENT_ID>] Guest list could not be processed`; `[UNKNOWN]` if the event id itself is unusable). If there is no
   usable host email nobody can be emailed, so errors are shown on the upload page only.
6. Re-uploading an `event_id` that is already running or closed is rejected without sending anything. After a
   failed validation the corrected file can be uploaded again.

**Timeline**
7. The window starts when the first initial email is *successfully sent*. If a send fails it is retried on the next tick.
8. Reminders go to guests who have not replied at all, `reminder_gap_minutes` after that guest's last email. A
   guest's clarification email also resets their clock. At most 2 reminders per guest.
9. A guest awaiting clarification gets no reminders (they replied; they were asked a specific question).
10. The window closes on the first tick at or after the deadline (so within 10 s). A reply only counts if it was
    polled before the deadline; later replies are ignored.
11. No acknowledgement emails are sent for ordinary replies (fewer emails, fewer ways to violate the rules).

**Replies**
12. A reply from an address that is not on the roster (including the host and caterer) is ignored. If the same
    address is on two running events the `[EVENT_ID]` tag in the subject picks the event; otherwise the reply is ignored.
13. `yes` with no mention of plus-ones means 0 plus-ones. Plus-ones above 10 are treated as `unclear`.
14. "maybe"/unclear from a guest who has not answered: one clarification email. Still unclear after that: counted
    as not attending and reported as `NO_REPLY`. Unclear replies from guests who already gave a clear answer change nothing.
15. A later clear yes/no replaces an earlier clear answer, until the window closes. **Opt-out is permanent.** A
    declined guest who later changes their mind and says yes becomes attending again (and then may receive the waitlist
    notice if relevant); while declined they are never emailed.
16. Dietary requirements are per-person counts for people who are ATTENDING; waitlisted guests are not counted.
    A guest's count for any one requirement is capped at their party size.
17. If the classifier API fails, the message is retried on later polls; after 3 failures it is treated as `unclear`.

**Seating**
18. A party (guest plus plus-ones) is seated whole or not at all. VIPs first, then others by the order their YES was
    recorded. If a party does not fit it is waitlisted, but later smaller parties that do fit are still seated.
19. Seating is computed at close. The live status page shows the provisional result.
20. Waitlisted guests are told once, at close. Guests with no usable reply get no further email.
21. Final status vocabulary: `ATTENDING`, `DECLINED` (declined or opted out), `WAITLISTED`, `NO_REPLY` (silent, or unresolved
    unclear). The number is the guest's seats including plus-ones. A VIP whose final status is `NO_REPLY` triggers one
    `ESCALATION [<guest_id>]` email to the host at close.

**Delivery**
22. At-most-once: if the process dies between recording an email and confirming it, that row becomes `unknown` at
    restart and is never resent (a missing email is safer than a duplicate). `unknown` rows are visible in the outbox table.
23. A failed send (transport exception) is retried on the next tick; the final-headcount step is retried until it succeeds.
24. Gmail: `Message-ID` identifies inbound mail for de-duplication; messages are marked read only after they are
    stored. The SMTP connection is reused and reconnected once on a dropped connection.
25. Guest identity is the From address; no sender authentication (SPF/DKIM) check is made.
26. Deviation from the original brief: **state may live in Neon Postgres instead of SQLite** when deployed to Vercel, and
    on Vercel the scheduler is driven by an external once-a-minute call rather than an in-process loop. The 10 s tick /
    10 s poll hold only while that call keeps arriving.
27. On Vercel the upload and status pages are behind one shared password (`ADMIN_PASSWORD`), because anyone able to
    upload a roster could otherwise make the sender address email arbitrary people.
28. Default model is `claude-haiku-5-5` (`CLASSIFIER_MODEL` to change).

29. **Resend transport** (`ADAPTER=resend`): sends via the Resend HTTPS API from `RESEND_FROM`. Replies are read by polling
    Resend's received-email list (no webhook), so the sending domain must be verified with **Receiving** enabled
    (MX record) and replies go to the From address. Ids already stored are not refetched; on HTTP 429 the poll returns
    what it has and continues next poll. Sender authentication (SPF/DKIM) is still not checked.
30. **Gemini classifier**: set `GEMINI_API_KEY` (optionally `GEMINI_MODEL`, default `gemini-2.5-flash`) instead of the Anthropic key.
    Same prompt, same strict validation. If both keys are set, Anthropic is used.
31. **Gmail OAuth** (`ADAPTER=gmail_oauth`): Gmail HTTP API with a refresh token (scope `gmail.modify`) instead of an app
    password: `GMAIL_ADDRESS`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`, `GOOGLE_REFRESH_TOKEN` (get it once with
    `scripts/get_gmail_token.py`). Unread inbox mail is read and the UNREAD label is removed after it is stored. If the
    Google Cloud consent screen is left in "Testing", refresh tokens expire after 7 days: set it to "In production".
32. **Open demo mode** (`PUBLIC_ACCESS=1`): removes the password from the upload/status pages so a reviewer can try the app
    without logging in. Anyone with the URL can then upload a roster and make the sender account email the addresses in it,
    so this mode caps a roster at `MAX_GUESTS_PUBLIC` (30) guests and `MAX_RUNNING_PUBLIC` (2) running events. `/api/cron`
    stays protected by `CRON_SECRET`. Turn it off (unset the variable) after the review.
33. **One-time Gmail connect page** (`ENABLE_GMAIL_SETUP=1`): `/setup/gmail` signs in with Google and shows the refresh token once
    (not stored, `Cache-Control: no-store`, state cookie checked). It always needs `ADMIN_PASSWORD` (PUBLIC_ACCESS does not open it;
    on Vercel it returns 503 without one). Google needs a **Web application** OAuth client with the page's redirect URI
    (`https://<your-site>/setup/gmail/callback`, shown on the page); a Desktop client only works locally via `localhost`.
    Remove the variable afterwards.

## Not done / not verified
- The Gmail, Gmail OAuth and Resend adapters and the real Anthropic and Gemini classifiers are covered by unit tests with fakes only; they have not been run against live Gmail or the live API.
- The Postgres path is tested against a local Postgres (`pgserver`), not yet against Neon itself; the Vercel deployment has not been run.
- The simulator uses the offline keyword classifier, so it shows the pipeline and rules, not LLM quality.
