"""pending_actions table (the confirmation gate)."""
from psycopg.types.json import Jsonb

DEFAULT_TTL_MINUTES = 15   # the user has 15 minutes to answer "yes"


def create_pending_action(conn, user_id: int, action_type: str, payload: dict,
                          summary: str, ttl_minutes: int = DEFAULT_TTL_MINUTES) -> dict:
    return conn.execute(
        """INSERT INTO pending_actions (user_id, action_type, payload, summary, expires_at)
           VALUES (%s, %s, %s, %s, now() + make_interval(mins => %s)) RETURNING *""",
        (user_id, action_type, Jsonb(payload), summary, ttl_minutes),
    ).fetchone()


def get_latest_pending(conn, user_id: int) -> dict | None:
    """The action a "yes" / "no" from the user refers to (not expired)."""
    return conn.execute(
        """SELECT * FROM pending_actions
           WHERE user_id = %s AND status = 'pending' AND expires_at > now()
           ORDER BY created_at DESC, id DESC LIMIT 1""",
        (user_id,),
    ).fetchone()


def resolve(conn, user_id: int, action_id: int, new_status: str,
            result: dict | None = None) -> dict | None:
    """
    Move a PENDING, NOT EXPIRED action to 'confirmed' or 'cancelled'.
    Returns None if it was already handled or expired, so a double "yes"
    (or a late "yes") can never execute the same action twice.
    """
    if new_status not in ("confirmed", "cancelled"):
        raise ValueError("new_status must be 'confirmed' or 'cancelled'")
    return conn.execute(
        """UPDATE pending_actions
           SET status = %s, result = %s, resolved_at = now()
           WHERE id = %s AND user_id = %s AND status = 'pending' AND expires_at > now()
           RETURNING *""",
        (new_status, Jsonb(result) if result is not None else None, action_id, user_id),
    ).fetchone()


def mark_executed(conn, user_id: int, action_id: int, result: dict,
                  success: bool = True) -> dict | None:
    """After a confirmed action ran: 'executed' (worked) or 'failed'."""
    return conn.execute(
        """UPDATE pending_actions SET status = %s, result = %s, resolved_at = now()
           WHERE id = %s AND user_id = %s AND status = 'confirmed' RETURNING *""",
        ("executed" if success else "failed", Jsonb(result), action_id, user_id),
    ).fetchone()


def expire_old(conn) -> int:
    """Mark every pending action whose time is over as 'expired' (all users)."""
    return conn.execute(
        """UPDATE pending_actions SET status = 'expired', resolved_at = now()
           WHERE status = 'pending' AND expires_at <= now()"""
    ).rowcount
