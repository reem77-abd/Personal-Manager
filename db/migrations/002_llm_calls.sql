-- =====================================================================
-- 002: llm_calls = one row per call to the LLM provider (phase 2).
--
-- Used to see how many tokens and how much money each part of the app
-- spends, and to stop calling the LLM when a daily budget is reached.
--
-- PRIVACY: we store NO prompt and NO answer text here, only numbers.
-- Prompts can contain emails and calendar details of the user.
-- =====================================================================
CREATE TABLE llm_calls (
    id             BIGINT GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- NULL when the call is not linked to a user (e.g. a smoke test).
    -- Kept (set to NULL) if the user is deleted, so the cost history stays.
    user_id        BIGINT REFERENCES users(id) ON DELETE SET NULL,
    provider       TEXT NOT NULL,             -- 'gemini', 'fake', later 'openai', ...
    model          TEXT NOT NULL,             -- e.g. 'gemini-3.8-flash'
    purpose        TEXT NOT NULL,             -- which part of the app: 'router', 'email_draft', ...
    attempt        INT  NOT NULL DEFAULT 1 CHECK (attempt >= 1),  -- 2, 3... = a retry
    status         TEXT NOT NULL CHECK (status IN ('ok', 'error')),
    input_tokens   INT  NOT NULL DEFAULT 0 CHECK (input_tokens >= 0),
    output_tokens  INT  NOT NULL DEFAULT 0 CHECK (output_tokens >= 0),  -- includes "thinking" tokens
    cost_usd       NUMERIC(12, 6) NOT NULL DEFAULT 0 CHECK (cost_usd >= 0),
    latency_ms     INT  NOT NULL DEFAULT 0 CHECK (latency_ms >= 0),
    error          TEXT,                      -- short error message when status = 'error'
    created_at     TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- "How much did this user spend this month?"
CREATE INDEX llm_calls_user_time_idx ON llm_calls (user_id, created_at DESC);
-- "How much did the whole app spend today?" (daily budget check)
CREATE INDEX llm_calls_time_idx ON llm_calls (created_at DESC);
