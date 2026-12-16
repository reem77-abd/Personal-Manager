"""links table (saved URLs)."""
from app.repositories._helpers import update_row

UPDATABLE = {"title", "note", "importance", "status"}


def create_link(conn, user_id: int, url: str, title: str | None = None,
                note: str | None = None, importance: str = "medium",
                source_text: str | None = None) -> dict:
    return conn.execute(
        """INSERT INTO links (user_id, url, title, note, importance, source_text)
           VALUES (%s, %s, %s, %s, %s, %s) RETURNING *""",
        (user_id, url, title, note, importance, source_text),
    ).fetchone()


def get_link(conn, user_id: int, link_id: int) -> dict | None:
    return conn.execute(
        "SELECT * FROM links WHERE id = %s AND user_id = %s", (link_id, user_id)
    ).fetchone()


def list_links(conn, user_id: int, status: str | None = "unread",
               importance: str | None = None) -> list[dict]:
    """Pass status=None / importance=None to not filter on them."""
    return conn.execute(
        """SELECT * FROM links
           WHERE user_id = %s
             AND (%s::text IS NULL OR status = %s)
             AND (%s::text IS NULL OR importance = %s)
           ORDER BY CASE importance WHEN 'high' THEN 1 WHEN 'medium' THEN 2 ELSE 3 END,
                    created_at DESC""",
        (user_id, status, status, importance, importance),
    ).fetchall()


def update_link(conn, user_id: int, link_id: int, **fields) -> dict | None:
    return update_row(conn, "links", link_id, user_id, fields, UPDATABLE)


def delete_link(conn, user_id: int, link_id: int) -> bool:
    return conn.execute(
        "DELETE FROM links WHERE id = %s AND user_id = %s", (link_id, user_id)
    ).rowcount == 1
