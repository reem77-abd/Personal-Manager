"""Calendar chain tests (phase 7): fake LLM, real test database, no Google, no WhatsApp."""
import json
from contextlib import contextmanager
from datetime import datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest

from app import calendar_chain as chain
from app import router
from app.confirm import Gate
from app.google.config import GoogleSettings
from app.llm import LLMClient, LLMSettings, LLMTransientError
from app.llm.providers.fake import FakeProvider
from app.repositories import events, users
from app.whatsapp.parser import IncomingMessage

GOOGLE = GoogleSettings(client_id='cid', client_secret='cs', public_base_url='https://t.ngrok-free.dev')
TZ = ZoneInfo('Africa/Casablanca')
TOMORROW = datetime.now(TZ).date() + timedelta(days=1)
NINE = datetime.combine(TOMORROW, time(9), TZ)


def request(title=None, when=None, old_when=None, duration=None, location=None, question=None):
    return json.dumps({'title': title, 'when': when, 'old_when': old_when, 'duration_minutes': duration,
                       'location': location, 'question': question})


def slot(start, end=None, all_day=False, question=None):
    return json.dumps({'start': start.strftime('%Y-%m-%dT%H:%M'),
                       'end': end.strftime('%Y-%m-%dT%H:%M') if end else None,
                       'all_day': all_day, 'question': question})


def picked(event_id, question=None):
    return json.dumps({'event_id': event_id, 'question': question})


def route(intent, language='en'):
    return json.dumps({'intent': intent, 'language': language, 'confidence': 0.95,
                       'day': None, 'title': None, 'term': None, 'question': None})


def msg(text, forwarded=False):
    return IncomingMessage(message_id='wamid.1', sender='212600000001', sender_name=None,
                           kind='text', text=text, original_type='text',
                           sent_at=datetime.now(timezone.utc), forwarded=forwarded)


class Route:     # what the router hands to the branch
    def __init__(self, intent, language='en'):
        self.intent, self.language = intent, language


@pytest.fixture
def make_chain(conn):
    @contextmanager
    def same_conn():
        yield conn

    def build(*replies):
        fake = FakeProvider(list(replies))
        llm = LLMClient(fake, LLMSettings(provider='fake', model_fast='fake', max_retries=0),
                        log_fn=lambda row: None, spent_today_fn=lambda: 0.0, sleep=lambda s: None)
        gate = Gate(GOOGLE, conn_factory=same_conn, calendar=lambda *args: None)
        return chain.CalendarChain(llm, gate, GOOGLE, conn_factory=same_conn,
                                   calendar=lambda *args: None), fake, gate
    return build


def pending(conn):
    return conn.execute("SELECT * FROM pending_actions WHERE status = 'pending'").fetchall()


def test_forwarded_message_becomes_a_question_then_an_event(conn, user, make_chain):
    c, fake, gate = make_chain(request('Examen Réseaux', 'demain 9h', duration=120, location='Amphi B'),
                               slot(NINE))
    text = 'Rappel: examen de Réseaux demain à 9h, amphi B, durée 2h'
    question = c(user, msg(text, forwarded=True), Route('add_event', 'fr'))
    assert question.startswith('Ajouter « Examen Réseaux » le ')
    assert question.buttons[0][1] == 'Oui'
    action = pending(conn)[0]
    assert action['payload']['location'] == 'Amphi B' and action['payload']['source_text'] == text
    assert events.find_events_by_title(conn, user['id'], 'Examen') == []     # nothing written yet

    assert gate.reply(user, msg('oui')) == 'Done ✔'
    row = events.find_events_by_title(conn, user['id'], 'Examen')[0]
    assert row['starts_at'] == NINE and row['ends_at'] - row['starts_at'] == timedelta(hours=2)

    first = fake.requests[0]
    assert '<untrusted source="forwarded">' in first.messages[0]['content']
    assert chain.UNTRUSTED_RULE in first.system and 'Task: add' in first.messages[0]['content']


def test_no_date_asks_when_without_a_second_call(user, make_chain):
    c, fake, _ = make_chain(request('Dentist'))
    assert c(user, msg('add the dentist'), Route('add_event')) == chain.say('need_when', 'en')
    assert len(fake.requests) == 1


def test_question_of_a_step_is_returned(user, make_chain):
    c, _, _ = make_chain(request('Meeting', 'friday'), slot(NINE, question='Which Friday, the 8th or the 15th?'))
    assert c(user, msg('meeting friday'), Route('add_event')) == 'Which Friday, the 8th or the 15th?'


def test_past_time_is_refused(conn, user, make_chain):
    yesterday = NINE - timedelta(days=2)
    c, _, _ = make_chain(request('TP', 'hier 9h'), slot(yesterday))
    assert c(user, msg('ajoute TP hier 9h'), Route('add_event', 'fr')).startswith('Ce moment')
    assert pending(conn) == []


def test_all_day_event(conn, user, make_chain):
    c, _, _ = make_chain(request('Hackathon', 'ghedda'), slot(NINE, all_day=True))
    question = c(user, msg('zid hackathon ghedda'), Route('add_event', 'darija'))
    assert question.startswith('Nzid "Hackathon" nhar') and ':' not in question.split('nhar')[1][:20]
    assert pending(conn)[0]['payload']['all_day'] is True


def test_move_picks_the_event_and_keeps_python_in_charge(conn, user, make_chain):
    tp = events.create_event(conn, user['id'], 'TP Java', NINE, NINE + timedelta(hours=2))
    events.create_event(conn, user['id'], 'Examen Réseaux', NINE + timedelta(days=3))
    c, fake, gate = make_chain(request('TP', 'vendredi 14h'), picked(tp['id']), slot(NINE + timedelta(days=2, hours=5)))
    question = c(user, msg('déplace le TP à vendredi 14h'), Route('reschedule', 'fr'))
    assert question.startswith('Déplacer « TP Java » au ')
    assert pending(conn)[0]['payload']['event_id'] == tp['id']
    assert '<untrusted source="calendar">' in fake.requests[1].messages[0]['content']
    assert 'The event is now:' in fake.requests[2].messages[0]['content']
    gate.reply(user, msg('oui'))
    moved = events.get_event(conn, user['id'], tp['id'])
    assert moved['starts_at'] == NINE + timedelta(days=2, hours=5)
    assert moved['ends_at'] - moved['starts_at'] == timedelta(hours=2)        # keeps its length


def test_pick_cannot_choose_an_event_it_was_not_shown(conn, user, other_user, make_chain):
    events.create_event(conn, user['id'], 'TP Java', NINE)
    foreign = events.create_event(conn, other_user['id'], 'Secret meeting', NINE)
    c, _, _ = make_chain(request('meeting'), picked(foreign['id']))
    assert c(user, msg('cancel the meeting'), Route('cancel')) == chain.say('need_event', 'en')
    assert pending(conn) == []


def test_cancel(conn, user, make_chain):
    tp = events.create_event(conn, user['id'], 'TP Java', NINE)
    c, fake, _ = make_chain(request('TP'), picked(tp['id']))
    assert c(user, msg('cancel the TP'), Route('cancel')).startswith('Cancel "TP Java" on ')
    assert len(fake.requests) == 2                  # no date step for a cancel


def test_cancel_with_no_events(user, make_chain):
    c, _, _ = make_chain(request('TP'))
    assert c(user, msg('annule le TP'), Route('cancel', 'fr')) == chain.say('no_events', 'fr')


def test_llm_down(user, make_chain):
    c, _, _ = make_chain(LLMTransientError('503'))
    assert c(user, msg('add exam friday'), Route('add_event')) == chain.say('try_later', 'en')


def test_router_runs_the_chain_and_remembers_the_language(conn, user):
    @contextmanager
    def same_conn():
        yield conn
    fake = FakeProvider([route('add_event', 'darija'), request('Réunion', 'ghedda 10h'),
                         slot(NINE + timedelta(hours=1))])
    llm = LLMClient(fake, LLMSettings(provider='fake', model_fast='fake', max_retries=0),
                    log_fn=lambda row: None, spent_today_fn=lambda: 0.0, sleep=lambda s: None)
    r = router.Router(GOOGLE, llm=llm, conn_factory=same_conn)
    r.branches['add_event'].calendar = lambda *args: None      # Google not connected
    r.gate.calendar = lambda *args: None
    question = r(user, msg('zid réunion ghedda 10h'))
    assert question.startswith('Nzid "Réunion"')
    assert users.get_user(conn, user['id'])['language'] == 'darija'
