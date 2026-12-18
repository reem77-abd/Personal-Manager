"""
Keeps our `events` table and the user's Google Calendar in step.

Google Calendar is the reference: the user also edits it from their phone.

    pull_events(conn, user, cal, start, end)   Google -> our table (for "what do I have today?")
    add_event(conn, user, cal, ...)            create in Google, then save here
    move_event(conn, user, cal, event_id, ...) change in Google, then here
    cancel_event(conn, user, cal, event_id)    delete in Google, mark cancelled here

The write functions do NOT ask for confirmation: the confirmation gate
(phase 6) calls them only after the user said yes.

Order of writes: Google first, then our table. If our database write fails
after Google succeeded, the next pull_events repairs our copy (same
google_event_id), so nothing is lost or duplicated.

`cal` can be None when the user has not connected Google: then the write
functions only change our table.
"""
import logging
from datetime import datetime

from app.google.calendar_client import CalendarClient, event_body, from_google
from app.google.config import CALENDAR_SCOPE, GoogleSettings
from app.google.errors import NotConnected
from app.google.tokens import get_account, get_credentials, require_scope
from app.repositories import events

log = logging.getLogger(__name__)


def calendar_for_user(conn_factory, user_id: int, settings: GoogleSettings) -> CalendarClient | None:
    """A CalendarClient for this user, or None if Google is not connected."""
    with conn_factory() as conn:
        try:
            account = get_account(conn, user_id)
        except NotConnected:
            return None
        require_scope(account, CALENDAR_SCOPE)
        creds = get_credentials(conn, user_id, settings)     # renewed + saved if needed
    return CalendarClient(creds, num_retries=settings.max_retries)


def pull_events(conn, user: dict, cal: CalendarClient, start: datetime, end: datetime) -> dict:
    """Copy Google events starting in [start, end) into our table. Returns counts."""
    items = cal.list_events(start, end, show_deleted=True)
    saved, seen = 0, []
    for item in items:
        fields = from_google(item, user["timezone"])
        if "starts_at" not in fields:
            continue                     # cancelled instance without times: nothing to show
        if not (start <= fields["starts_at"] < end):
            continue                     # started before the window (e.g. a multi-day event)
        events.upsert_google_event(conn, user["id"], **fields)
        seen.append(fields["google_event_id"])
        saved += 1
    cancelled = events.cancel_missing_google_events(conn, user["id"], start, end, seen)
    return {"saved": saved, "cancelled": cancelled}


def add_event(conn, user: dict, cal: CalendarClient | None, title: str,
              starts_at: datetime, ends_at: datetime | None = None,
              description: str | None = None, location: str | None = None,
              all_day: bool = False, source: str = "whatsapp",
              source_text: str | None = None) -> dict:
    google_id = None
    if cal is not None:
        created = cal.create_event(event_body(title, starts_at, ends_at, user["timezone"],
                                              all_day, description, location))
        google_id = created["id"]
        if not ends_at and created.get("end"):
            ends_at = from_google(created, user["timezone"]).get("ends_at")
    return events.create_event(conn, user["id"], title, starts_at, ends_at, description,
                               location, all_day, google_id, source, source_text)


def move_event(conn, user: dict, cal: CalendarClient | None, event_id: int,
               starts_at: datetime, ends_at: datetime | None = None) -> dict | None:
    """Reschedule. If no new end is given, the event keeps its length."""
    event = events.get_event(conn, user["id"], event_id)
    if event is None:
        return None
    if ends_at is None and event["ends_at"]:
        ends_at = starts_at + (event["ends_at"] - event["starts_at"])
    if cal is not None and event["google_event_id"]:
        body = event_body(event["title"], starts_at, ends_at, user["timezone"], event["all_day"])
        cal.patch_event(event["google_event_id"], {"start": body["start"], "end": body["end"]})
    return events.update_event(conn, user["id"], event_id, starts_at=starts_at, ends_at=ends_at)


def rename_event(conn, user: dict, cal: CalendarClient | None, event_id: int, **fields) -> dict | None:
    """Change title / description / location."""
    allowed = {"title": "summary", "description": "description", "location": "location"}
    unknown = set(fields) - set(allowed)
    if unknown:
        raise ValueError(f"cannot change {sorted(unknown)} here")
    event = events.get_event(conn, user["id"], event_id)
    if event is None:
        return None
    if cal is not None and event["google_event_id"]:
        cal.patch_event(event["google_event_id"], {allowed[k]: v for k, v in fields.items()})
    return events.update_event(conn, user["id"], event_id, **fields)


def cancel_event(conn, user: dict, cal: CalendarClient | None, event_id: int) -> dict | None:
    event = events.get_event(conn, user["id"], event_id)
    if event is None:
        return None
    if cal is not None and event["google_event_id"]:
        cal.delete_event(event["google_event_id"])     # already gone in Google = fine
    return events.cancel_event(conn, user["id"], event_id)
