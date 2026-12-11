"""Static content for the explanation pages. Status values are deliberately honest:
live = verified on the deployed site; tests = covered by automated tests with fake mail only; partial = gap."""

STATUS = {"live": "Verified live", "tests": "Tested (automated)", "partial": "Partial"}

REQUIREMENTS = [
    ("Roster", "Host uploads an Excel file: a Guests sheet (ID, name, email, VIP) and an Event sheet (event ID/name, capacity, host email, reminder gap, window).",
     "live", "roster.py, app.py /upload", "test_roster.py::test_valid; uploaded live"),
    ("Validation", "Missing sheet, empty guest list, a guest with no email, or an event with no host email: tell the host clearly and send nothing to guests.",
     "live", "roster.py, engine.py upload()", "test_roster.py (6 cases), test_engine.py::test_invalid_file_emails_host_only; bad file uploaded live, host email delivered"),
    ("First email", "Every guest is emailed once at the start and asked: coming? bringing anyone? dietary requirements?",
     "live", "engine.py advance(), mailer.py", "test_engine.py::test_everyone_gets_one_first_email...; sent live"),
    ("Reminders", "Non-repliers get a reminder after the event's gap, at most two in all.",
     "tests", "engine.py advance()", "test_reminders_capped_at_two_and_timed_from_last_email"),
    ("Opt-out", "A guest who declined, or asks to be left alone, is never emailed again.",
     "tests", "mailer.py send() rule, engine.py apply()", "test_declined_and_opted_out_never_emailed_again"),
    ("Free-text replies", "Guests answer in their own words ('will bring my wife', 'maybe, let me check').",
     "live", "classify.py (Gemini or keyword fallback)", "test_classify.py; one real reply read live: yes, 1 plus-one, vegetarian"),
    ("Unclear replies", "'Maybe' or unclear gets one clarifying email; still unclear after that counts as not attending.",
     "tests", "engine.py apply()", "test_maybe_gets_one_clarification_then_counts_as_not_attending"),
    ("Capacity", "Plus-ones take seats; guests and plus-ones together never exceed venue capacity.",
     "tests", "seating.py", "test_seating.py::test_plus_ones_take_seats_and_never_exceed_capacity"),
    ("Priority", "If oversubscribed: VIPs first, then others in the order they replied; everyone who doesn't fit is clearly told they are waitlisted.",
     "tests", "seating.py, engine.py finish_close()", "test_vips_first_then_reply_order, test_full_flow_final_email_and_escalation"),
    ("Silent VIP", "A VIP who hasn't replied when the window closes is not counted; the host hears straight away.",
     "tests", "engine.py finish_close()", "test_full_flow_final_email_and_escalation (ESCALATION [G004])"),
    ("Never the caterer", "The system talks to guests and the host only.",
     "tests", "mailer.py allowlist", "test_late_reply_ignored_and_stranger_ignored; allowlist checked on every send"),
    ("Final email", "When the window closes the host gets one email, subject 'Final headcount', one line per guest like 'G001 | ATTENDING | 2'.",
     "live", "report.py, engine.py finish_close()", "test_full_flow...; TEST-02 final email sent live"),
    ("Totals", "Below the lines: total headcount including plus-ones, and a count of each dietary requirement.",
     "live", "report.py", "test_full_flow...; TEST-02 final email sent live"),
    ("Subject prefix", "Every email's subject starts with the event ID, e.g. [EV-01].",
     "live", "mailer.py", "test_everyone_gets_one_first_email_with_event_prefix; seen in live mail log"),
    ("Closes within 2 hours", "The owner expects the window to close within two hours of the upload.",
     "partial", "engine.py advance()", "The window closes at its deadline once the scheduler runs. A live run on 10 Dec closed 6.7 hours late because the GitHub job woke the app only about three times a day. Windows over 120 minutes are not rejected."),
    ("No chasing by staff", "Nobody on the team has to chase a single guest.",
     "partial", "app.py /api/cron, .github/workflows/cron.yml", "Fully automatic only while something calls /api/cron. The GitHub schedule proved too slow (hours between runs); a self-chaining job and ticking on page views are the fix, and a 1-minute pinger is the firmest option."),
]

RUBRIC = [
    ("Headcount correctness", "Strong", "Seating is plain deterministic code (seating.py) with its own tests. Whole parties are seated or waitlisted, plus-ones count, final numbers come from the database, never from the model."),
    ("Guest communication rules", "Strong", "One choke point (mailer.py) enforces recipient allowlist, event-ID subject prefix, no mail to decliners, reminder cap 2, clarification cap 1. Rules hold regardless of what the calling code does."),
    ("Understanding free-text replies", "Good", "Model output is forced into a small schema and validated strictly; anything odd becomes 'unclear'. A real reply was read correctly live. Gap: only a handful of real replies tested, and the classifier used is now recorded per message so it can be audited."),
    ("Safety and prompt injection", "Strong", "Guest text is untrusted data. A reply can only change four fields (attendance, plus-ones, dietary), never trigger an email or reach the caterer. Tested with an injection attempt."),
    ("Reliability and restart safety", "Good", "All state in Neon. Every email has an idempotency key claimed before sending, so retries never double-send. A database lease stops overlapping scheduler runs."),
    ("Input validation", "Strong", "Seven kinds of file problems caught and reported in plain words to the host; nothing goes to guests."),
    ("Real-time behaviour", "Gaps", "Serverless hosting has no always-on process, so a scheduler must call /api/cron. A live test on 10 Dec showed GitHub starting the job only about three times a day, so a 7-minute window closed 6.7 hours late, no reminders went out, and four replies sent in time were thrown away (headcount 0). Fixed in code: replies now count by when they were sent, not when they were read, and watching an event page keeps it ticking. The trigger itself still needs a reliable schedule."),
    ("Testing", "Good", "{TESTS} automated tests plus live tests of upload, invitation, reply reading, closing and the final email. Reminders, waitlisting, opt-outs and escalation have not been exercised with real email yet."),
    ("Deployment and integration", "Good", "GitHub, Neon Postgres, Vercel and Gmail are connected and working. Gap: Vercel's production branch is still 'main', so a push to main replaces the live site with the old build."),
    ("Access and privacy", "Gaps", "The site runs in open demo mode with caps (30 guests, 2 running events). Anyone with the link can upload a list and make the Gmail account email those addresses. Turn PUBLIC_ACCESS off when the demo ends."),
]

ASSUMPTIONS = [
    "Sheets are named Guests and Event with the template's column names; blank rows are ignored. VIP is Yes/No; blank means No.",
    "A bad file stops everything: the host gets one email listing every problem (if their address is usable) and guests get nothing. Re-uploading an event ID that is running or closed is rejected.",
    "The window starts when the first invitation is actually sent, and closes on the first scheduler tick at or after the deadline. Replies read after that are ignored.",
    "Reminders go to guests who have not replied at all, 'gap' minutes after that guest's last email. A guest waiting on a clarification gets no reminders.",
    "'Unclear' after the one clarification is reported as NO_REPLY (not DECLINED). A VIP in that state is escalated to the host too.",
    "A later clear yes/no replaces an earlier one until the window closes. Opting out is permanent.",
    "A party (guest plus plus-ones) is seated whole or waitlisted whole. VIPs first, then by the order their YES was recorded; a smaller later party may still take leftover seats.",
    "Waitlisted guests are told once, at close. Dietary counts are per person and only for ATTENDING guests.",
    "Replies are matched to guests by the From address only (no SPF/DKIM check). Mail from addresses not on a running roster, including the caterer, is ignored.",
    "Mail from the sending account's own address is ignored, so the system never reads its own messages as replies.",
    "An email is recorded before it is sent and never resent. If the process dies mid-send, that row is marked 'unknown', not retried.",
    "Where the brief was silent on timing, ticks run every 10 seconds inside each scheduler call and the inbox is polled on each tick.",
]

BUILD_LOG = [
    ("Stack", "Python and FastAPI on Vercel, Neon Postgres, code on GitHub. Chosen because Node.js was not installed on the build machine, so a Next.js app could not be built or tested; Python could."),
    ("Core logic first", "Roster validation, seating, the single guarded mailer, the reply classifier and the engine were written with automated tests before any hosting."),
    ("Gemini key kept off disk", "The Gemini key is stored in the macOS Keychain locally and in Vercel's encrypted variables on the site. It is in no file and no commit."),
    ("Neon and Vercel connected", "A new Neon database was created and its connection string saved as DATABASE_URL in the Vercel project, which is linked to the GitHub repo."),
    ("Bug found live: 500 errors", "Vercel installs a newer Starlette than the local machine; the old TemplateResponse call failed there. Fixed to the form that works on both."),
    ("Google OAuth replaced by app password", "Gmail's OAuth login was rejected (client and refresh token did not match). Switched to a Gmail app password over SMTP and IMAP, which needs no Google Cloud setup."),
    ("Open demo mode", "At the owner's request the password prompt was removed; uploads are capped to limit misuse of the sender account."),
    ("Live end-to-end test", "A real event was uploaded; the invitation arrived; a reply was read and understood; the window closed and the final headcount email was sent."),
    ("Incident: main overwrote the site", "Adding a file to 'main' made Vercel deploy the old build to production, which crashed on the new database. The fresh build was redeployed. Open item: set Vercel's production branch to fresh-build."),
    ("Scheduler", "Vercel's free plan cannot run a job every minute, so a GitHub Actions job calls /api/cron about every 5 minutes, 5 times per run."),
    ("Incident: a late scheduler discarded replies", "A real test on 10 Dec (14 guests, 7-minute window) closed 6.7 hours late because GitHub only started the job a few times a day. The four replies were read in that late cycle, stamped with the read time, ruled \"after the window closed\" and discarded, so the headcount was 0 with three false VIP escalations. Fix: replies are stamped with the mail server's arrival time and applied in the order sent, with regression tests; 2,000 random sample events then all matched an independent check."),
]

PIPELINE = [
    ("1 Upload", "Host uploads the .xlsx. roster.py reads and validates it.", "roster.py"),
    ("2 Store", "Valid roster saved to Neon: one event row, one row per guest. Bad file: host emailed, nothing to guests.", "db.py, engine.upload()"),
    ("3 Invite", "Each guest is emailed once through the guarded mailer. The window starts when the first email is sent.", "mailer.py, transport.py"),
    ("4 Wait and chase", "Every tick: reminders to silent guests after the gap (max 2); one clarification where needed.", "engine.advance()"),
    ("5 Read replies", "Inbox is polled over IMAP. Replies from roster guests are stored, then classified into yes / no / unclear / opt-out.", "transport.py, classify.py"),
    ("6 Apply", "The structured result updates the guest row. The model's output never triggers an action by itself.", "engine.apply()"),
    ("7 Close", "At the deadline: seating is computed (VIPs first, then reply order, capacity incl. plus-ones).", "seating.py, engine.close()"),
    ("8 Report", "Waitlist notices to guests, ESCALATION to the host per silent VIP, then one Final headcount email.", "report.py, engine.finish_close()"),
]

TESTS = [
    ("Upload and access", ["test_app.py::test_upload_page_flow", "test_app.py::test_cron_needs_secret", "test_app.py::test_password_required_for_real_adapter", "test_app.py::test_public_mode_no_password_and_caps", "test_app.py::test_explanation_pages_and_masking", "test_app.py::test_event_page_running_and_closed", "test_app.py::test_requirements_filter_and_static"]),
    ("Reading replies", ["test_classify.py::test_keywords", "test_classify.py::test_injection_cannot_leave_schema", "test_classify.py::test_quoted_history_stripped"]),
    ("Event flow and rules", ["test_engine.py::test_everyone_gets_one_first_email_with_event_prefix", "test_engine.py::test_invalid_file_emails_host_only", "test_engine.py::test_missing_host_email_sends_nothing", "test_engine.py::test_reminders_capped_at_two_and_timed_from_last_email", "test_engine.py::test_declined_and_opted_out_never_emailed_again", "test_engine.py::test_maybe_gets_one_clarification_then_counts_as_not_attending", "test_engine.py::test_full_flow_final_email_and_escalation", "test_engine.py::test_window_closes_within_a_minute_of_deadline", "test_engine.py::test_late_reply_ignored_and_stranger_ignored", "test_engine.py::test_send_failure_is_retried_not_duplicated", "test_engine.py::test_injection_in_reply_only_changes_classification", "test_engine.py::test_duplicate_upload_rejected_and_reupload_after_failure_ok", "test_engine.py::test_late_scheduler_keeps_replies_sent_in_time", "test_engine.py::test_late_scheduler_still_ignores_replies_sent_after_the_deadline", "test_engine.py::test_replies_in_one_poll_are_applied_in_the_order_they_were_sent", "test_engine.py::test_watching_a_live_event_ticks_it"]),
    ("Gmail connection", ["test_imap.py::test_poll_and_ack", "test_imap.py::test_make_transport_prefers_app_password", "test_imap.py::test_own_address_mail_is_ignored", "test_imap.py::test_internaldate_is_used_as_arrival_time"]),
    ("Excel validation", ["test_roster.py::test_valid", "test_roster.py::test_missing_sheet", "test_roster.py::test_empty_list", "test_roster.py::test_guest_without_email", "test_roster.py::test_no_host_email", "test_roster.py::test_duplicates_and_bad_numbers", "test_roster.py::test_not_excel"]),
    ("Seating", ["test_seating.py::test_vips_first_then_reply_order", "test_seating.py::test_plus_ones_take_seats_and_never_exceed_capacity", "test_seating.py::test_smaller_later_party_still_fits"]),
]

LIVE_TESTS = [
    ("Bad file", "A roster with a guest missing an email was uploaded to the live site. Nothing went to guests; the host email 'Guest list could not be processed' was delivered."),
    ("Happy path (TEST-02)", "One guest uploaded; invitation sent; the guest replied in her own words; the system recorded YES, 1 plus-one, 1 vegetarian; at the deadline it sent 'Final headcount' with G001 | ATTENDING | 2."),
]


TEST_COUNT = sum(len(v) for _, v in TESTS)
RUBRIC = [(a, b, c.replace("{TESTS}", str(TEST_COUNT))) for a, b, c in RUBRIC]


def humanize(name: str) -> str:
    base = name.split("::")[-1].removeprefix("test_") if hasattr(str, "removeprefix") else name.split("::")[-1][5:]
    base = base.replace("_", " ")
    return base[:1].upper() + base[1:]


TEST_GROUPS = [(g, [humanize(n) for n in names]) for g, names in TESTS]

SPOKES = [
    ("Host (browser)", "uploads, watches", "Uploads the Excel file and follows progress on one page."),
    ("Neon Postgres", "stores", "Every event, guest, email sent and reply received. The app keeps no memory of its own."),
    ("Gmail", "SMTP send, IMAP read", "Sends invitations and reads replies, using an app password."),
    ("Gemini", "one reply in, JSON out", "Reads a single reply and returns yes, no, unclear or opt-out, plus-ones and dietary needs."),
    ("GitHub", "deploys, calls /api/cron", "Holds the code. GitHub Actions wakes the app about every 5 minutes."),
]

GUARDS = [
    ("Recipient allowlist", "Only a guest on that event's roster, or the host. The caterer is never on the list, so cannot be reached."),
    ("Event ID in every subject", "Every subject starts with [EVENT_ID] so threads are easy to find."),
    ("No mail to anyone who declined", "A guest who declined or opted out is never emailed again, for any reason."),
    ("Caps", "At most 2 reminders and 1 clarifying question per guest."),
    ("Bad file means host only", "If validation failed, only the host hears. No guest email, no timers."),
    ("Recorded before it is sent", "Each email gets a unique key first, so a retry or restart can never send it twice."),
]

OPEN_ITEMS = [
    ("Set the production branch to fresh-build", "In Vercel: Settings, Git, Production Branch. Until then a push to main overwrites the live site."),
    ("Make the scheduler reliable", "GitHub started the job only a few times a day. Replace it with the self-chaining job (a new cron.yml on main), or point a free 1-minute pinger such as cron-job.org at /api/cron."),
    ("Run a multi-guest live test", "Reminders, waitlist, opt-out and a silent VIP, with real email to plus-addresses of one inbox."),
    ("Turn off open demo mode", "Delete the PUBLIC_ACCESS variable when the demo ends so the password gate returns."),
]

ASSUMPTIONS.append("A reply counts by the time the mail server received it, not by when the system read it, so a late scheduler never discards a reply that was sent inside the window.")

ASSUMPTION_GROUPS = [
    ("The file", ASSUMPTIONS[0:2]),
    ("Timing", [ASSUMPTIONS[2], ASSUMPTIONS[3], ASSUMPTIONS[11], ASSUMPTIONS[12]]),
    ("Reading replies", [ASSUMPTIONS[4], ASSUMPTIONS[5], ASSUMPTIONS[8], ASSUMPTIONS[9]]),
    ("Seating and the final email", [ASSUMPTIONS[6], ASSUMPTIONS[7], ASSUMPTIONS[10]]),
]

LOG_TAGS = {
    "Stack": "Decision", "Core logic first": "Built", "Gemini key kept off disk": "Decision",
    "Neon and Vercel connected": "Built", "Bug found live: 500 errors": "Problem, fixed",
    "Google OAuth replaced by app password": "Decision", "Open demo mode": "Decision",
    "Live end-to-end test": "Test", "Incident: main overwrote the site": "Problem, fixed", "Scheduler": "Built", "Incident: a late scheduler discarded replies": "Problem, fixed",
}
TAG_CLS = {"Decision": "p-info", "Built": "p-ok", "Test": "p-brass", "Problem, fixed": "p-warn"}
TAG_COLOR = {"Decision": "var(--slate)", "Built": "var(--accent)", "Test": "var(--brass)", "Problem, fixed": "var(--rust)"}
BUILD_LOG_TAGGED = [(t, b, LOG_TAGS.get(t, "Built")) for t, b in BUILD_LOG]
