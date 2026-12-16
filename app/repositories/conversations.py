"""conversations table (short-term chat memory)."""


def add_message(conn, user_id: int, role: str, content: str) -> dict:
    """role is 'user' or 'assistant'."""
    return conn.execute(
        """INSERT INTO conversations (user_id, role, content)
           VALUES (%s, %s, %s) RETURNING *""",
        (user_id, role, content),
    ).fetchone()


def get_recent_messages(conn, user_id: int, turns: int = 10) -> list[dict]:
    """
    Last `turns` turns (1 turn = user message + assistant answer, so 2 rows),
    from the last 24 hours, returned OLDEST FIRST, ready to put in the LLM prompt.
    """
    rows = conn.execute(
        """SELECT role, content, created_at FROM conversations
           WHERE user_id = %s AND created_at > now() - interval '24 hours'
           ORDER BY created_at DESC, id DESC
           LIMIT %s""",
        (user_id, turns * 2),
    ).fetchall()
    return list(reversed(rows))


def clear_conversation(conn, user_id: int) -> int:
    """For a "forget our chat" command."""
    return conn.execute("DELETE FROM conversations WHERE user_id = %s", (user_id,)).rowcount
