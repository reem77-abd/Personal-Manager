"""
Google credentials for a user, renewed when they are about to expire.

    creds = get_credentials(conn, user_id, settings)   # google.oauth2.credentials.Credentials

The refresh itself is done by google-auth; we save the new access token
(encrypted) so the next call reuses it.
"""
from datetime import datetime, timedelta, timezone

from google.auth.exceptions import RefreshError, TransportError
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials

from app.google.config import TOKEN_URL, GoogleSettings
from app.google.errors import GoogleError, NotConnected, ReconnectNeeded, ScopeMissing
from app.repositories import google_accounts

# Renew a bit before the real expiry, so a token never dies in the middle of a call.
EARLY_REFRESH = timedelta(minutes=2)


def get_account(conn, user_id: int) -> dict:
    account = google_accounts.get_account(conn, user_id)
    if not account:
        raise NotConnected("Google is not connected for this user")
    return account


def require_scope(account: dict, scope: str) -> None:
    if scope not in (account.get("scopes") or []):
        raise ScopeMissing(f"permission missing: {scope}")


def get_credentials(conn, user_id: int, settings: GoogleSettings,
                    request: Request | None = None, now=None) -> Credentials:
    account = get_account(conn, user_id)
    expires = account.get("token_expires_at")
    creds = Credentials(
        token=account.get("access_token"),
        refresh_token=account.get("refresh_token"),
        token_uri=TOKEN_URL,
        client_id=settings.client_id,
        client_secret=settings.client_secret,
        scopes=account.get("scopes") or None,
        expiry=expires.astimezone(timezone.utc).replace(tzinfo=None) if expires else None,
    )
    now = now or datetime.now(timezone.utc)
    if creds.token and expires and expires - EARLY_REFRESH > now:
        return creds
    if not creds.refresh_token:
        raise ReconnectNeeded("no refresh token stored: connect Google again")
    try:
        creds.refresh(request or Request())
    except RefreshError as exc:
        # invalid_grant: access removed, password changed, or 7-day limit of "Testing" apps
        raise ReconnectNeeded("Google access expired or was removed: connect Google again") from exc
    except TransportError as exc:
        raise GoogleError(f"network error talking to Google: {type(exc).__name__}") from None
    google_accounts.save_tokens(
        conn, user_id,
        google_email=account["google_email"],
        access_token=creds.token,
        refresh_token=creds.refresh_token,
        token_expires_at=creds.expiry.replace(tzinfo=timezone.utc),
        scopes=account.get("scopes") or [],
    )
    return creds
