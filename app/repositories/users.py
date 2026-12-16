"""users table."""
from psycopg import sql

UPDATABLE = {"name", "timezone", "language", "brief_enabled", "brief_time",
             "dashboard_password_hash"}


def create_user(conn, phone: str, name: str | None = None,
                timezone: str = "Africa/Casablanca", language: str = "en") -> dict:
    return conn.execute(
        """INSERT INTO users (phone, name, timezone, language)
           VALUES (%s, %s, %s, %s) RETURNING *""",
        (phone, name, timezone, language),
    ).fetchone()


def get_user(conn, user_id: int) -> dict | None:
    return conn.execute("SELECT * FROM users WHERE id = %s", (user_id,)).fetchone()


def get_user_by_phone(conn, phone: str) -> dict | None:
    return conn.execute("SELECT * FROM users WHERE phone = %s", (phone,)).fetchone()


def get_or_create_user(conn, phone: str, name: str | None = None) -> dict:
    """Used by the WhatsApp webhook: first message from a number creates the user."""
    user = get_user_by_phone(conn, phone)
    return user if user else create_user(conn, phone, name)


def update_user(conn, user_id: int, **fields) -> dict | None:
    # users has no user_id column, so the "owner" of the row is the row itself.
    unknown = set(fields) - UPDATABLE
    if unknown:
        raise ValueError(f"Cannot update column(s) {sorted(unknown)} on users")
    set_part = sql.SQL(", ").join(sql.SQL("{} = %s").format(sql.Identifier(k)) for k in fields)
    query = sql.SQL("UPDATE users SET {} WHERE id = %s RETURNING *").format(set_part)
    return conn.execute(query, [*fields.values(), user_id]).fetchone()


def list_users_with_brief_enabled(conn) -> list[dict]:
    """For the scheduler: who should get a morning brief."""
    return conn.execute(
        "SELECT * FROM users WHERE brief_enabled ORDER BY id"
    ).fetchall()


def delete_user(conn, user_id: int) -> bool:
    """Deletes the user AND all their data (ON DELETE CASCADE)."""
    return conn.execute("DELETE FROM users WHERE id = %s", (user_id,)).rowcount == 1
