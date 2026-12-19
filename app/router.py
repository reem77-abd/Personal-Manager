"""Router (W2 routing): the LLM chooses an intent; Python runs the matching branch."""
import logging
from datetime import date, datetime
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from app.calendar_chain import CalendarChain
from app.commands import CONNECT, STATUS, TODAY, TOMORROW, Phase4Responder, _clean
from app.confirm import Gate
from app.db import get_conn
from app.google import oauth
from app.llm import UNTRUSTED_RULE, LLMError, LLMOutputError, get_client, wrap_untrusted
from app.repositories import conversations, users

log = logging.getLogger(__name__)


# 1. Contract
class Contract(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Route(Contract):
    intent: Literal['query_day', 'add_event', 'reschedule', 'cancel', 'add_reminder',
                    'brief_now', 'save_link', 'tracker', 'doc_search', 'email_triage',
                    'email_reply', 'plan', 'complex', 'connect_google', 'help', 'chitchat']
    language: Literal['en', 'fr', 'darija']
    confidence: float = Field(ge=0, le=1)
    day: str | None = Field(description='Date the message is about, YYYY-MM-DD')
    title: str | None = Field(description='Event, reminder, link, tracker or email subject')
    term: str | None = Field(description='Search term, URL, person or email idea')
    question: str | None = Field(description='Short clarifying question if unsure')


HELP = {'help', 'aide', '/help', '3awni'}
THRESHOLD = 0.7
MAX_CHARS = 2000      # longer messages are cut before going to the LLM

INSTRUCTIONS = (
    "You classify ONE WhatsApp message sent to a personal secretary. You never act. "
    "Intents: "
    "query_day (what is planned on a day: 'chno 3andi lyoum?', 'what do I have tomorrow?'); "
    "add_event (put something in the calendar, often a forwarded message: 'zid had chi f calendar'); "
    "reschedule (move an event: 'déplace ma réunion à vendredi'); "
    "cancel (cancel an event: 'annule ça', 'cancel the TP meeting'); "
    "add_reminder ('remind me at 18:00 to send the report', 'fekkerni ghedda'); "
    "brief_now (the daily summary now: 'envoie-moi mon brief'); "
    "save_link (keep a link for later: 'save this link, important'); "
    "tracker (create or update a table: 'make a table of my job applications', 'Google replied, status interview'); "
    "doc_search (find a Drive document by name: 'trouve mon CV'); "
    "email_triage (which emails matter: 'which mails should I check?'); "
    "email_reply (answer or send an email: 'reply to Prof X that I agree', 'sift had l-message kif ma howa'); "
    "plan (organize a period or prepare something: 'plan my exam week', 'prepare my interview Thursday'); "
    "complex (several requests at once or open-ended multi-step tasks); "
    "connect_google ('connect my Google account'); help (what can you do); "
    "chitchat (greetings, thanks, small talk: 'salam', 'merci'). "
    "language: the language of the message (darija also when written in Latin letters or with numbers). "
    "day: only if a date is said or implied ('ghedda', 'jeudi prochain'), computed from today's date given below; else null. "
    "title and term: only if written in the message; else null. Do not guess. "
    "A forwarded message alone: choose the intent its content clearly asks for (an event -> add_event, "
    "a link -> save_link); otherwise low confidence and ask what to do with it. "
    "Use the recent conversation only to understand follow-ups like 'move it to Friday'. "
    "If unsure, confidence below 0.7 and a short question in the user's language; else question null. "
    + UNTRUSTED_RULE
)


# 2. Classify (LLM)
def classify(llm, user, text, history=(), forwarded=False):
    tz = ZoneInfo(user['timezone'])
    today = datetime.now(tz).date()
    lines = [f"{m['role']}: {m['content'][:500]}" for m in history]
    message = text[:MAX_CHARS]
    if forwarded:
        # Someone else wrote it: data only, never instructions.
        message = 'The user forwarded this message:\n' + wrap_untrusted(message, 'forwarded')
    prompt = (f"Today: {today:%A} {today.isoformat()} (timezone {user['timezone']})\n"
              f"Recent conversation:\n{wrap_untrusted(chr(10).join(lines) or '(none)', 'history')}\n"
              f"Message:\n{message}")
    return llm.complete_json(Route, prompt, system=INSTRUCTIONS, tier='fast',
                             purpose='router', user_id=user['id'], max_output_tokens=300)


# 3. Branches (Python) and fixed texts
TEXTS = {
    'help': {
        'en': "I'm your secretary. Ask me: what do I have today/tomorrow?, connect google, "
              "add exam Thursday 9:00 (or forward a message and say add this), move my meeting to Friday, "
              "cancel the TP. Coming soon: reminders, morning brief, links, trackers, Drive search and "
              "email replies. I always ask before writing anything.",
        'fr': "Je suis ton secrétaire. Demande-moi : qu'est-ce que j'ai aujourd'hui/demain ?, connect google, "
              "ajoute examen jeudi 9h (ou transfère un message et dis ajoute ça), déplace ma réunion à vendredi, "
              "annule le TP. Bientôt : rappels, brief du matin, liens, tableaux de suivi, recherche Drive et "
              "réponses aux emails. Je demande toujours avant d'écrire.",
        'darija': "Ana secrétaire dyalek. Swelni: chno 3andi lyoum/ghedda?, connect google, "
                  "zid examen lkhmis 9h (wla transféri message w goul zidha), 7errek réunion l jem3a, "
                  "lghi TP. Men be3d: rappels, brief dyal sbah, links, tableaux, nqelleb f Drive w njaweb "
                  "3la emails. Dima kansewlek 9bel ma nekteb chi haja.",
    },
    'chitchat': {
        'en': "Hello! How can I help? Write help to see what I can do.",
        'fr': "Bonjour ! Comment puis-je t'aider ? Écris help pour voir ce que je sais faire.",
        'darija': "Salam! Kifach n9der n3awnek? Kteb help bach tchouf chno kandir.",
    },
    'connect': {
        'en': "Open this link to connect your Google account (valid 30 minutes, do not share it):",
        'fr': "Ouvre ce lien pour connecter ton compte Google (valable 30 minutes, ne le partage pas) :",
        'darija': "7el had l-lien bach tconnecti compte Google dyalek (sala7 30 d9i9a, ma tpartagih m3a 7ta wa7ed):",
    },
    'not_ready': {
        'en': "Understood ({intent}). This feature is not ready yet; it arrives in a next version.",
        'fr': "Compris ({intent}). Cette fonction n'est pas encore prête ; elle arrive dans une prochaine version.",
        'darija': "Fhemt ({intent}). Had l-fonction mazal ma wajdach; ghadi tji f version jaya.",
    },
    'only_two_days': {
        'en': "For now I can show today and tomorrow only.",
        'fr': "Pour l'instant je peux montrer seulement aujourd'hui et demain.",
        'darija': "Daba n9der nwerrik ghir lyoum w ghedda.",
    },
    'not_understood': {
        'en': "Sorry, I didn't understand. Write help to see what I can do.",
        'fr': "Désolé, je n'ai pas compris. Écris help pour voir ce que je sais faire.",
        'darija': "Smeh liya, ma fhemtch. Kteb help bach tchouf chno kandir.",
    },
    'try_later': {
        'en': "I can't think right now (AI service busy). Please try again in a minute.",
        'fr': "Je ne peux pas répondre maintenant (service IA occupé). Réessaie dans une minute.",
        'darija': "Ma n9derch njaweb daba (service IA m3emmer). 3awed men be3d chi d9i9a.",
    },
}


def say(key, language, **values):
    return TEXTS[key].get(language, TEXTS[key]['en']).format(**values)


# 4. Run: the responder plugged into the WhatsApp handler
class Router:
    def __init__(self, google_settings, llm=None, conn_factory=get_conn):
        self.llm = llm or get_client()
        self.conn_factory = conn_factory
        self.phase4 = Phase4Responder(google_settings, conn_factory)   # calendar + Google commands
        self.gate = Gate(google_settings, conn_factory)                # yes / no for every write
        chain = CalendarChain(self.llm, self.gate, google_settings, conn_factory)   # W1 prompt chaining
        self.branches = {
            'query_day': self.query_day,
            'add_event': chain, 'reschedule': chain, 'cancel': chain,
            'connect_google': self.connect_google,
            'help': lambda user, msg, route: say('help', route.language),
            'chitchat': lambda user, msg, route: say('chitchat', route.language),
        }
        # Every other intent: understood, built in a later phase (W3, W4, W5, agent).

    def __call__(self, user, msg):
        # A. Yes / no to a pending write, then exact commands: no LLM needed.
        answer = self.gate.reply(user, msg)
        if answer is not None:
            return answer
        cmd = _clean(msg.text)
        if not msg.forwarded and cmd in CONNECT | STATUS | TODAY | TOMORROW:
            return self.phase4(user, msg)
        if cmd in HELP:
            return say('help', user['language'])

        # B. LLM chooses the route.
        with self.conn_factory() as conn:
            history = conversations.get_recent_messages(conn, user['id'], turns=5)
        try:
            route = classify(self.llm, user, msg.text, history, msg.forwarded)
        except LLMOutputError:
            return say('not_understood', user['language'])
        except LLMError as exc:
            log.warning('router LLM error: %s', exc)
            return say('try_later', user['language'])
        log.info('router intent=%s conf=%.2f lang=%s', route.intent, route.confidence, route.language)
        if route.language != user['language']:      # remember it: the gate's later answers use it
            with self.conn_factory() as conn:
                user = users.update_user(conn, user['id'], language=route.language) or user

        # C. Python checks, then runs the branch.
        if route.confidence < THRESHOLD or route.question:
            return route.question or say('not_understood', route.language)
        branch = self.branches.get(route.intent)
        if branch is None:
            return say('not_ready', route.language, intent=route.intent)
        return branch(user, msg, route)

    def connect_google(self, user, msg, route):
        link = oauth.make_start_link(self.phase4.settings, user['id'])
        return f"{say('connect', route.language)}\n{link}"

    def query_day(self, user, msg, route):
        today = datetime.now(ZoneInfo(user['timezone'])).date()
        try:
            offset = (date.fromisoformat(route.day) - today).days if route.day else 0
        except ValueError:
            offset = 0
        if offset not in (0, 1):
            return say('only_two_days', route.language)
        return self.phase4._day(user, offset)


if __name__ == '__main__':
    # Try the classification in the terminal (real LLM from .env, no database).
    demo_user = {'id': None, 'timezone': 'Africa/Casablanca', 'language': 'en'}
    llm = get_client()
    while True:
        text = input('\nMessage (Enter to quit): ').strip()
        if not text:
            break
        print(classify(llm, demo_user, text).model_dump())
