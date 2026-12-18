"""Confirmation gate: every write waits for the user's yes; Python executes it only after that."""
import logging
import re
import sys
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field

from app.db import get_conn
from app.google import calendar_sync
from app.google.errors import ReconnectNeeded
from app.repositories import audit_log, pending_actions

log = logging.getLogger(__name__)


# 1. Contracts: what each write needs (checked when asking AND again before executing)
class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid')


class CreateEvent(Contract):
    title: str = Field(min_length=1, max_length=200)
    starts_at: AwareDatetime
    ends_at: AwareDatetime | None = None
    all_day: bool = False
    location: str | None = Field(default=None, max_length=200)
    description: str | None = Field(default=None, max_length=2000)
    source_text: str | None = None       # the forwarded message it came from


class MoveEvent(Contract):
    event_id: int
    title: str                            # shown in the question only
    starts_at: AwareDatetime
    ends_at: AwareDatetime | None = None


class CancelEvent(Contract):
    event_id: int
    title: str
    starts_at: AwareDatetime


ACTIONS = {'create_event': CreateEvent, 'move_event': MoveEvent, 'cancel_event': CancelEvent}
# Later phases add here: reminders, links, tracker rows, emails, Drive.


# 2. Fixed texts. The question is written by Python from the checked payload,
#    never by the LLM, so a text hidden in a forwarded message cannot change what the user sees.
TEXTS = {
    'create_event': {'en': 'Add "{title}" on {when} to your calendar?',
                     'fr': 'Ajouter « {title} » le {when} à ton agenda ?',
                     'darija': 'Nzid "{title}" nhar {when} f calendar dyalek?'},
    'move_event': {'en': 'Move "{title}" to {when}?',
                   'fr': 'Déplacer « {title} » au {when} ?',
                   'darija': 'N7errek "{title}" l {when}?'},
    'cancel_event': {'en': 'Cancel "{title}" on {when}?',
                     'fr': 'Annuler « {title} » le {when} ?',
                     'darija': 'Nlghi "{title}" nhar {when}?'},
    'yes': {'en': 'Yes', 'fr': 'Oui', 'darija': 'Iyeh'},
    'no': {'en': 'No', 'fr': 'Non', 'darija': 'La'},
    'done': {'en': 'Done ✔', 'fr': 'C\'est fait ✔', 'darija': 'Safi, tdar ✔'},
    'cancelled': {'en': 'OK, cancelled. Nothing was changed.',
                  'fr': 'D\'accord, annulé. Rien n\'a été modifié.',
                  'darija': 'Wakha, tlgha. Ma tbeddel walo.'},
    'expired': {'en': 'This request expired or was already answered. Ask me again if needed.',
                'fr': 'Cette demande a expiré ou a déjà reçu une réponse. Redemande-moi si besoin.',
                'darija': 'Had talab sala wla dejà jawebti 3lih. 3awed swelni ila bghiti.'},
    'failed': {'en': 'Sorry, I could not do it. Nothing was saved.',
               'fr': 'Désolé, je n\'ai pas pu le faire. Rien n\'a été enregistré.',
               'darija': 'Smeh liya, ma qdertch ndirha. Ma tsejjel walo.'},
    'reconnect': {'en': 'Your Google connection expired. Send: connect google, then ask me again.',
                  'fr': 'Ta connexion Google a expiré. Envoie : connect google, puis redemande-moi.',
                  'darija': 'Connexion Google dyalek salat. Sift: connect google, w 3awed swelni.'},
}
DAYS = {'en': ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'],
        'fr': ['lun.', 'mar.', 'mer.', 'jeu.', 'ven.', 'sam.', 'dim.'],
        'darija': ['tnin', 'tlat', 'larb3', 'lkhmis', 'jem3a', 'sebt', 'l7ed']}

YES = {'yes', 'y', 'ok', 'okay', 'sure', 'confirm', 'oui', 'ouais', "d'accord", 'dac', 'confirme',
       'iyeh', 'iyah', 'ah', 'eyh', 'wakha', 'wah', 'yeh'}
NO = {'no', 'n', 'cancel', 'stop', 'non', 'annule', 'annuler', 'la', 'lla', 'laa', 'blach', 'balak'}


def say(key, language, **values):
    return TEXTS[key].get(language, TEXTS[key]['en']).format(**values)


def when(dt, language, tz, all_day=False):
    local = dt.astimezone(ZoneInfo(tz))
    day = f"{DAYS.get(language, DAYS['en'])[local.weekday()]} {local:%d/%m/%Y}"
    return day if all_day else f'{day} {local:%H:%M}'


def describe(action_type, data, user):
    lang = user['language']
    return say(action_type, lang, title=data.title,
               when=when(data.starts_at, lang, user['timezone'], getattr(data, 'all_day', False)))


def read_answer(msg):
    """('yes' | 'no', action id or None) if the message answers a question, else (None, None)."""
    if msg.kind == 'button' and msg.button_id:
        found = re.fullmatch(r'(yes|no):(\d+)', msg.button_id)
        if found:
            return found[1], int(found[2])
    word = re.sub(r'[\s!.?]+', ' ', (msg.text or '').lower().replace('’', "'")).strip()
    if word in YES:
        return 'yes', None
    if word in NO:
        return 'no', None
    return None, None


# 3. Execute (Python, only after yes). Returns what to store as the result.
def execute(conn, user, cal, action_type, data):
    if action_type == 'create_event':
        row = calendar_sync.add_event(conn, user, cal, **data.model_dump())
    elif action_type == 'move_event':
        row = calendar_sync.move_event(conn, user, cal, data.event_id, data.starts_at, data.ends_at)
    else:
        row = calendar_sync.cancel_event(conn, user, cal, data.event_id)
    if row is None:
        raise LookupError('event not found')
    return {'event_id': row['id'], 'google_event_id': row['google_event_id']}


# 4. Gate: plugged into the router (reply) and used by the workflows (ask)
class Confirm(str):
    """The question text, with its Yes / No buttons (the WhatsApp handler sends them)."""

    def __new__(cls, text, action_id, language):
        obj = super().__new__(cls, text)
        obj.buttons = [(f'yes:{action_id}', say('yes', language)), (f'no:{action_id}', say('no', language))]
        return obj


class Gate:
    def __init__(self, google_settings, conn_factory=get_conn, calendar=calendar_sync.calendar_for_user):
        self.settings = google_settings
        self.conn_factory = conn_factory
        self.calendar = calendar

    def ask(self, user, action_type, payload):
        """Save the write as pending and return the question. Nothing is written yet."""
        data = ACTIONS[action_type].model_validate(payload)     # wrong payload -> error, no question
        summary = describe(action_type, data, user)
        with self.conn_factory() as conn:
            row = pending_actions.create_pending_action(conn, user['id'], action_type,
                                                        data.model_dump(mode='json'), summary)
            audit_log.log(conn, user['id'], 'assistant', 'action.proposed',
                          {'action_id': row['id'], 'type': action_type})
        return Confirm(summary, row['id'], user['language'])

    def reply(self, user, msg):
        """The answer to a yes / no, or None when the message is not for the gate."""
        answer, action_id = read_answer(msg)
        with self.conn_factory() as conn:
            pending = pending_actions.get_latest_pending(conn, user['id'])
            if answer is None:
                if pending:      # a new request replaces the open question (an old "yes" can't come back)
                    pending_actions.resolve(conn, user['id'], pending['id'], 'cancelled', {'reason': 'new message'})
                return None
        if action_id is None:
            if pending is None:
                return None      # plain "ok" / "no" with nothing waiting: the router answers it
            action_id = pending['id']
        lang = user['language']

        status = 'confirmed' if answer == 'yes' else 'cancelled'
        with self.conn_factory() as conn:    # own transaction: a second "yes" finds nothing to confirm
            row = pending_actions.resolve(conn, user['id'], action_id, status)
            if row:
                audit_log.log(conn, user['id'], 'user', f'action.{status}', {'action_id': action_id})
        if row is None:
            return say('expired', lang)
        if status == 'cancelled':
            return say('cancelled', lang)

        data = ACTIONS[row['action_type']].model_validate(row['payload'])
        try:
            cal = self.calendar(self.conn_factory, user['id'], self.settings)
            with self.conn_factory() as conn:
                result = execute(conn, user, cal, row['action_type'], data)
                pending_actions.mark_executed(conn, user['id'], action_id, result)
                audit_log.log(conn, user['id'], 'assistant', 'action.executed', {'action_id': action_id, **result})
        except Exception as exc:
            log.exception('action %s failed', action_id)
            with self.conn_factory() as conn:
                pending_actions.mark_executed(conn, user['id'], action_id, {'error': type(exc).__name__}, success=False)
                audit_log.log(conn, user['id'], 'system', 'action.failed',
                              {'action_id': action_id, 'error': type(exc).__name__})
            return say('reconnect' if isinstance(exc, ReconnectNeeded) else 'failed', lang)
        return say('done', lang)


if __name__ == '__main__':
    # Try the gate on WhatsApp before phase 7: python -m app.confirm 2126XXXXXXXX
    # It asks to add a test event tomorrow 10:00; tap Yes or No in WhatsApp (server running).
    from app.google import load_settings as load_google_settings
    from app.repositories import users
    from app.whatsapp import WhatsAppClient, load_settings

    with get_conn() as conn:
        user = users.get_user_by_phone(conn, sys.argv[1])
    if user is None:
        sys.exit('Unknown phone: send any WhatsApp message to the bot first.')
    tomorrow = datetime.now(ZoneInfo(user['timezone'])).date() + timedelta(days=1)
    start = datetime.combine(tomorrow, time(10), ZoneInfo(user['timezone']))
    question = Gate(load_google_settings()).ask(user, 'create_event', {
        'title': 'Test confirmation gate', 'starts_at': start, 'ends_at': start + timedelta(minutes=30)})
    print(question)
    WhatsAppClient(load_settings()).send_buttons(user['phone'], question, question.buttons)
