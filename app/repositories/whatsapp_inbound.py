"""whatsapp_inbound table: ids of WhatsApp messages we already handled."""


def claim_message(conn, wa_message_id: str, user_id: int | None) -> bool:
    """
    Record that we are handling this message.
    Returns True the first time, False if it was already handled
    (Meta sent the same webhook twice). Safe even if two threads race:
    the PRIMARY KEY lets only one INSERT succeed.
    """
    row = conn.execute(
        """INSERT INTO whatsapp_inbound (wa_message_id, user_id)
           VALUES (%s, %s)
           ON CONFLICT (wa_message_id) DO NOTHING
           RETURNING wa_message_id""",
        (wa_message_id, user_id),
    ).fetchone()
    return row is not None


def purge_old(conn, max_age_days: int = 30) -> int:
    """Meta stops retrying after 7 days, so older ids are not needed."""
    return conn.execute(
        "DELETE FROM whatsapp_inbound WHERE received_at < now() - make_interval(days => %s)",
        (max_age_days,),
    ).rowcount
