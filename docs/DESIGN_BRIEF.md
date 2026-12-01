# Design brief: Basil & Brass Headcount

Paste or attach this to Claude Design to redesign the whole app.

## 1. What it is

Basil & Brass is an events agency in Pune. It runs about 15 client dinners and offsites a month, each with 40 to 120 guests. Today an executive emails the guest list, chases the quiet ones and keeps a tally in a spreadsheet. The final headcount is wrong about one event in three, and the caterer over-orders, costing the agency ₹40,000 to ₹60,000 each time.

This app removes the chasing. The host uploads an Excel guest list and the system does the rest:

- Emails every guest once, asking: are you coming? are you bringing anyone? any dietary requirements?
- Reminds guests who have not replied (at most 2 reminders each).
- Reads replies written in people's own words ("will bring my wife", "maybe, let me check").
- Seats VIPs first, then others in the order they replied, up to venue capacity (plus-ones take seats). Guests who do not fit are told they are waitlisted.
- When the RSVP window closes, sends the host one "Final headcount" email. A VIP who never replied is flagged in a separate escalation email.
- Never contacts the caterer.

Live site: https://basilbrass-eight.vercel.app
Local: http://localhost:8000 (demo mode, no real email)

## 2. Two ideas the design should make people feel

1. **The AI only reads replies.** It turns free text into a tiny record (yes / no / unclear / opt-out, plus-ones, dietary needs). Every count, seat and email decision is ordinary code checked against the database.
2. **The host decides the hard calls.** A silent VIP is not counted and the host is told straight away. The system reports; the human decides.

## 3. Users

- **Event host / agency executive.** Not technical. Uploads a file, wants to trust the number without re-checking it, glances at one page to see progress.
- **Reviewer / assessor** (this is a course mid-term build). Wants to see what was built, how it works behind the scenes, what was tested and what is still open.

## 4. Pages and the content each must hold

All pages share a top navigation: Upload, How it works, Under the hood, Requirements, Assessment, Tests, Assumptions, Build log. The nav is long; it must wrap or collapse well on mobile.

### 4.1 Upload (home) `/`
- Headline "Get the headcount right" and one-paragraph explanation.
- File picker (.xlsx only) and an "Upload and start" button.
- Link: "Download the template" (a workbook with a Guests sheet and an Event sheet).
- Demo-mode notice (shown when real email is off).
- Events list: event ID (link), name, status pill. Empty state: "No events yet."

### 4.2 File rejected `/upload` (error state)
- "This file can't be used yet".
- Says nothing was sent to any guest, and whether the host was emailed the problems (or that no usable host email was found, so nobody was emailed).
- A list of problems in plain words, for example: "Guest G001: email is missing", "Event: host_email is missing", "The guest list is empty", "The workbook has no 'Event' sheet".
- Link to fix the file and upload again.

### 4.3 Event status `/events/{id}` (live, refreshes every 10 seconds)
- Header: event name, status pill: RUNNING, CLOSING, CLOSED or VALIDATION_FAILED.
- Three headline numbers: headcount (label "yes so far (provisional)" while running, "final headcount" once closed), venue capacity, minutes until the window closes (only while running).
- Guest table: guest ID, name with a VIP tag, reply (PENDING, YES, NO, OPTED_OUT, UNCLEAR) with reminder count, plus-ones, dietary needs (for example "vegetarian ×1"), final result (ATTENDING with seat count, DECLINED, WAITLISTED, NO_REPLY).
- Email log (latest 100): kind (initial, reminder, clarification, waitlist, final, escalation, validation), recipient, subject, status (sent, failed, claimed, unknown).
- VALIDATION_FAILED variant: shows the list of errors instead of the table.

### 4.4 How it works `/how-it-works`
- The two rules (section 2) in plain words.
- "What it is made of": six cards: GitHub (code), Vercel (runs the app on demand), Neon Postgres (every event, guest, email, reply), Gmail (sends invitations, reads replies), Gemini (reads one reply at a time, returns JSON), GitHub Actions (calls the scheduler about every 5 minutes).
- "One event, start to finish": eight steps: Upload, Store, Invite, Wait and chase, Read replies, Apply, Close, Report. Each has a short description and the code file behind it.
- "The guard on every email": one function checks the recipient is a rostered guest or the host, adds the [EVENT_ID] subject prefix, refuses anyone who declined or opted out, enforces the reminder and clarification caps, and records each email before sending so a retry never sends twice.
- "Why a scheduler is needed": the host runs on demand; something must call it regularly.

### 4.5 Under the hood `/under-the-hood` (live data, refreshes every 10 seconds)
Reads from the database. Guest emails are masked (`d•••@gmail.com`); no message text is shown.
- Configuration: database (Neon Postgres or local SQLite), mail transport, reply reader (Gemini, Anthropic or offline keyword rules), open demo mode on/off, time scale, reminder and clarification caps.
- Activity: scheduler running now (yes/no), last email sent, last reply received, replies stored versus waiting.
- Counts: events by status, guests by status, emails by kind and status.
- Latest emails (15): time, event, kind, masked recipient, status.
- Latest replies (10): time, event and guest, masked sender, how it was read (yes/no/unclear/opt_out), plus-ones, which reader read it (Gemini model or keyword). Replies from addresses not on a roster are shown as "(not on a roster)".

### 4.6 Requirements `/requirements`
A table of 16 requirements taken from the problem statement. Columns: area, requirement, status, code and evidence. Status has three values and each needs its own visual treatment: **Verified live** (green), **Tested (automated)** (neutral), **Partial** (warning). A summary line gives the counts.

### 4.7 Assessment `/assessment`
A self-assessment of 10 criteria with a level (Strong, Good, Gaps) and a reason. It is explicitly not the official marking rubric and has no invented scores. Below it, an "Open items" list.

### 4.8 Tests `/tests`
33 automated tests grouped by topic (Upload and access, Reading replies, Event flow and rules, Gmail connection, Excel validation, Seating), each listed by name. Then "Live checks on this site": the bad-file test and the happy-path test.

### 4.9 Assumptions `/assumptions`
A numbered list of 12 choices made where the brief was silent.

### 4.10 Build log `/build-log`
Ten dated-style entries in order: what was built, what broke and how it was fixed (for example the template error on newer libraries, Gmail login rejected so it was switched to an app password, and the incident where pushing to `main` replaced the live site).

## 5. Emails (part of the experience)

The product also sends plain-text emails. A redesign may propose a simple, consistent email look, but they must stay readable as plain text.
- Subject always starts with the event ID, for example `[EV-01] You're invited: Annual Client Dinner`.
- Guest emails: invitation (three questions), reminder, clarifying question, waitlist notice.
- Host emails: "Final headcount", "ESCALATION [G004]", "Guest list could not be processed".
- The final headcount body must keep this exact format:

```
G001 | ATTENDING | 2
G002 | DECLINED | 0
G003 | WAITLISTED | 0
G004 | NO_REPLY | 0

Total headcount (including plus-ones): 2

Dietary requirements:
vegetarian: 1
```

## 6. Data and states to design for

- Event status: RUNNING, CLOSING, CLOSED, VALIDATION_FAILED.
- Guest reply: PENDING, YES, NO, OPTED_OUT, UNCLEAR.
- Guest final result: ATTENDING, DECLINED, WAITLISTED, NO_REPLY.
- Email status: sent, failed (will retry), claimed, unknown.
- Empty states: no events, no emails yet, no replies yet.
- Long names and many guests (up to 120 rows).
- Open demo mode banner; demo mode (no real email) notice.

## 7. Current visual style (what exists today)

Calm editorial look: warm paper background (`#faf7f2`), serif headings (Georgia), clean system sans body text, hairline row dividers instead of boxes, one green accent (`#2f5d3a`), a rust warning colour (`#a4452a`), automatic dark mode through `prefers-color-scheme`. Content column about 860 px wide.

This is a starting point, not a constraint. The redesign can change it, but it should stay calm, trustworthy and readable, because the number on the page drives a real catering order.

## 8. Technical constraints

- Server-rendered HTML templates (Jinja) with plain CSS in one base template. No JavaScript framework. Light JavaScript is fine if it degrades gracefully.
- Status and under-the-hood pages refresh themselves every 10 seconds (currently a meta refresh).
- Must work on mobile; must support light and dark mode.
- Keep accessibility basics: colour is never the only signal (status pills need text), sufficient contrast, keyboard-usable file upload.
- Deliver as HTML and CSS that can replace the files in `bb/templates/`: `base.html`, `home.html`, `rejected.html`, `event.html`, `how.html`, `hood.html`, `requirements.html`, `assessment.html`, `tests.html`, `assumptions.html`, `buildlog.html`, `setup.html`, `token.html`.

## 9. Redesign goals

1. The host can trust the number: make the headcount, the seat count and the "what happens next" unmistakable on the event page.
2. A timeline or progress feel on the event page (invited, replies coming in, window closing, closed) instead of only a table.
3. Make "the AI only reads, the host decides" visible: for example show the reply as the guest wrote it next to the structured record it became (only where privacy allows).
4. Make the explanation pages read as a coherent story for a reviewer: an architecture diagram on How it works, a clear status legend on Requirements, a scannable scorecard on Assessment.
5. Clear status language everywhere; no jargon like "claimed" or "unknown" without an explanation.
6. A cleaner, shorter navigation: group the explanation pages (How it works, Under the hood, Requirements, Assessment, Tests, Assumptions, Build log) under one section, keep Upload and events as the primary area.

## 10. Do not change

- The wording of the final headcount email format (section 5).
- The rule statements in section 2.
- Status names (they are stored in the database and shown in the emails).
- Privacy: guest emails stay masked on the public under-the-hood page and no reply text is shown there.
