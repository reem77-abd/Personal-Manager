"""
Turns Meta's webhook JSON into simple Python objects.

A webhook body looks like this (shortened):

    {"object": "whatsapp_business_account",
     "entry": [{"changes": [{"field": "messages", "value": {
         "metadata": {"phone_number_id": "1234..."},
         "contacts": [{"profile": {"name": "Niama"}, "wa_id": "2126..."}],
         "messages": [{"from": "2126...", "id": "wamid.X", "timestamp": "1734460000",
                       "type": "text", "text": {"body": "hello"}}],
         "statuses": [...]     # delivery receipts of messages WE sent
     }}]}]}

Only this file knows that shape. The rest of the app uses IncomingMessage,
so switching to another WhatsApp provider later only changes this file and
client.py.
"""
from dataclasses import dataclass
from datetime import datetime, timezone

# WhatsApp itself refuses longer texts; anything bigger is not a real user message.
MAX_TEXT_LENGTH = 4096


@dataclass(frozen=True)
class IncomingMessage:
    message_id: str            # "wamid...." unique id, used to ignore duplicates
    sender: str                # wa_id: digits only, e.g. "212612345678"
    sender_name: str | None    # WhatsApp profile name (chosen by the sender: untrusted)
    kind: str                  # "text", "button" or "unsupported"
    text: str                  # what the user wrote (or the button title); "" if unsupported
    original_type: str         # Meta's type: text, interactive, image, audio, ...
    sent_at: datetime          # when the user sent it (UTC)
    button_id: str | None = None   # id of the button the user tapped (phase 6 yes/no)
    reply_to_id: str | None = None # message the user replied to (swipe-reply)
    forwarded: bool = False        # WhatsApp "Forwarded" label


@dataclass(frozen=True)
class DeliveryStatus:
    message_id: str            # id of a message WE sent
    recipient: str
    status: str                # sent, delivered, read, failed
    error_code: int | None = None
    error_title: str | None = None


def parse_webhook(payload: dict, phone_number_id: str | None = None
                  ) -> tuple[list[IncomingMessage], list[DeliveryStatus]]:
    """
    Returns (messages, statuses). Never raises on a strange payload: unknown
    parts are skipped. If phone_number_id is given, changes for another
    phone number of the same Meta account are ignored.
    """
    messages: list[IncomingMessage] = []
    statuses: list[DeliveryStatus] = []
    if not isinstance(payload, dict) or payload.get("object") != "whatsapp_business_account":
        return messages, statuses

    for entry in _list(payload.get("entry")):
        for change in _list(_dict(entry).get("changes")):
            change = _dict(change)
            if change.get("field") != "messages":
                continue
            value = _dict(change.get("value"))
            if phone_number_id and str(_dict(value.get("metadata")).get("phone_number_id")) != str(phone_number_id):
                continue
            names = {
                str(c.get("wa_id")): _dict(c.get("profile")).get("name")
                for c in map(_dict, _list(value.get("contacts")))
            }
            for raw in _list(value.get("messages")):
                msg = _parse_message(_dict(raw), names)
                if msg:
                    messages.append(msg)
            for raw in _list(value.get("statuses")):
                st = _parse_status(_dict(raw))
                if st:
                    statuses.append(st)
    return messages, statuses


def _parse_message(raw: dict, names: dict) -> IncomingMessage | None:
    message_id, sender = raw.get("id"), raw.get("from")
    if not message_id or not sender:
        return None
    sender = str(sender)
    mtype = str(raw.get("type", "unknown"))
    if mtype in ("reaction", "system", "ephemeral"):
        return None          # emoji reactions etc.: nothing to answer
    kind, text, button_id = "unsupported", "", None

    if mtype == "text":
        kind, text = "text", _dict(raw.get("text")).get("body") or ""
    elif mtype == "interactive":           # tap on a reply button / list row we sent
        inter = _dict(raw.get("interactive"))
        reply = _dict(inter.get("button_reply") or inter.get("list_reply"))
        if reply:
            kind, text, button_id = "button", reply.get("title") or "", reply.get("id")
    elif mtype == "button":                # tap on a quick-reply button of a template
        btn = _dict(raw.get("button"))
        kind, text, button_id = "button", btn.get("text") or "", btn.get("payload")

    context = _dict(raw.get("context"))
    return IncomingMessage(
        message_id=str(message_id),
        sender=sender,
        sender_name=names.get(sender),
        kind=kind,
        text=str(text)[:MAX_TEXT_LENGTH],
        original_type=mtype,
        sent_at=_timestamp(raw.get("timestamp")),
        button_id=str(button_id) if button_id else None,
        reply_to_id=context.get("id"),
        forwarded=bool(context.get("forwarded") or context.get("frequently_forwarded")),
    )


def _parse_status(raw: dict) -> DeliveryStatus | None:
    if not raw.get("id"):
        return None
    errors = _list(raw.get("errors"))
    first = _dict(errors[0]) if errors else {}
    code = first.get("code")
    return DeliveryStatus(
        message_id=str(raw["id"]),
        recipient=str(raw.get("recipient_id", "")),
        status=str(raw.get("status", "")),
        error_code=int(code) if isinstance(code, (int, str)) and str(code).isdigit() else None,
        error_title=first.get("title"),
    )


def _timestamp(value) -> datetime:
    try:
        return datetime.fromtimestamp(int(value), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError, OSError):
        return datetime.now(timezone.utc)


def _list(value) -> list:
    return value if isinstance(value, list) else []


def _dict(value) -> dict:
    return value if isinstance(value, dict) else {}
