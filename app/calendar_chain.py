"""Calendar from messages (W1 prompt chaining): understand -> check -> find / date -> check -> ask yes or no."""
import logging
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.db import get_conn
from app.google.calendar_sync import calendar_for_user, pull_events
from app.llm import UNTRUSTED_RULE, LLMError, LLMOutputError, wrap_untrusted
from app.repositories import conversations, events

log = logging.getLogger(__name__)


# 1. Contracts: one small output per step
class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Request(Contract):
    """Step 1: what the user wants, with the words as written (no date computed yet)."""
    title: str | None = Field(description='add: short event title; move/cancel: words naming the event')
    when: str | None = Field(description='add: date/time as written; move: the NEW date/time as written')
    old_when: str | None = Field(description='move/cancel: when the event is now, as written')
    duration_minutes: int | None = Field(description='only if a length or an end time is said')
    location: str | None
    question: str | None = Field(description='short question if something essential is missing')


class Pick(Contract):
    """Step 2 (move / cancel): which of the user's events is meant."""
    event_id: int | None
    question: str | None = Field(description='short question if several events fit or none does')


class Slot(Contract):
    """Step 2 or 3: the exact local date and time."""
    start: datetime = Field(description='local date and time, YYYY-MM-DDTHH:MM')
    end: datetime | None = Field(description='local end, only if said or computable')
    all_day: bool
    question: str | None = Field(description='short question if the date or time is unclear')


MAX_CHARS = 2000
LOOK_AHEAD = timedelta(days=90)     # move / cancel look at events from today to +90 days
MAX_EVENTS = 40                     # at most this many events shown to the pick step
DEFAULT_LENGTH = timedelta(hours=1)

UNDERSTAND = (
    "You read ONE WhatsApp message sent to a personal secretary and extract what it asks about a calendar "
    "event. You never act. The task is given (add, move or cancel). "
    "Copy words as written, do NOT compute dates: when='jeudi 9h', 'ghedda f 3', 'next Monday 14:00-16:00'. "
    "add: title is a short name for the event (e.g. 'Examen Réseaux', 'Réunion projet'), in the language of "
    "the message; when is its date/time; location if said. "
    "move: title names the event to move, old_when its current date if said, when the NEW date/time. "
    "cancel: title names the event, old_when its date if said; when null. "
    "If the message points to something said before ('add this', 'zidha', 'déplace-la'), take the details "
    "from the recent conversation (often the previous user message, a forwarded one). "
    "question: only when something essential is missing (add without any date, move without the new time, "
    "cancel without any way to know the event); a short question in the user's language, else null. "
    + UNTRUSTED_RULE
)

PICK = (
    "You choose which ONE event of the user's calendar a request is about. You never act. "
    "Return the event_id from the list only (never invent one). Match by meaning, any language "
    "('réunion TP' can be 'TP meeting'), and use the date if one is given. "
    "Several fit, or none: event_id null and a short question in the user's language. "
    + UNTRUSTED_RULE
)

WHEN = (
    "You turn a date/time written by a person into an exact local date and time. You never act. "
    "Use today's date and weekday given below. 'jeudi' or 'Thursday' = the next one (today if today and the "
    "time is still to come). 'ghedda' = tomorrow, 'ba3d ghedda' = after tomorrow. A time without am/pm "
    "between 1 and 7 is afternoon (3 -> 15:00) unless the context says morning. "
    "No time but a date: all_day true and start at 00:00. "
    "For a move, relative words ('one hour later', 'nhar men b3d') are relative to the current event time. "
    "end only if an end or a length is given. "
    "If the text has no usable date or is ambiguous: question in the user's language, else question null. "
    + UNTRUSTED_RULE
)


# 2. Steps (LLM). Each one gets only what it needs.
def understand(llm, user, task, text, history=(), forwarded=False):
    lines = [f"{m['role']}: {m['content'][:500]}" for m in history]
    message = text[:MAX_CHARS]
    if forwarded:
        message = 'The user forwarded this message:\n' + wrap_untrusted(message, 'forwarded')
    prompt = (f"Task: {task}\n"
              f"Recent conversation:\n{wrap_untrusted(chr(10).join(lines) or '(none)', 'history')}\n"
              f"Message:\n{message}")
    return llm.complete_json(Request, prompt, system=UNDERSTAND, tier='fast',
                             purpose='chain.understand', user_id=user['id'], max_output_tokens=300)


def pick(llm, user, request, rows):
    tz = ZoneInfo(user['timezone'])
    lines = [f"id={r['id']} | {r['starts_at'].astimezone(tz):%a %Y-%m-%d %H:%M} | {r['title'][:100]}"
             for r in rows]
    prompt = (f"The user means: {request.title or '(not said)'}"
              f"{f' (date said: {request.old_when})' if request.old_when else ''}\n"
              f"Their events:\n{wrap_untrusted(chr(10).join(lines), 'calendar')}")
    return llm.complete_json(Pick, prompt, system=PICK, tier='fast',
                             purpose='chain.pick', user_id=user['id'], max_output_tokens=150)


def resolve_when(llm, user, phrase, current=None):
    tz = ZoneInfo(user['timezone'])
    now = datetime.now(tz)
    prompt = f"Today: {now:%A %Y-%m-%d %H:%M} (timezone {user['timezone']})\n"
    if current:
        prompt += (f"The event is now: {current['starts_at'].astimezone(tz):%A %Y-%m-%d %H:%M}"
                   f"{' (all day)' if current['all_day'] else ''}\n")
    prompt += f"Date/time to convert:\n{wrap_untrusted(phrase[:300], 'when')}"
    return llm.complete_json(Slot, prompt, system=WHEN, tier='fast',
                             purpose='chain.when', user_id=user['id'], max_output_tokens=200)


# 3. Checks between steps (Python) and fixed texts
TEXTS = {
    'need_when': {'en': 'When is it? Tell me the day and the time.',
                  'fr': "C'est quand ? Donne-moi le jour et l'heure.",
                  'darija': 'Imta? 3tini nhar w sa3a.'},
    'need_event': {'en': 'Which event do you mean? Give me its name or its day.',
                   'fr': 'Quel événement ? Donne-moi son nom ou son jour.',
                   'darija': 'Ina event? 3tini smiytou wla nhar dyalou.'},
    'no_events': {'en': 'I found no upcoming events in your calendar.',
                  'fr': "Je n'ai trouvé aucun événement à venir dans ton agenda.",
                  'darija': 'Ma l9it 7ta event jay f calendar dyalek.'},
    'past': {'en': 'That time ({when}) is already past. Give me a new day or time.',
             'fr': 'Ce moment ({when}) est déjà passé. Donne-moi un autre jour ou une autre heure.',
             'darija': 'Had lwe9t ({when}) dejà fat. 3tini nhar wla sa3a jdida.'},
    'not_understood': {'en': "Sorry, I didn't understand. Try: add exam Thursday 9:00.",
                       'fr': "Désolé, je n'ai pas compris. Essaie : ajoute examen jeudi 9h.",
                       'darija': 'Smeh liya, ma fhemtch. Jerreb: zid examen lkhmis 9h.'},
    'try_later': {'en': "I can't think right now (AI service busy). Please try again in a minute.",
                  'fr': 'Je ne peux pas répondre maintenant (service IA occupé). Réessaie dans une minute.',
                  'darija': 'Ma n9derch njaweb daba (service IA m3emmer). 3awed men be3d chi d9i9a.'},
}


def say(key, language, **values):
    return TEXTS[key].get(language, TEXTS[key]['en']).format(**values)


def to_local(slot, tz):
    """Slot -> (start, end) as timezone-aware datetimes; a missing or wrong end becomes None."""
    zone = ZoneInfo(tz)
    start = slot.start.replace(tzinfo=zone)       # the model gives local wall time; any offset it adds is ignored
    if slot.all_day:
        return datetime.combine(start.date(), time(0), zone), None
    end = slot.end.replace(tzinfo=zone) if slot.end else None
    return start, (end if end and end > start else None)


def is_past(start, all_day, tz):
    now = datetime.now(ZoneInfo(tz))
    return start.date() < now.date() if all_day else start < now - timedelta(minutes=5)


# 4. Run: the branch for add_event / reschedule / cancel
class CalendarChain:
    TASKS = {'add_event': 'add', 'reschedule': 'move', 'cancel': 'cancel'}

    def __init__(self, llm, gate, google_settings, conn_factory=get_conn, calendar=calendar_for_user):
        self.llm = llm
        self.gate = gate
        self.settings = google_settings
        self.conn_factory = conn_factory
        self.calendar = calendar

    def __call__(self, user, msg, route):
        user = {**user, 'language': route.language}     # questions in the language of this message
        task = self.TASKS[route.intent]
        try:
            return getattr(self, task)(user, msg, task)
        except LLMOutputError:
            return say('not_understood', user['language'])
        except LLMError as exc:
            log.warning('calendar chain LLM error: %s', exc)
            return say('try_later', user['language'])

    def _understand(self, user, msg, task):
        with self.conn_factory() as conn:
            history = conversations.get_recent_messages(conn, user['id'], turns=5)
        return understand(self.llm, user, task, msg.text or '', history, msg.forwarded)

    def _slot(self, user, phrase, current=None):
        """Date step + checks. Returns ((start, end, all_day), None) or (None, text to send)."""
        slot = resolve_when(self.llm, user, phrase, current)
        if slot.question:
            return None, slot.question
        start, end = to_local(slot, user['timezone'])
        if is_past(start, slot.all_day, user['timezone']):
            when = f'{start:%d/%m/%Y}' if slot.all_day else f'{start:%d/%m/%Y %H:%M}'
            return None, say('past', user['language'], when=when)
        return (start, end, slot.all_day), None

    def add(self, user, msg, task):
        request = self._understand(user, msg, task)          # step 1
        if request.question:
            return request.question
        if not request.when:                                  # check 1
            return say('need_when', user['language'])
        found, problem = self._slot(user, request.when)       # step 2 + check 2
        if problem:
            return problem
        start, end, all_day = found
        if end is None and not all_day:
            minutes = request.duration_minutes
            end = start + (timedelta(minutes=minutes) if minutes and 0 < minutes <= 24 * 60 else DEFAULT_LENGTH)
        payload = {'title': (request.title or (msg.text or '')[:60]).strip()[:200] or 'Event',
                   'starts_at': start, 'ends_at': end, 'all_day': all_day,
                   'location': request.location[:200] if request.location else None,
                   'source_text': (msg.text or '')[:MAX_CHARS]}
        return self._ask(user, 'create_event', payload)        # step 3: the gate

    def move(self, user, msg, task):
        request = self._understand(user, msg, task)           # step 1
        if request.question:
            return request.question
        if not request.when:
            return say('need_when', user['language'])
        event, problem = self._find(user, request)            # step 2 (pick) + check
        if problem:
            return problem
        found, problem = self._slot(user, request.when, current=event)   # step 3 + check
        if problem:
            return problem
        start, end, _ = found
        return self._ask(user, 'move_event', {'event_id': event['id'], 'title': event['title'][:200],
                                              'starts_at': start, 'ends_at': end})

    def cancel(self, user, msg, task):
        request = self._understand(user, msg, task)           # step 1
        if request.question:
            return request.question
        event, problem = self._find(user, request)            # step 2 (pick) + check
        if problem:
            return problem
        return self._ask(user, 'cancel_event', {'event_id': event['id'], 'title': event['title'][:200],
                                                'starts_at': event['starts_at']})

    def _find(self, user, request):
        """Upcoming events (fresh from Google when connected), then the LLM picks one, Python checks it."""
        if not (request.title or request.old_when):
            return None, say('need_event', user['language'])
        rows = self._upcoming(user)
        if not rows:
            return None, say('no_events', user['language'])
        choice = pick(self.llm, user, request, rows)
        if choice.question:
            return None, choice.question
        event = next((r for r in rows if r['id'] == choice.event_id), None)   # only an id we showed
        if event is None:
            return None, say('need_event', user['language'])
        return event, None

    def _upcoming(self, user):
        tz = ZoneInfo(user['timezone'])
        start = datetime.combine(datetime.now(tz).date(), time(0), tz)
        end = start + LOOK_AHEAD
        try:
            cal = self.calendar(self.conn_factory, user['id'], self.settings)
            if cal is not None:
                with self.conn_factory() as conn:
                    pull_events(conn, user, cal, start, end)
        except Exception as exc:          # Google down or expired: use our own copy
            log.warning('could not refresh events from Google: %s', exc)
        with self.conn_factory() as conn:
            return events.list_events_between(conn, user['id'], start, end)[:MAX_EVENTS]

    def _ask(self, user, action_type, payload):
        try:
            return self.gate.ask(user, action_type, payload)    # saved as pending; nothing written yet
        except ValidationError as exc:
            log.warning('refused %s payload: %s', action_type, exc.errors()[:1])
            return say('not_understood', user['language'])


if __name__ == '__main__':
    # Try the chain in the terminal (real LLM from .env, no database, nothing saved).
    from app.llm import get_client

    demo_user = {'id': None, 'timezone': 'Africa/Casablanca', 'language': 'en'}
    llm = get_client()
    while True:
        text = input('\nMessage to add to the calendar (Enter to quit): ').strip()
        if not text:
            break
        request = understand(llm, demo_user, 'add', text)
        print('step 1:', request.model_dump())
        if request.when and not request.question:
            slot = resolve_when(llm, demo_user, request.when)
            print('step 2:', slot.model_dump())
            if not slot.question:
                print('times:', [str(t) for t in to_local(slot, demo_user['timezone'])])
