"""
Repositories = the only place in the app that writes SQL.

One module per group of tables. Every function:
  * takes an open connection `conn` as first argument (see app/db.py),
  * takes `user_id` and filters on it, so one user can never read or change
    another user's data, even if the LLM is tricked into asking for it,
  * uses %s placeholders, never f-strings, for values (no SQL injection),
  * returns dicts (or a list of dicts), or None when nothing was found,
  * does NOT commit: the caller's `with get_conn()` block does that.
"""
