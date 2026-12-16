"""
google_accounts table. Tokens are encrypted here, right before they are
saved, and decrypted right after they are read. The rest of the app only
sees plain tokens and never has to think about encryption.
"""
from datetime import datetime

from app import crypto


def _decrypt_row(row: dict | None) -> dict | None:
    if row is None:
        return None
    row = dict(row)
    row["access_token"] = crypto.decrypt(row.pop("access_token_enc"))
    row["refresh_token"] = crypto.decrypt(row.pop("refresh_token_enc"))
    return row


def save_tokens(conn, user_id: int, google_email: str, access_token: str,
                refresh_token: str | None, token_expires_at: datetime,
                scopes: list[str]) -> dict:
    """
    Insert, or update if the user already connected Google before ("upsert").
    Google only sends a refresh_token the first time, so if it is None we
    keep the old one (COALESCE).
    """
    row = conn.execute(
        """INSERT INTO google_accounts
               (user_id, google_email, access_token_enc, refresh_token_enc,
                token_expires_at, scopes)
           VALUES (%s, %s, %s, %s, %s, %s)
           ON CONFLICT (user_id) DO UPDATE SET
               google_email      = EXCLUDED.google_email,
               access_token_enc  = EXCLUDED.access_token_enc,
               refresh_token_enc = COALESCE(EXCLUDED.refresh_token_enc,
                                            google_accounts.refresh_token_enc),
               token_expires_at  = EXCLUDED.token_expires_at,
               scopes            = EXCLUDED.scopes
           RETURNING *""",
        (user_id, google_email, crypto.encrypt(access_token),
         crypto.encrypt(refresh_token), token_expires_at, scopes),
    ).fetchone()
    return _decrypt_row(row)


def get_account(conn, user_id: int) -> dict | None:
    """Returns the row with plain 'access_token' and 'refresh_token' keys."""
    row = conn.execute(
        "SELECT * FROM google_accounts WHERE user_id = %s", (user_id,)
    ).fetchone()
    return _decrypt_row(row)


def set_gmail_history_id(conn, user_id: int, history_id: str) -> None:
    conn.execute(
        "UPDATE google_accounts SET gmail_history_id = %s WHERE user_id = %s",
        (history_id, user_id),
    )


def disconnect(conn, user_id: int) -> bool:
    return conn.execute(
        "DELETE FROM google_accounts WHERE user_id = %s", (user_id,)
    ).rowcount == 1
