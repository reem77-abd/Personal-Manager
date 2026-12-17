"""
Sends WhatsApp messages through Meta's Cloud API (plain HTTPS + JSON).

    from app.whatsapp.client import WhatsAppClient
    wa = WhatsAppClient(load_settings())
    wa.send_text("212612345678", "Hello!")

Rules worth knowing:
  * Free-form text can only be sent within 24 hours of the user's last
    message to us ("customer service window"). Outside it Meta answers with
    error 131047 and you need an approved *template* (phase 8, morning brief).
  * One text message is at most 4096 characters, so longer answers are split.
  * Temporary tokens from the "API Setup" page expire after 24 hours
    (error 190). A System User token does not expire.
"""
import logging
import random
import time

import requests

from app.whatsapp.config import WhatsAppSettings

log = logging.getLogger(__name__)

MAX_BODY = 4096
RETRY_STATUS = {429, 500, 502, 503, 504}

# Meta error codes we explain in plain words (logs + exceptions)
KNOWN_ERRORS = {
    190: "access token expired or invalid: create a new one in Meta > WhatsApp > API Setup",
    131030: "recipient is not in the allowed list of the test number (Meta > API Setup > 'To')",
    131047: "more than 24 hours since the user's last message: a template is needed",
    131026: "message undeliverable (number not on WhatsApp, or old WhatsApp version)",
    100: "invalid parameter (check META_PHONE_NUMBER_ID and the 'to' number)",
    130429: "Meta rate limit reached, slow down",
    131056: "too many messages to the same user in a short time",
}


class WhatsAppError(Exception):
    """Sending failed. .code is Meta's error code when there is one."""

    def __init__(self, message: str, code: int | None = None, http_status: int | None = None):
        super().__init__(message)
        self.code = code
        self.http_status = http_status


def split_text(text: str, limit: int = MAX_BODY) -> list[str]:
    """Split a long answer into WhatsApp-sized parts, preferring line breaks, then spaces."""
    text = text.strip()
    parts = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut < limit // 2:
            cut = text.rfind(" ", 0, limit)
        if cut < limit // 2:
            cut = limit
        parts.append(text[:cut].rstrip())
        text = text[cut:].lstrip()
    if text:
        parts.append(text)
    return parts


class WhatsAppClient:
    def __init__(self, settings: WhatsAppSettings, session: requests.Session | None = None,
                 sleep=time.sleep):
        self.settings = settings
        self.session = session or requests.Session()
        self.sleep = sleep    # replaced in tests so they do not really wait

    # ---- public API -----------------------------------------------------

    def send_text(self, to: str, text: str) -> list[str]:
        """Send a text (split if needed). Returns the ids of the sent messages."""
        ids = []
        for part in split_text(text):
            data = self._post_message({
                "messaging_product": "whatsapp",
                "recipient_type": "individual",
                "to": to,
                "type": "text",
                # preview_url False: never let a link in an answer fetch a web preview
                "text": {"body": part, "preview_url": False},
            })
            ids.extend(m.get("id") for m in data.get("messages", []) if m.get("id"))
        return ids

    def send_buttons(self, to: str, text: str, buttons: list[tuple[str, str]]) -> list[str]:
        """
        Message with up to 3 reply buttons, e.g. [("yes", "Yes"), ("no", "No")].
        Used by the confirmation gate later (phase 6). Titles max 20 characters.
        """
        if not 1 <= len(buttons) <= 3:
            raise ValueError("WhatsApp allows 1 to 3 reply buttons")
        data = self._post_message({
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": text[:1024]},
                "action": {"buttons": [
                    {"type": "reply", "reply": {"id": bid[:256], "title": title[:20]}}
                    for bid, title in buttons
                ]},
            },
        })
        return [m.get("id") for m in data.get("messages", []) if m.get("id")]

    def mark_read(self, message_id: str, typing: bool = True) -> None:
        """Blue ticks + "typing..." bubble while we prepare the answer. Best effort."""
        body = {"messaging_product": "whatsapp", "status": "read", "message_id": message_id}
        if typing:
            body["typing_indicator"] = {"type": "text"}
        try:
            self._post_message(body, retries=0)
        except WhatsAppError as exc:
            log.info("mark_read failed (ignored): %s", exc)

    def check_connection(self) -> dict:
        """Reads the phone number's info: proves the token and phone number id work."""
        url = f"{self.settings.base_url}/{self.settings.phone_number_id}"
        resp = self._request("GET", url, params={
            "fields": "display_phone_number,verified_name,quality_rating"})
        return resp

    # ---- internals ------------------------------------------------------

    def _post_message(self, body: dict, retries: int | None = None) -> dict:
        url = f"{self.settings.base_url}/{self.settings.phone_number_id}/messages"
        return self._request("POST", url, json=body, retries=retries)

    def _request(self, method: str, url: str, retries: int | None = None, **kwargs) -> dict:
        retries = self.settings.max_retries if retries is None else retries
        headers = {"Authorization": f"Bearer {self.settings.access_token}"}
        for attempt in range(retries + 1):
            try:
                resp = self.session.request(method, url, headers=headers,
                                            timeout=self.settings.timeout_seconds, **kwargs)
            except requests.RequestException as exc:
                if attempt < retries:
                    self._wait(attempt)
                    continue
                raise WhatsAppError(f"network error: {type(exc).__name__}") from None

            if resp.status_code < 400:
                try:
                    return resp.json()
                except ValueError:
                    return {}
            if resp.status_code in RETRY_STATUS and attempt < retries:
                self._wait(attempt)
                continue
            raise self._error_from(resp)
        raise WhatsAppError("unreachable")   # pragma: no cover

    def _wait(self, attempt: int) -> None:
        self.sleep(min(8.0, 0.5 * 2 ** attempt) + random.uniform(0, 0.3))

    @staticmethod
    def _error_from(resp) -> WhatsAppError:
        try:
            err = resp.json().get("error", {})
        except ValueError:
            err = {}
        code = err.get("code")
        hint = KNOWN_ERRORS.get(code) or err.get("message") or "unknown error"
        # The token is never part of the message, so this is safe to log.
        return WhatsAppError(f"Meta API error {code} (HTTP {resp.status_code}): {hint}",
                             code=code, http_status=resp.status_code)
