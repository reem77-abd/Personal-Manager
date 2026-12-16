"""tasks table (to-dos)."""
from datetime import datetime

from app.repositories._helpers import update_row

UPDATABLE = {"title", "notes", "due_at", "priority", "status", "completed_at"}


def create_task(conn, user_id: int, title: str, due_at: datetime | None = None,
                notes: str | None = None, priority: str = "medium",
                source: str = "whatsapp", source_text: str | None = None) -> dict:
    return conn.execute(
        """INSERT INTO tasks (user_id, title, due_at, notes, priority, source, source_text)
           VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING *""",
        (user_id, title, due_at, notes, priority, source, source_text),
    ).fetchone()


def get_task(conn, user_id: int, task_id: int) -> dict | None:
    return conn.execute(
        "SELECT * FROM tasks WHERE id = %s AND user_id = %s", (task_id, user_id)
    ).fetchone()


def list_open_tasks(conn, user_id: int, due_before: datetime | None = None) -> list[dict]:
    """Open tasks, soonest deadline first (tasks with no deadline last)."""
    return conn.execute(
        """SELECT * FROM tasks
           WHERE user_id = %s AND status = 'open'
             AND (%s::timestamptz IS NULL OR due_at < %s)
           ORDER BY due_at NULLS LAST, id""",
        (user_id, due_before, due_before),
    ).fetchall()


def update_task(conn, user_id: int, task_id: int, **fields) -> dict | None:
    return update_row(conn, "tasks", task_id, user_id, fields, UPDATABLE)


def complete_task(conn, user_id: int, task_id: int) -> dict | None:
    return conn.execute(
        """UPDATE tasks SET status = 'done', completed_at = now()
           WHERE id = %s AND user_id = %s RETURNING *""",
        (task_id, user_id),
    ).fetchone()


def delete_task(conn, user_id: int, task_id: int) -> bool:
    return conn.execute(
        "DELETE FROM tasks WHERE id = %s AND user_id = %s", (task_id, user_id)
    ).rowcount == 1
