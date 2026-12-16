"""
Apply the SQL files in db/migrations/ to the database, in order.

Usage (from the project root, with the virtualenv active):
    python db/migrate.py

How it works:
  * The table schema_migrations remembers which files were already applied.
  * Files are applied in name order (001_..., 002_..., ...).
  * Each file runs inside its own transaction: if one statement fails,
    nothing from that file is kept, and the script stops.
  * Running it twice is safe: already applied files are skipped.
"""
import os
import sys
from pathlib import Path

import psycopg
from dotenv import load_dotenv

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"


def run_migrations(database_url: str) -> list[str]:
    """Apply every migration that is not applied yet. Returns the new ones."""
    applied_now = []
    with psycopg.connect(database_url) as conn:
        # Bookkeeping table (created the first time only)
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version    TEXT PRIMARY KEY,
                applied_at TIMESTAMPTZ NOT NULL DEFAULT now()
            )
            """
        )
        conn.commit()

        # A lock so that two teammates (or two servers) running this at the
        # same time against the same database cannot apply a file twice.
        # It is released automatically when the connection closes.
        conn.execute("SELECT pg_advisory_lock(424242)")

        done = {row[0] for row in conn.execute("SELECT version FROM schema_migrations")}

        for path in sorted(MIGRATIONS_DIR.glob("*.sql")):
            if path.name in done:
                continue
            print(f"Applying {path.name} ...")
            sql = path.read_text(encoding="utf-8")
            # "with conn.transaction()" = commit if everything works,
            # rollback if anything raises an error.
            with conn.transaction():
                conn.execute(sql)
                conn.execute(
                    "INSERT INTO schema_migrations (version) VALUES (%s)", (path.name,)
                )
            applied_now.append(path.name)
        conn.commit()
    return applied_now


def main() -> None:
    load_dotenv()
    url = os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("DATABASE_URL is missing. Add it to your .env file.")
    new = run_migrations(url)
    print(f"Done. {len(new)} new migration(s) applied." if new else "Database already up to date.")


if __name__ == "__main__":
    main()
