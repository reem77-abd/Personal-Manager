"""
"What do I have today?" without the LLM: refresh today's events from Google
(if connected) and format them for WhatsApp. Phase 5 (router) reuses this.
"""
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from app.google.calendar_client import free_slots
from app.google.calendar_sync import pull_events
from app.repositories import events


def day_bounds(day: date, tz: str) -> tuple[datetime, datetime]:
    """Start and end of a local day, in UTC."""
    zone = ZoneInfo(tz)
    start = datetime.combine(day, time(0), zone)
    end = datetime.combine(day + timedelta(days=1), time(0), zone)
    return start.astimezone(timezone.utc), end.astimezone(timezone.utc)


def events_of_day(conn, user: dict, cal, day: date) -> list[dict]:
    start, end = day_bounds(day, user["timezone"])
    if cal is not None:
        pull_events(conn, user, cal, start, end)
    return events.list_events_between(conn, user["id"], start, end)


def format_day(rows: list[dict], day: date, tz: str, with_free_time: bool = True) -> str:
    zone = ZoneInfo(tz)
    header = day.strftime("%A %d %B")
    if not rows:
        return f"{header}: nothing in your calendar. 🎉"
    lines = [f"{header}:"]
    busy = []
    for ev in rows:
        start = ev["starts_at"].astimezone(zone)
        if ev["all_day"]:
            when = "all day"
        else:
            end = ev["ends_at"].astimezone(zone) if ev["ends_at"] else None
            when = start.strftime("%H:%M") + (f"–{end.strftime('%H:%M')}" if end else "")
            busy.append((ev["starts_at"], ev["ends_at"] or ev["starts_at"] + timedelta(hours=1)))
        where = f" ({ev['location']})" if ev.get("location") else ""
        lines.append(f"• {when}  {ev['title']}{where}")
    if with_free_time and busy:
        win_start = datetime.combine(day, time(8), zone).astimezone(timezone.utc)
        win_end = datetime.combine(day, time(20), zone).astimezone(timezone.utc)
        slots = free_slots(busy, win_start, win_end, min_minutes=60)
        if slots:
            free = ", ".join(f"{a.astimezone(zone):%H:%M}–{b.astimezone(zone):%H:%M}" for a, b in slots[:4])
            lines.append(f"Free (8:00–20:00): {free}")
    return "\n".join(lines)
