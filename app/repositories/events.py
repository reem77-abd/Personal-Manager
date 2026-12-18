"""events table (calendar)."""
from datetime import datetime

from app.repositories._helpers import update_row

UPDATABLE = {"title", "description", "location", "starts_at", "ends_at",
             "all_day", "status", "google_event_id"}


def create_event(conn, user_id: int, title: str, starts_at: datetime,
                 ends_at: datetime | None = None, description: str | None = None,
                 location: str | None = None, all_day: bool = False,
                 google_event_id: str | None = None, source: str = "whatsapp",
                 source_text: str | None = None) -> dict:
    return conn.execute(
        """INSERT INTO events (user_id, title, starts_at, ends_at, description, location,
                               all_day, google_event_id, source, source_text)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
        (user_id, title, starts_at, ends_at, description, location,
         all_day, google_event_id, source, source_text),
    ).fetchone()


def get_event(conn, user_id: int, event_id: int) -> dict | None:
    return conn.execute(
        "SELECT * FROM events WHERE id = %s AND user_id = %s", (event_id, user_id)
    ).fetchone()


def list_events_between(conn, user_id: int, start: datetime, end: datetime,
                        include_cancelled: bool = False) -> list[dict]:
    """Events that START in [start, end). Used for "what do I have today?"."""
    return conn.execute(
        """SELECT * FROM events
           WHERE user_id = %s AND starts_at >= %s AND starts_at < %s
             AND (%s OR status = 'confirmed')
           ORDER BY starts_at""",
        (user_id, start, end, include_cancelled),
    ).fetchall()


def find_events_by_title(conn, user_id: int, text: str, limit: int = 5) -> list[dict]:
    """Case-insensitive search, e.g. to find "the exam" before rescheduling it."""
    return conn.execute(
        """SELECT * FROM events
           WHERE user_id = %s AND status = 'confirmed' AND title ILIKE %s
           ORDER BY starts_at LIMIT %s""",
        (user_id, f"%{text}%", limit),
    ).fetchall()


def update_event(conn, user_id: int, event_id: int, **fields) -> dict | None:
    return update_row(conn, "events", event_id, user_id, fields, UPDATABLE)


def cancel_event(conn, user_id: int, event_id: int) -> dict | None:
    """Soft delete: keep the row (for history), mark it cancelled."""
    return update_event(conn, user_id, event_id, status="cancelled")


def delete_event(conn, user_id: int, event_id: int) -> bool:
    return conn.execute(
        "DELETE FROM events WHERE id = %s AND user_id = %s", (event_id, user_id)
    ).rowcount == 1


# ---- Google Calendar sync (phase 4) ------------------------------------------

def get_event_by_google_id(conn, user_id: int, google_event_id: str) -> dict | None:
    return conn.execute(
        "SELECT * FROM events WHERE user_id = %s AND google_event_id = %s",
        (user_id, google_event_id),
    ).fetchone()


def upsert_google_event(conn, user_id: int, google_event_id: str, title: str,
                        starts_at: datetime, ends_at: datetime | None = None,
                        description: str | None = None, location: str | None = None,
                        all_day: bool = False, status: str = "confirmed") -> dict:
    """
    Insert an event read from Google Calendar, or update our copy if we already
    have it (same google_event_id). source/source_text of an existing row are kept.
    """
    return conn.execute(
        """INSERT INTO events (user_id, google_event_id, title, starts_at, ends_at,
                               description, location, all_day, status, source)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, 'google')
           ON CONFLICT (user_id, google_event_id) DO UPDATE SET
               title = EXCLUDED.title, starts_at = EXCLUDED.starts_at,
               ends_at = EXCLUDED.ends_at, description = EXCLUDED.description,
               location = EXCLUDED.location, all_day = EXCLUDED.all_day,
               status = EXCLUDED.status
           RETURNING *""",
        (user_id, google_event_id, title, starts_at, ends_at, description,
         location, all_day, status),
    ).fetchone()


def cancel_missing_google_events(conn, user_id: int, start: datetime, end: datetime,
                                 seen_google_ids: list[str]) -> int:
    """
    Events of [start, end) that are linked to Google but were not in Google's
    answer were deleted there: mark them cancelled here too. Returns how many.
    """
    return conn.execute(
        """UPDATE events SET status = 'cancelled'
           WHERE user_id = %s AND google_event_id IS NOT NULL AND status = 'confirmed'
             AND starts_at >= %s AND starts_at < %s
             AND NOT (google_event_id = ANY(%s))""",
        (user_id, start, end, seen_google_ids),
    ).rowcount
