"""
Clean-up job: removes data we do not want to keep.

  * conversations older than 24 hours (we only keep short-term chat memory)
  * pending_actions whose expiry time has passed (the real history of what
    happened is in audit_log, so nothing important is lost)

Run it by hand from the project root:
    python -m app.jobs.purge
Later, the scheduler (phase 8) will call run_purge() every hour.
"""
from app.db import get_conn


def purge_old_conversations(conn, max_age_hours: int = 24) -> int:
    return conn.execute(
        "DELETE FROM conversations WHERE created_at < now() - make_interval(hours => %s)",
        (max_age_hours,),
    ).rowcount


def purge_expired_pending_actions(conn) -> int:
    return conn.execute(
        "DELETE FROM pending_actions WHERE expires_at < now()"
    ).rowcount


def run_purge(conn) -> dict:
    result = {
        "conversations_deleted": purge_old_conversations(conn),
        "pending_actions_deleted": purge_expired_pending_actions(conn),
    }
    if any(result.values()):
        # Imported here to keep this file easy to read at the top
        from app.repositories import audit_log
        audit_log.log(conn, None, "system", "purge.done", result)
    return result


if __name__ == "__main__":
    with get_conn() as conn:
        print(run_purge(conn))
