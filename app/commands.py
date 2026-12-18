"""
Phase 4 temporary responder: a few fixed WhatsApp commands, then echo.
Phase 5 replaces it with the LLM router (which reuses the same functions).

    connect google        -> link to connect Google Calendar
    google status         -> which Google account is connected
    today / aujourd'hui / lyoum   -> today's events (from Google Calendar)
    tomorrow / demain / ghedda    -> tomorrow's events
    anything else         -> "You said: ..."
"""
import logging
import re
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from app.db import get_conn
from app.google import oauth
from app.google.calendar_sync import calendar_for_user
from app.google.config import GoogleSettings
from app.google.errors import GoogleError, NotConnected, ReconnectNeeded, ScopeMissing
from app.google.today import events_of_day, format_day
from app.repositories import google_accounts
from app.whatsapp.handler import echo_responder
from app.whatsapp.parser import IncomingMessage

log = logging.getLogger(__name__)

CONNECT = {"connect google", "google", "connect", "connecter google", "/google"}
STATUS = {"google status", "status"}
TODAY = {"today", "aujourd'hui", "aujourdhui", "lyoum", "lyouma", "what do i have today",
         "what do i have today?"}
TOMORROW = {"tomorrow", "demain", "ghedda", "ghda"}

NOT_CONNECTED = "Google Calendar is not connected yet. Send: connect google"
RECONNECT = ("Your Google connection has expired (in test mode Google ends it after 7 days). "
             "Send: connect google")
NO_SCOPE = "Calendar access was not allowed. Send: connect google, and tick the Calendar box."


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip().lower().replace("’", "'"))


class Phase4Responder:
    def __init__(self, settings: GoogleSettings, conn_factory=get_conn):
        self.settings = settings
        self.conn_factory = conn_factory

    def __call__(self, user: dict, msg: IncomingMessage) -> str | None:
        cmd = _clean(msg.text)
        if cmd in CONNECT:
            link = oauth.make_start_link(self.settings, user["id"])
            return ("Open this link to connect your Google Calendar (valid 30 minutes, "
                    f"do not share it):\n{link}")
        if cmd in STATUS:
            with self.conn_factory() as conn:
                account = google_accounts.get_account(conn, user["id"])
            if not account:
                return NOT_CONNECTED
            return f"Google connected: {account['google_email']}"
        if cmd in TODAY or cmd in TOMORROW:
            return self._day(user, 0 if cmd in TODAY else 1)
        return echo_responder(user, msg)

    def _day(self, user: dict, offset: int) -> str:
        tz = user["timezone"]
        day = datetime.now(ZoneInfo(tz)).date() + timedelta(days=offset)
        try:
            cal = calendar_for_user(self.conn_factory, user["id"], self.settings)
            if cal is None:
                return NOT_CONNECTED
            with self.conn_factory() as conn:
                rows = events_of_day(conn, user, cal, day)
        except ReconnectNeeded:
            return RECONNECT
        except ScopeMissing:
            return NO_SCOPE
        except NotConnected:
            return NOT_CONNECTED
        except GoogleError as exc:
            log.error("calendar read failed: %s", exc)
            return "I could not reach Google Calendar right now. Please try again in a minute."
        return format_day(rows, day, tz)
