"""Small shared helper for UPDATE statements."""
from psycopg import sql


def update_row(conn, table: str, row_id: int, user_id: int,
               fields: dict, allowed: set[str]) -> dict | None:
    """
    UPDATE <table> SET <fields> WHERE id = row_id AND user_id = user_id.

    Only column names listed in `allowed` can be changed. Column names cannot
    be sent as %s parameters, so we build them with psycopg.sql.Identifier,
    which quotes them safely. Returns the updated row, or None if the row
    does not exist or belongs to another user.
    """
    unknown = set(fields) - allowed
    if unknown:
        raise ValueError(f"Cannot update column(s) {sorted(unknown)} on {table}")
    if not fields:
        raise ValueError("Nothing to update")

    set_part = sql.SQL(", ").join(
        sql.SQL("{} = %s").format(sql.Identifier(name)) for name in fields
    )
    query = sql.SQL("UPDATE {} SET {} WHERE id = %s AND user_id = %s RETURNING *").format(
        sql.Identifier(table), set_part
    )
    return conn.execute(query, [*fields.values(), row_id, user_id]).fetchone()
