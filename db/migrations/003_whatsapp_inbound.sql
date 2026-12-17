-- Phase 3: WhatsApp gateway.
--
-- Meta sends the same webhook again if our server was slow or down
-- (retries for up to 7 days). This table remembers the id of every message
-- we already handled, so the user never gets two answers to one message.
-- Only ids and times are stored here, never the message text.

CREATE TABLE whatsapp_inbound (
    wa_message_id TEXT PRIMARY KEY,            -- "wamid.HBgM..." from Meta
    user_id       BIGINT REFERENCES users(id) ON DELETE CASCADE,
    received_at   TIMESTAMPTZ NOT NULL DEFAULT now()
);
CREATE INDEX whatsapp_inbound_time_idx ON whatsapp_inbound (received_at);
