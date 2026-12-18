"""
Command line checks for Google, run from the project root
(PHONE = WhatsApp number of a user who already wrote to the bot, digits only):

    python -m app.google link PHONE                  # print the "connect Google" link
    python -m app.google status PHONE                # connected? which email, which scopes
    python -m app.google list PHONE [DAYS]           # events of the next DAYS days (default 7), saved in our table
    python -m app.google add PHONE "Title" "2026-12-18 14:00" [MINUTES]   # create a real event
    python -m app.google move PHONE EVENT_ID "2026-12-18 16:00"           # reschedule it
    python -m app.google cancel PHONE EVENT_ID       # delete it in Google, mark cancelled here
    python -m app.google disconnect PHONE            # revoke access and forget the tokens

EVENT_ID is our id (the number printed by add/list), not Google's id.
Times are in the user's timezone (users.timezone, default Africa/Casablanca).
"""
import sys
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from app.db import get_conn
from app.google import calendar_sync, load_settings, oauth
from app.google.disconnect import disconnect_google
from app.google.errors import GoogleError
from app.google.today import format_day
from app.repositories import events, google_accounts, users
from app.whatsapp.config import normalize_phone

COMMANDS = {"link": 1, "status": 1, "list": 1, "add": 3, "move": 3, "cancel": 2, "disconnect": 1}


def _user(phone: str) -> dict:
    with get_conn() as conn:
        user = users.get_user_by_phone(conn, normalize_phone(phone))
    if not user:
        raise SystemExit("No user with this number. Send any message to the bot first.")
    return user


def _local(text: str, tz: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=ZoneInfo(tz))


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in COMMANDS or len(argv) - 1 < COMMANDS[argv[0]]:
        print(__doc__)
        return 1
    cmd, settings = argv[0], load_settings()
    user = _user(argv[1])
    tz = user["timezone"]

    if cmd == "link":
        print(oauth.make_start_link(settings, user["id"]))
        print(f"Redirect URI that must be registered in Google Cloud: {settings.redirect_uri}")
        return 0
    if cmd == "status":
        with get_conn() as conn:
            acc = google_accounts.get_account(conn, user["id"])
        if not acc:
            print("Not connected.")
            return 1
        print(f"Connected: {acc['google_email']}\nScopes: {' '.join(acc['scopes'])}\n"
              f"Access token valid until: {acc['token_expires_at']:%Y-%m-%d %H:%M} UTC\n"
              f"Refresh token stored: {'yes' if acc['refresh_token'] else 'NO'}")
        return 0
    if cmd == "disconnect":
        with get_conn() as conn:
            print("Disconnected." if disconnect_google(conn, user["id"]) else "Was not connected.")
        return 0

    try:
        cal = calendar_sync.calendar_for_user(get_conn, user["id"], settings)
        if cal is None:
            print("Not connected: run  python -m app.google link PHONE  first.")
            return 1
        if cmd == "list":
            days = int(argv[2]) if len(argv) > 2 else 7
            today = datetime.now(ZoneInfo(tz)).date()
            start = datetime.combine(today, datetime.min.time(), ZoneInfo(tz)).astimezone(timezone.utc)
            end = start + timedelta(days=days)
            with get_conn() as conn:
                counts = calendar_sync.pull_events(conn, user, cal, start, end)
                rows = events.list_events_between(conn, user["id"], start, end)
            print(f"Synced: {counts['saved']} from Google, {counts['cancelled']} marked cancelled.")
            for day_offset in range(days):
                day = today + timedelta(days=day_offset)
                day_rows = [r for r in rows if r["starts_at"].astimezone(ZoneInfo(tz)).date() == day]
                if day_rows:
                    print(format_day(day_rows, day, tz, with_free_time=False))
                    print("  ids: " + ", ".join(str(r["id"]) for r in day_rows))
            return 0
        if cmd == "add":
            start = _local(argv[3], tz)
            minutes = int(argv[4]) if len(argv) > 4 else 60
            with get_conn() as conn:
                ev = calendar_sync.add_event(conn, user, cal, argv[2], start,
                                             start + timedelta(minutes=minutes), source="dashboard")
            print(f"Created event {ev['id']} (Google id {ev['google_event_id']}). Check your Google Calendar.")
            return 0
        if cmd == "move":
            with get_conn() as conn:
                ev = calendar_sync.move_event(conn, user, cal, int(argv[2]), _local(argv[3], tz))
            print(f"Moved event {ev['id']}." if ev else "No such event.")
            return 0
        if cmd == "cancel":
            with get_conn() as conn:
                ev = calendar_sync.cancel_event(conn, user, cal, int(argv[2]))
            print(f"Cancelled event {ev['id']}." if ev else "No such event.")
            return 0
    except GoogleError as exc:
        print(f"FAILED: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
