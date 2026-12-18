"""Disconnect Google: revoke our access at Google, then forget the tokens."""
from app.google import oauth
from app.repositories import audit_log, google_accounts


def disconnect_google(conn, user_id: int) -> bool:
    """False if the user had no Google account connected."""
    account = google_accounts.get_account(conn, user_id)
    if not account:
        return False
    # Revoking the refresh token also ends the access token (best effort:
    # even if Google is unreachable, we still delete our copy).
    oauth.revoke(account.get("refresh_token") or account.get("access_token") or "")
    google_accounts.disconnect(conn, user_id)
    audit_log.log(conn, user_id, "user", "google.disconnected", {"email": account["google_email"]})
    return True
