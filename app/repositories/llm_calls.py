"""llm_calls table (token and cost log of every LLM call). Append-only."""
from datetime import datetime
from decimal import Decimal


def log_call(conn, *, provider: str, model: str, purpose: str, status: str,
             user_id: int | None = None, attempt: int = 1,
             input_tokens: int = 0, output_tokens: int = 0,
             cost_usd: float | Decimal = 0, latency_ms: int = 0,
             error: str | None = None) -> dict:
    """status is 'ok' or 'error'. Never pass prompt or answer text here."""
    return conn.execute(
        """INSERT INTO llm_calls (user_id, provider, model, purpose, attempt, status,
                                  input_tokens, output_tokens, cost_usd, latency_ms, error)
           VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING *""",
        (user_id, provider, model, purpose, attempt, status,
         input_tokens, output_tokens, cost_usd, latency_ms,
         (error or "")[:500] or None),     # keep error messages short
    ).fetchone()


def total_cost_since(conn, since: datetime, user_id: int | None = None) -> Decimal:
    """
    Money spent since `since`. With user_id: only that user.
    Without user_id: the whole app (used for the daily budget).
    """
    if user_id is None:
        row = conn.execute(
            "SELECT COALESCE(SUM(cost_usd), 0) AS total FROM llm_calls WHERE created_at >= %s",
            (since,),
        ).fetchone()
    else:
        row = conn.execute(
            """SELECT COALESCE(SUM(cost_usd), 0) AS total FROM llm_calls
               WHERE created_at >= %s AND user_id = %s""",
            (since, user_id),
        ).fetchone()
    return row["total"]


def usage_by_purpose(conn, since: datetime) -> list[dict]:
    """One line per (purpose, model): calls, tokens and cost. For the dashboard."""
    return conn.execute(
        """SELECT purpose, model,
                  COUNT(*)                                  AS calls,
                  COUNT(*) FILTER (WHERE status = 'error')  AS errors,
                  SUM(input_tokens)                         AS input_tokens,
                  SUM(output_tokens)                        AS output_tokens,
                  SUM(cost_usd)                             AS cost_usd
           FROM llm_calls WHERE created_at >= %s
           GROUP BY purpose, model
           ORDER BY cost_usd DESC, calls DESC""",
        (since,),
    ).fetchall()
