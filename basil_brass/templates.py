"""Email wording. Subjects here are bare; Mailer.send() adds the "[EVENT_ID] " prefix."""
from __future__ import annotations

from .outcome import Outcome


def initial(guest_name: str, event_name: str, window_minutes: int):
    subject = f"You're invited: {event_name}"
    body = (
        f"Hello {guest_name},\n\n"
        f"You are invited to {event_name}. Please reply to this email within {window_minutes} minutes and tell us:\n"
        "  1. Are you coming?\n"
        "  2. Are you bringing anyone? If so, how many people?\n"
        "  3. Do you or your guests have any dietary requirements?\n\n"
        "If you would rather not receive further emails about this event, just say so in your reply.\n\n"
        "Thank you,\nBasil & Brass Events\n"
    )
    return subject, body


def reminder(guest_name: str, event_name: str, n: int):
    subject = f"Reminder {n}: please RSVP for {event_name}"
    body = (
        f"Hello {guest_name},\n\n"
        f"We haven't heard from you yet about {event_name}. Please reply to this email and tell us:\n"
        "  1. Are you coming?\n"
        "  2. Are you bringing anyone? If so, how many people?\n"
        "  3. Do you or your guests have any dietary requirements?\n\n"
        "Thank you,\nBasil & Brass Events\n"
    )
    return subject, body


def clarification(guest_name: str, event_name: str):
    subject = "Quick clarification on your RSVP"
    body = (
        f"Hello {guest_name},\n\n"
        f"Thanks for your reply about {event_name}. We weren't able to tell from it whether you will attend. "
        "Could you reply with a clear answer: yes or no, how many people are coming in total "
        "(including anyone you are bringing), and any dietary requirements?\n\n"
        "If we don't get a clear answer, we will have to count you as not attending.\n\n"
        "Thank you,\nBasil & Brass Events\n"
    )
    return subject, body


def waitlist(guest_name: str, event_name: str):
    subject = "You are on the waitlist"
    body = (
        f"Hello {guest_name},\n\n"
        f"Thank you for your RSVP to {event_name}. The venue is full, so we are sorry to say you are on the "
        "WAITLIST and you do not currently have a seat. We will contact you only if a seat opens up.\n\n"
        "Basil & Brass Events\n"
    )
    return subject, body


def final_headcount(event_name: str, outcome: Outcome):
    lines = [f"{g.guest_id} | {g.status} | {g.headcount}" for g in outcome.guests]
    diet = [f"  {req}: {n}" for req, n in outcome.dietary.items()] or ["  none reported"]
    body = (
        f"Final headcount for {event_name}\n\n"
        + "\n".join(lines)
        + f"\n\nTotal headcount (including plus-ones): {outcome.total}\n\n"
        + "Dietary requirements:\n" + "\n".join(diet) + "\n"
    )
    return "Final headcount", body


def escalation(guest_id: str, guest_name: str, event_name: str):
    subject = f"ESCALATION [{guest_id}]"
    body = (
        f"VIP guest {guest_name} ({guest_id}) did not give a usable RSVP for {event_name} before the window "
        "closed. They are NOT included in the headcount. Please decide whether to follow up personally.\n"
    )
    return subject, body


def validation_failed(errors: list[str]):
    subject = "Guest list could not be processed"
    body = (
        "The guest list you uploaded has problems, so nothing has been sent to any guest and no timers "
        "have been started. Please fix the following and upload it again:\n\n"
        + "\n".join(f"  - {e}" for e in errors) + "\n"
    )
    return subject, body
