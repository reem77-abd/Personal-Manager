"""audit_log table (append-only history). There is no update or delete on purpose."""
from psycopg.types.json import Jsonb


def log(conn, user_id: int | None, actor: str, action: str,
        details: dict | None = None) -> dict:
    """
    actor: 'user', 'assistant', 'scheduler', 'agent' or 'system'
    action: short dotted name, e.g. 'event.created', 'email.sent'
    Never put passwords or tokens in details.
    """
    return conn.execute(
        """INSERT INTO audit_log (user_id, actor, action, details)
           VALUES (%s, %s, %s, %s) RETURNING *""",
        (user_id, actor, action, Jsonb(details or {})),
    ).fetchone()


def list_for_user(conn, user_id: int, limit: int = 50) -> list[dict]:
    return conn.execute(
        """SELECT * FROM audit_log WHERE user_id = %s
           ORDER BY created_at DESC, id DESC LIMIT %s""",
        (user_id, limit),
    ).fetchall()
