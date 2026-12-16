"""trackers and tracker_rows tables (custom tables made by talking)."""
from psycopg.types.json import Jsonb


def create_tracker(conn, user_id: int, name: str, columns: list[dict],
                   description: str | None = None) -> dict:
    """columns example: [{"name": "company", "type": "text"}, ...]"""
    return conn.execute(
        """INSERT INTO trackers (user_id, name, columns, description)
           VALUES (%s, %s, %s, %s) RETURNING *""",
        (user_id, name, Jsonb(columns), description),
    ).fetchone()


def get_tracker(conn, user_id: int, tracker_id: int) -> dict | None:
    return conn.execute(
        "SELECT * FROM trackers WHERE id = %s AND user_id = %s", (tracker_id, user_id)
    ).fetchone()


def get_tracker_by_name(conn, user_id: int, name: str) -> dict | None:
    """Case-insensitive: "jobs" finds the tracker called "Jobs"."""
    return conn.execute(
        "SELECT * FROM trackers WHERE user_id = %s AND lower(name) = lower(%s)",
        (user_id, name),
    ).fetchone()


def list_trackers(conn, user_id: int) -> list[dict]:
    return conn.execute(
        "SELECT * FROM trackers WHERE user_id = %s ORDER BY name", (user_id,)
    ).fetchall()


def update_tracker_columns(conn, user_id: int, tracker_id: int, columns: list[dict]) -> dict | None:
    return conn.execute(
        """UPDATE trackers SET columns = %s
           WHERE id = %s AND user_id = %s RETURNING *""",
        (Jsonb(columns), tracker_id, user_id),
    ).fetchone()


def delete_tracker(conn, user_id: int, tracker_id: int) -> bool:
    """Also deletes all its rows (ON DELETE CASCADE)."""
    return conn.execute(
        "DELETE FROM trackers WHERE id = %s AND user_id = %s", (tracker_id, user_id)
    ).rowcount == 1


# ---- rows ---------------------------------------------------------------

def add_row(conn, user_id: int, tracker_id: int, row_data: dict,
            source_text: str | None = None) -> dict:
    """The database refuses the row if tracker_id does not belong to user_id."""
    return conn.execute(
        """INSERT INTO tracker_rows (tracker_id, user_id, row_data, source_text)
           VALUES (%s, %s, %s, %s) RETURNING *""",
        (tracker_id, user_id, Jsonb(row_data), source_text),
    ).fetchone()


def list_rows(conn, user_id: int, tracker_id: int) -> list[dict]:
    return conn.execute(
        """SELECT * FROM tracker_rows WHERE tracker_id = %s AND user_id = %s
           ORDER BY created_at, id""",
        (tracker_id, user_id),
    ).fetchall()


def update_row_data(conn, user_id: int, row_id: int, changes: dict) -> dict | None:
    """Merge `changes` into the row: {"status": "interview"} changes one cell only."""
    return conn.execute(
        """UPDATE tracker_rows SET row_data = row_data || %s
           WHERE id = %s AND user_id = %s RETURNING *""",
        (Jsonb(changes), row_id, user_id),
    ).fetchone()


def delete_row(conn, user_id: int, row_id: int) -> bool:
    return conn.execute(
        "DELETE FROM tracker_rows WHERE id = %s AND user_id = %s", (row_id, user_id)
    ).rowcount == 1
