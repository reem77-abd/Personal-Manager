"""
Database connection helper.

Every part of the app gets a connection like this:

    from app.db import get_conn
    from app.repositories import events

    with get_conn() as conn:
        events.create_event(conn, user_id=1, title="Exam", starts_at=...)
    # leaving the "with" block COMMITS; an exception ROLLS BACK.

Repository functions never commit by themselves. The caller decides when the
work is finished, so several writes can be grouped into one transaction
(for example: execute a pending action + write the audit log line).
"""
import os
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from dotenv import load_dotenv

load_dotenv()


def get_database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL is missing. Add it to your .env file.")
    return url


def connect(url: str | None = None) -> psycopg.Connection:
    """Open a new connection. Rows come back as dicts: row["title"]."""
    conn = psycopg.connect(url or get_database_url(), row_factory=dict_row)
    # Work in UTC inside the database. Convert to the user's timezone only
    # when showing a time to the user.
    conn.execute("SET TIME ZONE 'UTC'")
    return conn


@contextmanager
def get_conn(url: str | None = None):
    """Connection that commits on success, rolls back on error, then closes."""
    conn = connect(url)
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

# Note for later (Flask phase): opening one connection per request is fine for
# a course project. If it gets slow, switch to psycopg_pool.ConnectionPool here,
# and nothing else in the app has to change.
