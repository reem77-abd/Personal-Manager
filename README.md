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
