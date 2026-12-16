"""reminders table."""
from datetime import datetime


def create_reminder(conn, user_id: int, remind_at: datetime, message: str,
                    event_id: int | None = None, task_id: int | None = None,
                    link_id: int | None = None) -> dict:
    return conn.execute(
        """INSERT INTO reminders (user_id, remind_at, message, event_id, task_id, link_id)
           VALUES (%s, %s, %s, %s, %s, %s) RETURNING *""",
        (user_id, remind_at, message, event_id, task_id, link_id),
    ).fetchone()


def list_reminders(conn, user_id: int, status: str = "pending") -> list[dict]:
    return conn.execute(
        """SELECT * FROM reminders WHERE user_id = %s AND status = %s
           ORDER BY remind_at""",
        (user_id, status),
    ).fetchall()


def claim_due_reminders(conn, now: datetime | None = None, limit: int = 50) -> list[dict]:
    """
    For the scheduler (all users at once): pending reminders whose time has come.

    FOR UPDATE SKIP LOCKED locks the returned rows until the transaction ends,
    and skips rows another worker already locked. So if two scheduler threads
    run at the same time, the same reminder is never sent twice.
    Call mark_sent / mark_failed in the SAME transaction.
    """
    return conn.execute(
        """SELECT * FROM reminders
           WHERE status = 'pending' AND remind_at <= COALESCE(%s, now())
           ORDER BY remind_at
           LIMIT %s
           FOR UPDATE SKIP LOCKED""",
        (now, limit),
    ).fetchall()


def mark_sent(conn, reminder_id: int) -> None:
    conn.execute(
        """UPDATE reminders SET status = 'sent', sent_at = now(), attempts = attempts + 1
           WHERE id = %s""",
        (reminder_id,),
    )


def mark_failed(conn, reminder_id: int, max_attempts: int = 3) -> None:
    """Count the failed try; give up (status 'failed') after max_attempts."""
    conn.execute(
        """UPDATE reminders
           SET attempts = attempts + 1,
               status = CASE WHEN attempts + 1 >= %s THEN 'failed' ELSE 'pending' END
           WHERE id = %s""",
        (max_attempts, reminder_id),
    )


def cancel_reminder(conn, user_id: int, reminder_id: int) -> bool:
    return conn.execute(
        """UPDATE reminders SET status = 'cancelled'
           WHERE id = %s AND user_id = %s AND status = 'pending'""",
        (reminder_id, user_id),
    ).rowcount == 1


def cancel_reminders_for_event(conn, user_id: int, event_id: int) -> int:
    """When an event is cancelled or moved, its old reminders must go."""
    return conn.execute(
        """UPDATE reminders SET status = 'cancelled'
           WHERE user_id = %s AND event_id = %s AND status = 'pending'""",
        (user_id, event_id),
    ).rowcount
