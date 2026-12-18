"""
What happens to ONE incoming WhatsApp message.

    allowed number? -> not too old? -> not too many messages? -> user row
    -> already handled? (duplicate webhook) -> "typing..." -> responder -> send

The *responder* is the function that decides the answer. In phase 3 it is
`echo_responder`. In phase 5 it becomes the router. Phase 6: an answer with .buttons is sent with Yes / No buttons.
"""
import logging
import threading
import time
from collections import defaultdict, deque
from datetime import datetime, timedelta, timezone
from typing import Callable, Protocol

from app.db import get_conn
from app.repositories import conversations, users, whatsapp_inbound
from app.whatsapp.config import WhatsAppSettings
from app.whatsapp.parser import IncomingMessage

log = logging.getLogger(__name__)

# A message older than this cannot be answered anyway (24-hour window), e.g.
# when Meta re-sends old webhooks after our server was off for a day.
MAX_MESSAGE_AGE = timedelta(hours=24)

UNSUPPORTED_REPLY = ("For now I can only read text messages. "
                     "Pour l'instant je lis seulement les messages texte.")
ERROR_REPLY = "Sorry, something went wrong on my side. Please try again in a minute."

# responder(user_row, message) -> answer text, or None for "no answer"
Responder = Callable[[dict, IncomingMessage], str | None]


class Sender(Protocol):
    def send_text(self, to: str, text: str) -> list[str]: ...
    def send_buttons(self, to: str, text: str, buttons: list[tuple[str, str]]) -> list[str]: ...
    def mark_read(self, message_id: str, typing: bool = True) -> None: ...


def echo_responder(user: dict, message: IncomingMessage) -> str:
    """Phase 3 placeholder: repeat what the user wrote."""
    return f"You said: {message.text}"


class RateLimiter:
    """At most `limit` messages per `window` seconds per phone number (kept in memory)."""

    def __init__(self, limit: int, window: float = 60.0, clock=time.monotonic):
        self.limit, self.window, self.clock = limit, window, clock
        self._hits: dict[str, deque] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str) -> bool:
        now = self.clock()
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] > self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True


class MessageHandler:
    def __init__(self, settings: WhatsAppSettings, sender: Sender,
                 responder: Responder = echo_responder, conn_factory=get_conn,
                 now=lambda: datetime.now(timezone.utc)):
        self.settings = settings
        self.sender = sender
        self.responder = responder
        self.conn_factory = conn_factory
        self.now = now
        self.limiter = RateLimiter(settings.max_messages_per_minute)

    def handle(self, msg: IncomingMessage) -> str:
        """Process one message. Returns a short outcome word (used by tests and logs)."""
        if self.settings.allowed_phones and msg.sender not in self.settings.allowed_phones:
            # Do not answer, do not create a user: unknown numbers get nothing.
            log.warning("ignored message from a number not in ALLOWED_PHONES (…%s)", msg.sender[-4:])
            return "not_allowed"
        if self.now() - msg.sent_at > MAX_MESSAGE_AGE:
            return "too_old"
        if not self.limiter.allow(msg.sender):
            log.warning("rate limit reached for …%s", msg.sender[-4:])
            return "rate_limited"

        # 1) Remember the message id FIRST, in its own transaction. If Meta sends
        #    the webhook again, the second copy stops here. (If we crash later,
        #    the message is not retried: better than sending an email twice.)
        with self.conn_factory() as conn:
            user = users.get_or_create_user(conn, msg.sender, msg.sender_name)
            if not whatsapp_inbound.claim_message(conn, msg.message_id, user["id"]):
                return "duplicate"

        self.sender.mark_read(msg.message_id)

        if msg.kind == "unsupported":
            self._send(msg.sender, UNSUPPORTED_REPLY)
            return "unsupported"

        # 2) Decide the answer (echo now, router in phase 5).
        try:
            answer = self.responder(user, msg)
        except Exception:
            log.exception("responder failed for message %s", msg.message_id)
            self._send(msg.sender, ERROR_REPLY)
            return "error"

        # 3) Short-term memory: what the user said and what we answered.
        with self.conn_factory() as conn:
            conversations.add_message(conn, user["id"], "user", msg.text)
            if answer:
                conversations.add_message(conn, user["id"], "assistant", answer)

        if answer:
            self._send(msg.sender, answer)
            return "answered"
        return "no_answer"

    def _send(self, to: str, text: str) -> None:
        try:
            buttons = getattr(text, "buttons", None)    # a question of the confirmation gate (phase 6)
            if buttons:
                self.sender.send_buttons(to, text, buttons)
            else:
                self.sender.send_text(to, text)
        except Exception as exc:     # never crash the worker thread
            log.error("could not send WhatsApp message: %s", exc)
