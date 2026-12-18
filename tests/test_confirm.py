"""Confirmation gate tests (phase 6): real test database, no Google, no WhatsApp."""
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from app import confirm
from app.google.config import GoogleSettings
from app.google.errors import ReconnectNeeded
from app.repositories import events
from app.whatsapp import WhatsAppSettings
from app.whatsapp.handler import MessageHandler
from app.whatsapp.parser import IncomingMessage

GOOGLE = GoogleSettings(client_id='cid', client_secret='cs', public_base_url='https://t.ngrok-free.dev')
START = datetime(2027, 1, 14, 9, 0, tzinfo=timezone.utc)
EXAM = {'title': 'Examen Réseaux', 'starts_at': START, 'ends_at': START + timedelta(hours=2)}


def msg(text, button_id=None):
    return IncomingMessage(message_id='wamid.1', sender='212600000001', sender_name=None,
                           kind='button' if button_id else 'text', text=text,
                           original_type='interactive' if button_id else 'text',
                           sent_at=datetime.now(timezone.utc), button_id=button_id)


@pytest.fixture
def gate(conn):
    """Gate on the test connection (rolled back after the test), Google not connected."""
    @contextmanager
    def same_conn():
        yield conn
    return confirm.Gate(GOOGLE, conn_factory=same_conn, calendar=lambda *args: None)


def status(conn, action_id):
    return conn.execute('SELECT status FROM pending_actions WHERE id = %s', (action_id,)).fetchone()['status']


def action_id(question):
    return int(question.buttons[0][0].split(':')[1])


def test_ask_saves_pending_and_writes_nothing(conn, user, gate):
    question = gate.ask(user, 'create_event', EXAM)
    assert question == 'Add "Examen Réseaux" on Thu 14/01/2027 09:00 to your calendar?'
    assert [title for _, title in question.buttons] == ['Yes', 'No']
    assert status(conn, action_id(question)) == 'pending'
    assert events.find_events_by_title(conn, user['id'], 'Examen') == []


def test_question_in_user_language(conn, user, gate):
    question = gate.ask({**user, 'language': 'darija', 'timezone': 'Europe/Paris'}, 'create_event', EXAM)
    assert question.startswith('Nzid "Examen Réseaux" nhar lkhmis 14/01/2027 10:00')   # Paris = UTC+1 in winter
    assert question.buttons[0][1] == 'Iyeh'


def test_bad_payload_is_refused_before_asking(user, gate):
    with pytest.raises(ValidationError):
        gate.ask(user, 'create_event', {**EXAM, 'send_email_to': 'x@evil.com'})     # unknown field
    with pytest.raises(ValidationError):
        gate.ask(user, 'create_event', {**EXAM, 'starts_at': '2027-01-14T09:00'})   # no timezone


def test_typed_yes_executes_once(conn, user, gate):
    question = gate.ask(user, 'create_event', EXAM)
    assert gate.reply(user, msg('Oui !')) == confirm.say('done', 'en')
    assert status(conn, action_id(question)) == 'executed'
    assert len(events.find_events_by_title(conn, user['id'], 'Examen')) == 1
    assert gate.reply(user, msg('yes')) is None          # nothing waiting any more: router answers


def test_button_tapped_twice_executes_once(conn, user, gate):
    question = gate.ask(user, 'create_event', EXAM)
    yes = question.buttons[0][0]
    assert gate.reply(user, msg('Yes', yes)) == confirm.say('done', 'en')
    assert gate.reply(user, msg('Yes', yes)) == confirm.say('expired', 'en')
    assert len(events.find_events_by_title(conn, user['id'], 'Examen')) == 1


def test_no_cancels(conn, user, gate):
    question = gate.ask(user, 'create_event', EXAM)
    assert gate.reply(user, msg('la')) == confirm.say('cancelled', 'en')
    assert status(conn, action_id(question)) == 'cancelled'
    assert events.find_events_by_title(conn, user['id'], 'Examen') == []


def test_new_message_drops_the_open_question(conn, user, gate):
    question = gate.ask(user, 'create_event', EXAM)
    assert gate.reply(user, msg('what do I have tomorrow?')) is None      # goes on to the router
    assert status(conn, action_id(question)) == 'cancelled'
    assert gate.reply(user, msg('ok')) is None                           # a late "ok" does nothing


def test_expired_question(conn, user, gate):
    question = gate.ask(user, 'create_event', EXAM)
    conn.execute("UPDATE pending_actions SET expires_at = now() - interval '1 minute'")
    assert gate.reply(user, msg('Yes', question.buttons[0][0])) == confirm.say('expired', 'en')
    assert events.find_events_by_title(conn, user['id'], 'Examen') == []


def test_button_of_another_user_does_nothing(conn, user, other_user, gate):
    question = gate.ask(other_user, 'create_event', EXAM)
    assert gate.reply(user, msg('Yes', question.buttons[0][0])) == confirm.say('expired', 'en')
    assert status(conn, action_id(question)) == 'pending'


def test_move_and_cancel_event(conn, user, gate):
    event = events.create_event(conn, user['id'], 'TP Java', START, START + timedelta(hours=1))
    gate.ask(user, 'move_event', {'event_id': event['id'], 'title': 'TP Java',
                                  'starts_at': START + timedelta(days=1)})
    gate.reply(user, msg('yes'))
    moved = events.get_event(conn, user['id'], event['id'])
    assert moved['ends_at'] - moved['starts_at'] == timedelta(hours=1)    # keeps its length
    gate.ask(user, 'cancel_event', {'event_id': event['id'], 'title': 'TP Java', 'starts_at': START})
    gate.reply(user, msg('yes'))
    assert events.get_event(conn, user['id'], event['id'])['status'] == 'cancelled'


def test_failure_is_recorded(conn, user, gate):
    def expired_google(*args):
        raise ReconnectNeeded('refresh token revoked')
    gate.calendar = expired_google
    question = gate.ask(user, 'create_event', EXAM)
    assert gate.reply(user, msg('yes')) == confirm.say('reconnect', 'en')
    assert status(conn, action_id(question)) == 'failed'


def test_handler_sends_buttons_for_a_question():
    class Sender:
        def __init__(self):
            self.calls = []
        def send_text(self, to, text):
            self.calls.append(('text', text))
        def send_buttons(self, to, text, buttons):
            self.calls.append(('buttons', text, buttons))
    sender = Sender()
    handler = MessageHandler(WhatsAppSettings(access_token='t', phone_number_id='1', app_secret='s',
                                               verify_token='v'), sender)
    handler._send('212600000001', confirm.Confirm('Add "TP"?', 7, 'fr'))
    handler._send('212600000001', 'hello')
    assert sender.calls == [('buttons', 'Add "TP"?', [('yes:7', 'Oui'), ('no:7', 'Non')]),
                            ('text', 'hello')]
