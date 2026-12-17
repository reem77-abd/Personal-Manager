"""
Tests for the WhatsApp gateway (phase 3). No network: Meta is faked.
Run with:   pytest -v tests/test_whatsapp.py
The handler tests use the test database (TEST_DATABASE_URL).
"""
import json
from concurrent.futures import Future
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest

from app.repositories import conversations, users
from app.whatsapp import (MessageHandler, WhatsAppClient, WhatsAppError,
                          WhatsAppSettings, normalize_phone, parse_webhook)
from app.whatsapp.client import split_text
from app.whatsapp.handler import UNSUPPORTED_REPLY, RateLimiter
from app.whatsapp.parser import IncomingMessage
from app.whatsapp.signature import compute_signature, is_valid_signature

PHONE_ID = "111222333"
SECRET = "test-app-secret"
NIAMA = "212600000099"


def settings(**overrides) -> WhatsAppSettings:
    values = dict(access_token="TOKEN", phone_number_id=PHONE_ID, app_secret=SECRET,
                  verify_token="my-verify-token")
    values.update(overrides)
    return WhatsAppSettings(**values)


def webhook(messages=None, statuses=None, phone_id=PHONE_ID, name="Niama") -> dict:
    value = {"messaging_product": "whatsapp",
             "metadata": {"display_phone_number": "15550001111", "phone_number_id": phone_id},
             "contacts": [{"profile": {"name": name}, "wa_id": NIAMA}]}
    if messages is not None:
        value["messages"] = messages
    if statuses is not None:
        value["statuses"] = statuses
    return {"object": "whatsapp_business_account",
            "entry": [{"id": "WABA", "changes": [{"field": "messages", "value": value}]}]}


def text_msg(body="hello", msg_id="wamid.1", ts=None, **extra) -> dict:
    ts = ts or int(datetime.now(timezone.utc).timestamp())
    return {"from": NIAMA, "id": msg_id, "timestamp": str(ts), "type": "text",
            "text": {"body": body}, **extra}


# ---- config / signature -------------------------------------------------

def test_normalize_phone():
    assert normalize_phone("+212 6-00 00 00 99") == NIAMA


def test_load_settings_reads_allowed_phones(monkeypatch):
    from app.whatsapp.config import load_settings
    for k, v in {"META_ACCESS_TOKEN": "t", "META_PHONE_NUMBER_ID": "1", "META_APP_SECRET": "s",
                 "META_VERIFY_TOKEN": "v", "ALLOWED_PHONES": "+212600000099, 212 611 111111,"}.items():
        monkeypatch.setenv(k, v)
    s = load_settings()
    assert s.allowed_phones == {"212600000099", "212611111111"}
    assert s.base_url.startswith("https://graph.facebook.com/v")


def test_load_settings_names_missing_variables(monkeypatch):
    from app.whatsapp.config import load_settings
    monkeypatch.setenv("META_APP_SECRET", "")
    with pytest.raises(RuntimeError, match="META_APP_SECRET"):
        load_settings()


def test_signature_valid_and_invalid():
    body = b'{"a": 1}'
    good = compute_signature(SECRET, body)
    assert is_valid_signature(SECRET, body, good)
    assert not is_valid_signature(SECRET, body + b" ", good)          # body changed
    assert not is_valid_signature("other-secret", body, good)         # wrong secret
    assert not is_valid_signature(SECRET, body, None)                 # no header
    assert not is_valid_signature("", body, compute_signature("", body))  # no secret configured


# ---- parser ---------------------------------------------------------------

def test_parse_text_message():
    msgs, statuses = parse_webhook(webhook([text_msg("Salam")]), PHONE_ID)
    assert statuses == []
    [m] = msgs
    assert (m.kind, m.text, m.sender, m.sender_name, m.message_id) == \
        ("text", "Salam", NIAMA, "Niama", "wamid.1")
    assert m.sent_at.tzinfo is not None


def test_parse_forwarded_and_reply_context():
    raw = text_msg(context={"forwarded": True, "id": "wamid.OLD"})
    [m] = parse_webhook(webhook([raw]), PHONE_ID)[0]
    assert m.forwarded and m.reply_to_id == "wamid.OLD"


def test_parse_button_reply():
    raw = {"from": NIAMA, "id": "wamid.2", "timestamp": "1734460000", "type": "interactive",
           "interactive": {"type": "button_reply", "button_reply": {"id": "confirm:42", "title": "Yes"}}}
    [m] = parse_webhook(webhook([raw]), PHONE_ID)[0]
    assert (m.kind, m.text, m.button_id) == ("button", "Yes", "confirm:42")


def test_parse_image_is_unsupported_and_reaction_is_skipped():
    image = {"from": NIAMA, "id": "wamid.3", "timestamp": "1734460000", "type": "image",
             "image": {"id": "media1", "mime_type": "image/jpeg"}}
    reaction = {"from": NIAMA, "id": "wamid.4", "timestamp": "1734460000", "type": "reaction",
                "reaction": {"message_id": "wamid.1", "emoji": "👍"}}
    msgs, _ = parse_webhook(webhook([image, reaction]), PHONE_ID)
    assert [(m.kind, m.original_type) for m in msgs] == [("unsupported", "image")]


def test_parse_failed_status():
    st = {"id": "wamid.OUT", "status": "failed", "recipient_id": NIAMA, "timestamp": "1",
          "errors": [{"code": 131047, "title": "Re-engagement message"}]}
    msgs, [s] = parse_webhook(webhook(statuses=[st]), PHONE_ID)
    assert msgs == [] and (s.status, s.error_code) == ("failed", 131047)


def test_parse_ignores_other_phone_number_and_garbage():
    assert parse_webhook(webhook([text_msg()], phone_id="999"), PHONE_ID) == ([], [])
    assert parse_webhook({"object": "page"}) == ([], [])
    assert parse_webhook({"object": "whatsapp_business_account", "entry": "x"}) == ([], [])
    assert parse_webhook([1, 2]) == ([], [])


def test_parse_truncates_huge_text():
    [m] = parse_webhook(webhook([text_msg("a" * 10000)]), PHONE_ID)[0]
    assert len(m.text) == 4096


# ---- client (fake HTTP) ---------------------------------------------------

class FakeResponse:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def ok(msg_id="wamid.OUT"):
    return FakeResponse(200, {"messages": [{"id": msg_id}]})


def test_send_text_builds_the_right_request():
    session = FakeSession([ok()])
    client = WhatsAppClient(settings(), session=session, sleep=lambda s: None)
    assert client.send_text(NIAMA, "Hi") == ["wamid.OUT"]
    method, url, kw = session.calls[0]
    assert method == "POST" and url.endswith(f"/{PHONE_ID}/messages")
    assert kw["headers"]["Authorization"] == "Bearer TOKEN"
    assert kw["json"]["to"] == NIAMA and kw["json"]["text"] == {"body": "Hi", "preview_url": False}


def test_send_text_retries_on_429_then_succeeds():
    import requests
    session = FakeSession([FakeResponse(429, {}), requests.ConnectionError(), ok()])
    waits = []
    client = WhatsAppClient(settings(max_retries=2), session=session, sleep=waits.append)
    assert client.send_text(NIAMA, "Hi") == ["wamid.OUT"]
    assert len(waits) == 2


def test_send_text_explains_expired_token_without_retry():
    session = FakeSession([FakeResponse(401, {"error": {"code": 190, "message": "expired"}})])
    client = WhatsAppClient(settings(), session=session, sleep=lambda s: None)
    with pytest.raises(WhatsAppError, match="token expired") as info:
        client.send_text(NIAMA, "Hi")
    assert info.value.code == 190 and len(session.calls) == 1
    assert "TOKEN" not in str(info.value)


def test_split_text_long_answer():
    parts = split_text(("word " * 2000).strip(), limit=100)
    assert all(len(p) <= 100 for p in parts)
    assert " ".join(parts) == ("word " * 2000).strip()
    assert split_text("short") == ["short"]


def test_send_buttons_limits():
    session = FakeSession([ok()])
    client = WhatsAppClient(settings(), session=session, sleep=lambda s: None)
    client.send_buttons(NIAMA, "Add 'Exam' Friday 10:00?", [("yes", "Yes"), ("no", "No")])
    body = session.calls[0][2]["json"]
    assert body["type"] == "interactive" and len(body["interactive"]["action"]["buttons"]) == 2
    with pytest.raises(ValueError):
        client.send_buttons(NIAMA, "?", [("a", "A")] * 4)


def test_mark_read_never_raises():
    session = FakeSession([FakeResponse(400, {"error": {"code": 100}})])
    WhatsAppClient(settings(), session=session).mark_read("wamid.1")   # no exception


# ---- rate limiter -----------------------------------------------------------

def test_rate_limiter():
    now = [0.0]
    rl = RateLimiter(limit=2, window=60, clock=lambda: now[0])
    assert rl.allow("a") and rl.allow("a") and not rl.allow("a")
    assert rl.allow("b")
    now[0] = 61
    assert rl.allow("a")


# ---- handler (uses the test database) ---------------------------------------

class FakeSender:
    def __init__(self, fail=False):
        self.sent, self.read, self.fail = [], [], fail

    def send_text(self, to, text):
        if self.fail:
            raise WhatsAppError("boom")
        self.sent.append((to, text))
        return ["wamid.OUT"]

    def mark_read(self, message_id, typing=True):
        self.read.append(message_id)


def make_handler(conn, **kw):
    @contextmanager
    def same_conn():          # reuse the test connection (rolled back after the test)
        yield conn
    sender = FakeSender(kw.pop("fail", False))
    responder = kw.pop("responder", None)
    extra = {"responder": responder} if responder else {}
    return MessageHandler(settings(**kw), sender, conn_factory=same_conn, **extra), sender


def incoming(text="hello", msg_id="wamid.A", kind="text", age=timedelta(0)) -> IncomingMessage:
    return IncomingMessage(message_id=msg_id, sender=NIAMA, sender_name="Niama", kind=kind,
                           text=text, original_type="text" if kind == "text" else "image",
                           sent_at=datetime.now(timezone.utc) - age)


def test_echo_creates_user_saves_conversation_and_replies(conn):
    handler, sender = make_handler(conn)
    assert handler.handle(incoming("Salam")) == "answered"
    assert sender.sent == [(NIAMA, "You said: Salam")]
    assert sender.read == ["wamid.A"]
    user = users.get_user_by_phone(conn, NIAMA)
    assert user["name"] == "Niama"
    history = conversations.get_recent_messages(conn, user["id"])
    assert [(r["role"], r["content"]) for r in history] == \
        [("user", "Salam"), ("assistant", "You said: Salam")]


def test_duplicate_webhook_is_answered_once(conn):
    handler, sender = make_handler(conn)
    assert handler.handle(incoming(msg_id="wamid.D")) == "answered"
    assert handler.handle(incoming(msg_id="wamid.D")) == "duplicate"
    assert len(sender.sent) == 1


def test_number_not_in_allowed_list_gets_nothing(conn):
    handler, sender = make_handler(conn, allowed_phones=frozenset({"212699999999"}))
    assert handler.handle(incoming()) == "not_allowed"
    assert sender.sent == [] and users.get_user_by_phone(conn, NIAMA) is None


def test_allowed_number_is_answered(conn):
    handler, sender = make_handler(conn, allowed_phones=frozenset({NIAMA}))
    assert handler.handle(incoming()) == "answered"


def test_old_message_is_skipped(conn):
    handler, sender = make_handler(conn)
    assert handler.handle(incoming(age=timedelta(hours=25))) == "too_old"
    assert sender.sent == []


def test_unsupported_message_gets_polite_answer(conn):
    handler, sender = make_handler(conn)
    assert handler.handle(incoming(kind="unsupported", text="")) == "unsupported"
    assert sender.sent == [(NIAMA, UNSUPPORTED_REPLY)]


def test_rate_limit_in_handler(conn):
    handler, sender = make_handler(conn, max_messages_per_minute=2)
    results = [handler.handle(incoming(msg_id=f"wamid.R{i}")) for i in range(3)]
    assert results == ["answered", "answered", "rate_limited"]


def test_responder_crash_sends_error_message(conn):
    def broken(user, msg):
        raise RuntimeError("bug")
    handler, sender = make_handler(conn, responder=broken)
    assert handler.handle(incoming()) == "error"
    assert "went wrong" in sender.sent[0][1]


def test_send_failure_does_not_crash(conn):
    handler, _ = make_handler(conn, fail=True)
    assert handler.handle(incoming()) == "answered"


# ---- web server (Flask test client) ----------------------------------------

class InlineExecutor:
    """Runs the job immediately, so tests can check the result."""
    def submit(self, fn, *args):
        f = Future()
        try:
            f.set_result(fn(*args))
        except Exception as exc:
            f.set_exception(exc)
        return f


class RecordingHandler:
    def __init__(self):
        self.messages = []

    def handle(self, msg):
        self.messages.append(msg)
        return "answered"


@pytest.fixture
def server():
    from app.server import create_app
    handler = RecordingHandler()
    app = create_app(settings(), handler=handler, executor=InlineExecutor())
    return app.test_client(), handler


def post_signed(client, payload, secret=SECRET):
    body = json.dumps(payload).encode()
    return client.post("/webhook", data=body, content_type="application/json",
                       headers={"X-Hub-Signature-256": compute_signature(secret, body)})


def test_health(server):
    client, _ = server
    assert client.get("/health").get_json() == {"status": "ok"}


def test_webhook_verification(server):
    client, _ = server
    good = client.get("/webhook?hub.mode=subscribe&hub.verify_token=my-verify-token&hub.challenge=12345")
    assert good.status_code == 200 and good.get_data(as_text=True) == "12345"
    bad = client.get("/webhook?hub.mode=subscribe&hub.verify_token=wrong&hub.challenge=12345")
    assert bad.status_code == 403


def test_signed_post_is_accepted_and_handled(server):
    client, handler = server
    resp = post_signed(client, webhook([text_msg("hi")]))
    assert resp.status_code == 200
    assert [m.text for m in handler.messages] == ["hi"]


def test_bad_or_missing_signature_is_refused(server):
    client, handler = server
    assert post_signed(client, webhook([text_msg()]), secret="attacker").status_code == 403
    assert client.post("/webhook", json=webhook([text_msg()])).status_code == 403
    assert handler.messages == []


def test_status_only_webhook_returns_200(server):
    client, handler = server
    st = {"id": "wamid.OUT", "status": "delivered", "recipient_id": NIAMA, "timestamp": "1"}
    assert post_signed(client, webhook(statuses=[st])).status_code == 200
    assert handler.messages == []


def test_signed_but_not_json_is_400(server):
    client, _ = server
    body = b"not json"
    resp = client.post("/webhook", data=body, content_type="application/json",
                       headers={"X-Hub-Signature-256": compute_signature(SECRET, body)})
    assert resp.status_code == 400


def test_too_big_body_is_refused(server):
    client, _ = server
    body = b"x" * (1024 * 1024 + 1)
    resp = client.post("/webhook", data=body, content_type="application/json",
                       headers={"X-Hub-Signature-256": compute_signature(SECRET, body)})
    assert resp.status_code == 413
