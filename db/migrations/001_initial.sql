-- =====================================================================
-- 001_initial.sql : first version of the Personal Manager database
-- =====================================================================
-- Rules used everywhere in this file:
--   * Every table that holds personal data has a user_id column, so the
--     app can ALWAYS filter by user (multi-user from day one).
--   * Every date/time is TIMESTAMPTZ. PostgreSQL stores it in UTC; the app
--     converts to the user's own timezone only when it shows it.
--   * Items created from a message (events, tasks, links, tracker rows)
--     keep the original text in source_text, so we never need RAG.
--   * Allowed values are enforced with CHECK constraints, so a bug or a
--     prompt injection cannot write a strange status into the database.
--   * ON DELETE CASCADE: deleting a user deletes all of their data.
-- Never edit this file once your team has run it. Put changes in a new
-- file, for example 002_add_something.sql.
-- =====================================================================


-- Small helper: keeps updated_at correct on every UPDATE automatically.
CREATE FUNCTION set_updated_at() RETURNS trigger AS $$
BEGIN
    NEW.updated_at := now();
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;


-- ---------------------------------------------------------------------
-- users: one row per person who talks to the assistant
-- ---------------------------------------------------------------------
CREATE TABLE users (
    id                      BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- WhatsApp number in the format Meta sends it ("wa_id"):
    -- digits only, country code first, no "+". Example: 212612345678
    phone                   TEXT NOT NULL UNIQUE CHECK (phone ~ '^[0-9]{8,15}$'),
    name                    TEXT,
    -- IANA timezone name, used to show times and to send the brief on time
    timezone                TEXT NOT NULL DEFAULT 'Africa/Casablanca',
    -- Language used when the assistant cannot tell which one the user wrote in
    language                TEXT NOT NULL DEFAULT 'en'
                                 CHECK (language IN ('en', 'fr', 'darija')),
    brief_enabled           BOOLEAN NOT NULL DEFAULT TRUE,
    brief_time              TIME NOT NULL DEFAULT '07:30',   -- local time of the user
    -- Password hash for the web dashboard (never the password itself).
    -- NULL means the user has not set a dashboard password yet.
    dashboard_password_hash TEXT,
    created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at              TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- ---------------------------------------------------------------------
-- events: calendar entries (mirrored to Google Calendar)
-- ---------------------------------------------------------------------
CREATE TABLE events (
    id              BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id         BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title           TEXT NOT NULL,
    description     TEXT,
    location        TEXT,
    starts_at       TIMESTAMPTZ NOT NULL,
    ends_at         TIMESTAMPTZ,
    all_day         BOOLEAN NOT NULL DEFAULT FALSE,
    status          TEXT NOT NULL DEFAULT 'confirmed'
                         CHECK (status IN ('confirmed', 'cancelled')),
    google_event_id TEXT,              -- id of the same event in Google Calendar
    source          TEXT NOT NULL DEFAULT 'whatsapp'
                         CHECK (source IN ('whatsapp', 'dashboard', 'google', 'agent')),
    source_text     TEXT,              -- the original message this came from
    created_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at      TIMESTAMPTZ NOT NULL DEFAULT now(),
    CHECK (ends_at IS NULL OR ends_at >= starts_at),
    UNIQUE (user_id, google_event_id)  -- the same Google event is stored once
);
-- "What do I have today?" = events of one user between two times
CREATE INDEX events_user_time_idx ON events (user_id, starts_at);


-- ---------------------------------------------------------------------
-- tasks: to-dos, with or without a deadline
-- ---------------------------------------------------------------------
CREATE TABLE tasks (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id      BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title        TEXT NOT NULL,
    notes        TEXT,
    due_at       TIMESTAMPTZ,
    priority     TEXT NOT NULL DEFAULT 'medium'
                      CHECK (priority IN ('low', 'medium', 'high')),
    status       TEXT NOT NULL DEFAULT 'open'
                      CHECK (status IN ('open', 'done', 'cancelled')),
    completed_at TIMESTAMPTZ,
    source       TEXT NOT NULL DEFAULT 'whatsapp'
                      CHECK (source IN ('whatsapp', 'dashboard', 'agent')),
    source_text  TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX tasks_user_status_due_idx ON tasks (user_id, status, due_at);


-- ---------------------------------------------------------------------
-- links: saved URLs; importance decides how often we remind the user
-- ---------------------------------------------------------------------
CREATE TABLE links (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    url         TEXT NOT NULL CHECK (url ~* '^https?://'),
    title       TEXT,
    note        TEXT,
    importance  TEXT NOT NULL DEFAULT 'medium'
                     CHECK (importance IN ('low', 'medium', 'high')),
    status      TEXT NOT NULL DEFAULT 'unread'
                     CHECK (status IN ('unread', 'read', 'archived')),
    source_text TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX links_user_status_idx ON links (user_id, status, importance);


-- ---------------------------------------------------------------------
-- reminders: one message to send at one time.
-- It can point to an event, a task or a link (or to nothing, for a
-- free reminder like "remind me to call mom at 6").
-- ---------------------------------------------------------------------
CREATE TABLE reminders (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id    BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    remind_at  TIMESTAMPTZ NOT NULL,
    message    TEXT NOT NULL,
    event_id   BIGINT REFERENCES events(id) ON DELETE CASCADE,
    task_id    BIGINT REFERENCES tasks(id)  ON DELETE CASCADE,
    link_id    BIGINT REFERENCES links(id)  ON DELETE CASCADE,
    status     TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'sent', 'cancelled', 'failed')),
    attempts   INT NOT NULL DEFAULT 0,     -- how many times sending was tried
    sent_at    TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- at most one of the three links may be filled
    CHECK (num_nonnulls(event_id, task_id, link_id) <= 1)
);
-- The scheduler asks every minute: "which pending reminders are due?"
-- A partial index only contains pending rows, so it stays small and fast.
CREATE INDEX reminders_due_idx ON reminders (remind_at) WHERE status = 'pending';
CREATE INDEX reminders_user_idx ON reminders (user_id);


-- ---------------------------------------------------------------------
-- trackers: custom tables the user creates by talking
-- e.g. "Job applications" with columns company, role, status, date
-- columns is a JSON list like:
--   [{"name": "company", "type": "text"}, {"name": "applied_on", "type": "date"}]
-- ---------------------------------------------------------------------
CREATE TABLE trackers (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    description TEXT,
    columns     JSONB NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(columns) = 'array'),
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (id, user_id)   -- needed by the foreign key in tracker_rows below
);
-- A user cannot have two trackers with the same name ("Jobs" and "jobs")
CREATE UNIQUE INDEX trackers_user_name_idx ON trackers (user_id, lower(name));


-- tracker_rows: one row of a tracker. row_data is a JSON object like
--   {"company": "OCP", "role": "Data intern", "applied_on": "2026-12-16"}
-- (We do not call the column "values" because VALUES is an SQL keyword.)
CREATE TABLE tracker_rows (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    tracker_id  BIGINT NOT NULL,
    user_id     BIGINT NOT NULL,
    row_data    JSONB NOT NULL DEFAULT '{}' CHECK (jsonb_typeof(row_data) = 'object'),
    source_text TEXT,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    -- Two-column foreign key: the row's user MUST be the tracker's owner.
    -- So a row can never end up in someone else's tracker.
    FOREIGN KEY (tracker_id, user_id) REFERENCES trackers (id, user_id) ON DELETE CASCADE
);
CREATE INDEX tracker_rows_tracker_idx ON tracker_rows (tracker_id, created_at);


-- ---------------------------------------------------------------------
-- conversations: short-term chat memory only (last ~10 turns).
-- The purge job deletes messages older than 24 hours.
-- ---------------------------------------------------------------------
CREATE TABLE conversations (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id    BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    role       TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content    TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX conversations_user_time_idx ON conversations (user_id, created_at DESC);


-- ---------------------------------------------------------------------
-- pending_actions: the confirmation gate.
-- Every write (add event, send email...) is first saved here with
-- status 'pending'. It is executed only after the user says "yes".
-- ---------------------------------------------------------------------
CREATE TABLE pending_actions (
    id          BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id     BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    action_type TEXT NOT NULL,             -- e.g. 'create_event', 'send_email'
    payload     JSONB NOT NULL,            -- everything needed to execute it later
    summary     TEXT NOT NULL,             -- what we showed the user ("Add 'Exam' on Fri 10:00?")
    status      TEXT NOT NULL DEFAULT 'pending'
                     CHECK (status IN ('pending', 'confirmed', 'cancelled',
                                       'expired', 'executed', 'failed')),
    result      JSONB,                     -- what happened after executing (or the error)
    expires_at  TIMESTAMPTZ NOT NULL,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    resolved_at TIMESTAMPTZ
);
CREATE INDEX pending_actions_user_open_idx ON pending_actions (user_id, created_at DESC)
    WHERE status = 'pending';
CREATE INDEX pending_actions_expiry_idx ON pending_actions (expires_at);


-- ---------------------------------------------------------------------
-- audit_log: append-only history of everything important that happened.
-- user_id becomes NULL (instead of the row being deleted) if the user is
-- deleted, so we keep the history of the system.
-- ---------------------------------------------------------------------
CREATE TABLE audit_log (
    id         BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id    BIGINT REFERENCES users(id) ON DELETE SET NULL,
    actor      TEXT NOT NULL CHECK (actor IN ('user', 'assistant', 'scheduler', 'agent', 'system')),
    action     TEXT NOT NULL,              -- e.g. 'event.created', 'email.sent'
    details    JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX audit_log_user_time_idx ON audit_log (user_id, created_at DESC);


-- ---------------------------------------------------------------------
-- google_accounts: the Google login of a user (one per user).
-- Tokens are ENCRYPTED by the app (app/crypto.py) before they are stored,
-- so a database leak alone does not give access to anyone's Gmail.
-- ---------------------------------------------------------------------
CREATE TABLE google_accounts (
    id                BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id           BIGINT NOT NULL UNIQUE REFERENCES users(id) ON DELETE CASCADE,
    google_email      TEXT NOT NULL,
    access_token_enc  BYTEA,
    refresh_token_enc BYTEA,
    token_expires_at  TIMESTAMPTZ,
    scopes            TEXT[] NOT NULL DEFAULT '{}',
    -- Gmail "historyId": where we stopped reading the inbox last time
    gmail_history_id  TEXT,
    created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at        TIMESTAMPTZ NOT NULL DEFAULT now()
);


-- ---------------------------------------------------------------------
-- agent_runs: one run of the agent loop (open-ended requests).
-- steps is a JSON list, one entry per step, e.g.
--   {"action": "call_tool", "tool": "search_drive", "args": {...}, "observation": "..."}
-- The CHECK makes it impossible to go over the step budget.
-- ---------------------------------------------------------------------
CREATE TABLE agent_runs (
    id           BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    user_id      BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    goal         TEXT NOT NULL,            -- the user's request
    status       TEXT NOT NULL DEFAULT 'running'
                      CHECK (status IN ('running', 'waiting_user', 'done',
                                        'failed', 'budget_exceeded')),
    step_budget  INT NOT NULL DEFAULT 8 CHECK (step_budget > 0),
    steps_used   INT NOT NULL DEFAULT 0,
    steps        JSONB NOT NULL DEFAULT '[]' CHECK (jsonb_typeof(steps) = 'array'),
    final_answer TEXT,
    error        TEXT,
    created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
    finished_at  TIMESTAMPTZ,
    CHECK (steps_used >= 0 AND steps_used <= step_budget)
);
CREATE INDEX agent_runs_user_idx ON agent_runs (user_id, created_at DESC);


-- Turn on the automatic updated_at for every table that has that column
CREATE TRIGGER users_updated_at           BEFORE UPDATE ON users           FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER events_updated_at          BEFORE UPDATE ON events          FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER tasks_updated_at           BEFORE UPDATE ON tasks           FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER links_updated_at           BEFORE UPDATE ON links           FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER trackers_updated_at        BEFORE UPDATE ON trackers        FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER tracker_rows_updated_at    BEFORE UPDATE ON tracker_rows    FOR EACH ROW EXECUTE FUNCTION set_updated_at();
CREATE TRIGGER google_accounts_updated_at BEFORE UPDATE ON google_accounts FOR EACH ROW EXECUTE FUNCTION set_updated_at();
