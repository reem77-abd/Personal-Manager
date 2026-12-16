"""agent_runs table (state of the agent loop)."""
from psycopg.types.json import Jsonb


def start_run(conn, user_id: int, goal: str, step_budget: int = 8) -> dict:
    return conn.execute(
        """INSERT INTO agent_runs (user_id, goal, step_budget)
           VALUES (%s, %s, %s) RETURNING *""",
        (user_id, goal, step_budget),
    ).fetchone()


def get_run(conn, user_id: int, run_id: int) -> dict | None:
    return conn.execute(
        "SELECT * FROM agent_runs WHERE id = %s AND user_id = %s", (run_id, user_id)
    ).fetchone()


def add_step(conn, user_id: int, run_id: int, step: dict) -> dict | None:
    """
    Append one step to the run and count it.
    Returns None when the budget is already used up (or the run is not
    running anymore): the agent loop must then stop.
    """
    return conn.execute(
        """UPDATE agent_runs
           SET steps = steps || %s, steps_used = steps_used + 1
           WHERE id = %s AND user_id = %s
             AND status = 'running' AND steps_used < step_budget
           RETURNING *""",
        (Jsonb([step]), run_id, user_id),
    ).fetchone()


def finish_run(conn, user_id: int, run_id: int, status: str,
               final_answer: str | None = None, error: str | None = None) -> dict | None:
    """status: 'done', 'failed', 'budget_exceeded' or 'waiting_user'."""
    return conn.execute(
        """UPDATE agent_runs
           SET status = %s, final_answer = %s, error = %s,
               finished_at = CASE WHEN %s = 'waiting_user' THEN NULL ELSE now() END
           WHERE id = %s AND user_id = %s RETURNING *""",
        (status, final_answer, error, status, run_id, user_id),
    ).fetchone()
