"""
Google Calendar client, on top of Google's official google-api-python-client.
Works on the user's main ("primary") calendar.

    cal = CalendarClient(credentials)       # from tokens.get_credentials
    cal.list_events(start, end)             # list of Google event dicts
    cal.create_event(body) / patch_event(id, changes) / delete_event(id)

Plus helpers to convert between Google's format and our `events` table:
    event_body(...)     our fields  -> Google JSON
    from_google(item)   Google JSON -> our fields
    free_slots(...)     free time between events (computed here, no extra API call)

Text that comes from Google (titles, descriptions, locations) may be written
by OTHER people (an invitation). Treat it as untrusted data: when it goes
into an LLM prompt, wrap it with app.llm.safety.wrap_untrusted.
"""
import logging
import uuid
from datetime import date, datetime, time as dtime, timedelta, timezone
from zoneinfo import ZoneInfo

from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from app.google.errors import GoogleError, ReconnectNeeded

log = logging.getLogger(__name__)

MAX_TEXT = 4000            # longer descriptions are cut when we store them
MAX_PAGES = 20             # 20 x 250 events is more than enough for one window


def _rfc3339(dt: datetime) -> str:
    if dt.tzinfo is None:
        raise ValueError("datetimes sent to Google must have a timezone")
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


class CalendarClient:
    def __init__(self, credentials=None, calendar_id: str = "primary", http=None,
                 num_retries: int = 2):
        """`http` is only for tests (googleapiclient.http.HttpMockSequence)."""
        if http is not None:
            self.service = build("calendar", "v3", http=http, cache_discovery=False)
        else:
            self.service = build("calendar", "v3", credentials=credentials, cache_discovery=False)
        self.calendar_id = calendar_id
        # The library retries 429 / 5xx / rate-limit 403 itself, with backoff.
        self.num_retries = num_retries

    # ---- read -------------------------------------------------------------

    def list_events(self, start: datetime, end: datetime, show_deleted: bool = False,
                    query: str | None = None) -> list[dict]:
        """Events overlapping [start, end), recurring events expanded, sorted by start."""
        events = self.service.events()
        request = events.list(calendarId=self.calendar_id, timeMin=_rfc3339(start),
                              timeMax=_rfc3339(end), singleEvents=True, orderBy="startTime",
                              maxResults=250, showDeleted=show_deleted, q=query)
        items = []
        for _ in range(MAX_PAGES):
            data = self._run(request)
            items.extend(data.get("items", []))
            request = events.list_next(request, data)
            if request is None:
                return items
        raise GoogleError("too many events in this time window")

    def get_event(self, google_id: str) -> dict:
        return self._run(self.service.events().get(calendarId=self.calendar_id, eventId=google_id))

    # ---- write (callers must have the user's confirmation first) ----------

    def create_event(self, body: dict) -> dict:
        """
        We choose the event id ourselves. If the network fails after Google
        created the event and the request is retried, Google answers 409
        "already exists" instead of creating a duplicate; then we read it back.
        """
        body = dict(body)
        body.setdefault("id", "pm" + uuid.uuid4().hex)   # allowed chars: a-v and 0-9
        try:
            return self._run(self.service.events().insert(calendarId=self.calendar_id, body=body))
        except GoogleError as exc:
            if exc.status == 409:
                return self.get_event(body["id"])
            raise

    def patch_event(self, google_id: str, changes: dict) -> dict:
        """Change only the given fields (e.g. a new start and end)."""
        return self._run(self.service.events().patch(
            calendarId=self.calendar_id, eventId=google_id, body=changes))

    def delete_event(self, google_id: str) -> bool:
        """True if deleted now, False if it was already gone (404/410)."""
        try:
            self._run(self.service.events().delete(calendarId=self.calendar_id, eventId=google_id))
            return True
        except GoogleError as exc:
            if exc.status in (404, 410):
                return False
            raise

    def check_connection(self) -> dict:
        """Reads the calendar's name and timezone: proves the credentials work."""
        return self._run(self.service.calendars().get(calendarId=self.calendar_id))

    # ---- internals ----------------------------------------------------------

    def _run(self, request) -> dict:
        """Execute one API request; turn library errors into our GoogleError."""
        try:
            return request.execute(num_retries=self.num_retries) or {}
        except HttpError as exc:
            status = exc.resp.status
            reason = (exc.error_details[0].get("reason")
                      if isinstance(exc.error_details, list) and exc.error_details else None)
            if status == 401:
                raise ReconnectNeeded("Google refused our token: connect Google again",
                                      status=401, reason=reason) from None
            raise GoogleError(f"Google Calendar error {status}: {exc.reason}"[:300],
                              status=status, reason=reason) from None
        except Exception as exc:
            from google.auth.exceptions import RefreshError, TransportError
            if isinstance(exc, RefreshError):
                raise ReconnectNeeded("Google access expired or was removed: connect Google again") from None
            if isinstance(exc, (TransportError, OSError)):
                raise GoogleError(f"network error talking to Google: {type(exc).__name__}") from None
            raise


# ---- conversions --------------------------------------------------------------

def event_body(title: str, starts_at: datetime, ends_at: datetime | None = None,
               tz: str = "Africa/Casablanca", all_day: bool = False,
               description: str | None = None, location: str | None = None) -> dict:
    """Our fields -> Google event JSON. Default length: 1 hour (all-day: 1 day)."""
    zone = ZoneInfo(tz)
    if all_day:
        first = starts_at.astimezone(zone).date()
        last = ends_at.astimezone(zone).date() if ends_at else first + timedelta(days=1)
        if last <= first:
            last = first + timedelta(days=1)       # Google's end date is EXCLUSIVE
        start, end = {"date": first.isoformat()}, {"date": last.isoformat()}
    else:
        ends_at = ends_at or starts_at + timedelta(hours=1)
        start = {"dateTime": starts_at.astimezone(zone).isoformat(), "timeZone": tz}
        end = {"dateTime": ends_at.astimezone(zone).isoformat(), "timeZone": tz}
    body = {"summary": title, "start": start, "end": end}
    if description:
        body["description"] = description
    if location:
        body["location"] = location
    return body


def _parse_time(part: dict, tz: str) -> tuple[datetime, bool]:
    if part.get("dateTime"):
        dt = datetime.fromisoformat(part["dateTime"])
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo(part.get("timeZone") or tz))
        return dt.astimezone(timezone.utc), False
    day = date.fromisoformat(part["date"])     # all-day: midnight in the user's timezone
    return datetime.combine(day, dtime(0), ZoneInfo(tz)).astimezone(timezone.utc), True


def from_google(item: dict, tz: str = "Africa/Casablanca") -> dict:
    """Google event JSON -> fields of our `events` table."""
    status = "cancelled" if item.get("status") == "cancelled" else "confirmed"
    fields = {"google_event_id": item["id"], "status": status,
              "title": (item.get("summary") or "(no title)")[:500],
              "description": (item.get("description") or None),
              "location": (item.get("location") or None)}
    if fields["description"]:
        fields["description"] = fields["description"][:MAX_TEXT]
    if item.get("start"):
        fields["starts_at"], fields["all_day"] = _parse_time(item["start"], tz)
        fields["ends_at"] = _parse_time(item["end"], tz)[0] if item.get("end") else None
        if fields["ends_at"] and fields["ends_at"] < fields["starts_at"]:
            fields["ends_at"] = None
    return fields


def free_slots(busy: list[tuple[datetime, datetime]], window_start: datetime,
               window_end: datetime, min_minutes: int = 30) -> list[tuple[datetime, datetime]]:
    """
    Free periods of at least `min_minutes` inside [window_start, window_end),
    given busy (start, end) periods. Example: free time today between 08:00 and 20:00.
    """
    slots, cursor = [], window_start
    for start, end in sorted(busy):
        if end <= cursor or start >= window_end:
            continue
        if start > cursor and start - cursor >= timedelta(minutes=min_minutes):
            slots.append((cursor, start))
        cursor = max(cursor, end)
    if window_end - cursor >= timedelta(minutes=min_minutes):
        slots.append((cursor, window_end))
    return slots
