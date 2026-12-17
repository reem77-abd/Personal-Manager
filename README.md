# Personal-Manager
AI Personal Manager – Your Intelligent All-in-One Task Manager.

## Database (phase 1)

PostgreSQL 18, plain SQL, driver `psycopg` 3. No ORM.

### First-time setup (each teammate, once)

1. Install the new packages: `pip install -r requirements.txt`
2. Create two empty databases (in psql or pgAdmin):
   ```sql
   CREATE DATABASE personal_manager;
   CREATE DATABASE personal_manager_test;
   ```
3. In your `.env`, set `DATABASE_URL`, `TEST_DATABASE_URL` and `TOKEN_ENCRYPTION_KEY`
   (see `.env.example`).

### Run

```bash
python db/migrate.py        # create / update the tables (safe to run again)
pytest -v                   # run the database tests (uses TEST_DATABASE_URL)
python -m app.jobs.purge    # delete chat > 24h and expired pending actions
```

### Layout

| Path | Role |
|------|------|
| `db/migrations/001_initial.sql` | All tables, constraints and indexes |
| `db/migrate.py` | Applies new `.sql` files in order, remembers them in `schema_migrations` |
| `app/db.py` | `get_conn()`: one connection, commit on success, rollback on error |
| `app/crypto.py` | Encrypts Google tokens before they are stored |
| `app/repositories/` | All SQL of the app, one file per table group, always filtered by `user_id` |
| `app/jobs/purge.py` | Clean-up job |
| `tests/` | pytest tests; each test is rolled back, so the test DB stays empty |

### Changing the schema later

Never edit `001_initial.sql` after the team ran it. Add a new file such as
`db/migrations/002_add_task_tags.sql`, commit it, and everyone runs
`python db/migrate.py` after `git pull`.

## LLM client (phase 2)

`app/llm/` is the only place that talks to a language model. Hand-written,
no agent framework; it uses the official `google-genai` SDK only to send the request.

```python
from app.llm import get_client
llm = get_client()
llm.complete("Say hi", purpose="test")                          # -> LLMResponse (.text, .cost_usd, ...)
llm.complete_json(MyPydanticModel, "...", purpose="router")      # -> MyPydanticModel, validated
```

| File | Role |
|------|------|
| `app/llm/client.py` | `LLMClient`: model tiers (fast/strong), timeout, retries with backoff, daily budget, JSON validation + one repair, usage logging |
| `app/llm/base.py` | `LLMRequest`, `LLMResponse`, `Provider` (what every provider must implement) |
| `app/llm/providers/gemini.py` | Google Gemini provider |
| `app/llm/providers/fake.py` | Fake provider for tests (no network, no cost) |
| `app/llm/config.py` | Reads `LLM_*` settings from `.env` |
| `app/llm/pricing.py` | Price per million tokens for each model (update when prices change) |
| `app/llm/errors.py` | `LLMTransientError`, `LLMPermanentError`, `LLMOutputError`, `LLMBudgetExceeded` |
| `app/llm/safety.py` | `wrap_untrusted()` + `UNTRUSTED_RULE` against prompt injection |
| `app/repositories/llm_calls.py` + `db/migrations/002_llm_calls.sql` | Token/cost log, one row per attempt (no prompt text stored) |

```bash
python -m app.llm "Say hello in Darija"     # one real call, prints tokens and cost
pytest -v                                    # fake provider only, never calls the API
LLM_LIVE_TEST=1 pytest tests/test_llm_live.py   # optional real smoke test
```

Switch model or provider by editing `.env` only. To add a provider (OpenAI, Anthropic),
add one file in `app/llm/providers/`, one line in `providers/__init__.py`, and its prices in `pricing.py`.

## WhatsApp gateway (phase 3)

`app/server.py` is the web server (Flask). Meta sends every WhatsApp message to
`POST /webhook`; the server checks Meta's signature, answers 200 at once and
handles the message in a background thread.

| File | Role |
|------|------|
| `app/whatsapp/config.py` | Reads `META_*`, `ALLOWED_PHONES` from `.env` |
| `app/whatsapp/signature.py` | Checks `X-Hub-Signature-256` (HMAC-SHA256 with the App Secret) |
| `app/whatsapp/parser.py` | Meta JSON -> `IncomingMessage` (text, button, unsupported) |
| `app/whatsapp/client.py` | `send_text`, `send_buttons`, `mark_read` (+ "typing..."), retries, clear Meta errors |
| `app/whatsapp/handler.py` | One message: allow list, 24 h age limit, rate limit, duplicate check, responder, reply |
| `app/repositories/whatsapp_inbound.py` + `003_whatsapp_inbound.sql` | Ids of handled messages (Meta re-sends webhooks) |

Security: unsigned or badly signed POSTs get 403; bodies over 1 MB get 413; numbers
outside `ALLOWED_PHONES` get no answer and no account; max 20 messages per minute per number;
the server listens on 127.0.0.1 only (ngrok forwards to it).

```bash
python -m app.whatsapp check     # token and phone number id OK?
python -m app.server             # start the server on port 8000
ngrok http 8000 --url=https://<your-dev-domain>.ngrok-free.app
```

The responder is `echo_responder` for now; phase 5 replaces it with the router.
