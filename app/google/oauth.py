"""
Google sign-in (OAuth 2.0) with Google's official library google-auth-oauthlib.

The library builds the Google URL (with PKCE) and exchanges the code for
tokens. What it does NOT do, and we add around it:

    1. We send the user a link to OUR page  /google/start?t=<start token>
       (signed, says which user it is, valid 30 minutes).
    2. The user presses "Continue with Google" -> redirect to Google with
         state = signed (user id, nonce), valid 10 minutes
       and the nonce in a cookie, so the callback must happen in the SAME
       browser that started. The PKCE verifier is computed from the nonce, so
       we do not need to store it anywhere.
    3. Google sends the browser back to  /google/callback?code=...&state=...
    4. We check state + cookie, let the library exchange the code, read the
       Google email from the (signature-checked) id_token, and save the
       tokens ENCRYPTED (app/repositories/google_accounts).
"""
import logging
import os
from dataclasses import dataclass
from datetime import datetime, timezone

import requests
from google.auth.transport.requests import AuthorizedSession, Request
from google.oauth2 import id_token as google_id_token
from google_auth_oauthlib.flow import Flow

from app.google import signing
from app.google.config import AUTH_URL, REVOKE_URL, TOKEN_URL, GoogleSettings
from app.google.errors import GoogleError

log = logging.getLogger(__name__)

# The user may untick a box on Google's page (or Google adds scopes given
# earlier). oauthlib would then raise "Scope has changed"; we check the
# granted scopes ourselves instead.
os.environ.setdefault("OAUTHLIB_RELAX_TOKEN_SCOPE", "1")

USERINFO_URL = "https://openidconnect.googleapis.com/v1/userinfo"

START_TTL = 30 * 60     # the link sent on WhatsApp works for 30 minutes
STATE_TTL = 10 * 60     # time to finish the Google consent page


@dataclass
class TokenResponse:
    access_token: str
    expires_at: datetime
    refresh_token: str | None
    scopes: list[str]
    email: str | None = None


# ---- step 1: the link we send on WhatsApp --------------------------------

def make_start_link(settings: GoogleSettings, user_id: int) -> str:
    token = signing.sign("google-start", {"u": user_id}, START_TTL)
    return f"{settings.public_base_url}/google/start?t={token}"


def read_start_token(token: str) -> int:
    """User id inside a start token. Raises signing.BadToken."""
    return int(signing.verify("google-start", token)["u"])


# ---- step 2: redirect to Google -------------------------------------------

def _flow(settings: GoogleSettings, nonce: str, state: str | None = None) -> Flow:
    config = {"web": {"client_id": settings.client_id, "client_secret": settings.client_secret,
                      "auth_uri": AUTH_URL, "token_uri": TOKEN_URL,
                      "redirect_uris": [settings.redirect_uri]}}
    # PKCE verifier: a secret only our server can recompute (nonce + our key).
    verifier = signing.derive("pkce", nonce) + signing.derive("pkce2", nonce)   # 86 chars
    return Flow.from_client_config(config, scopes=list(settings.scopes), state=state,
                                   redirect_uri=settings.redirect_uri, code_verifier=verifier)


def build_authorization_url(settings: GoogleSettings, user_id: int) -> tuple[str, str]:
    """Returns (Google URL, nonce). The caller puts the nonce in a cookie."""
    nonce = signing.new_nonce()
    state = signing.sign("google-state", {"u": user_id, "n": nonce}, STATE_TTL)
    url, _ = _flow(settings, nonce).authorization_url(
        state=state,
        access_type="offline",          # we want a refresh token
        prompt="consent",               # ... every time (Google sends it only with consent)
        include_granted_scopes="true",  # keep scopes given earlier (Gmail later)
    )
    return url, nonce


# ---- step 4: the callback -------------------------------------------------

def read_state(state: str) -> tuple[int, str]:
    """(user id, nonce) from the state Google sends back. Raises signing.BadToken."""
    data = signing.verify("google-state", state)
    return int(data["u"]), str(data["n"])


def exchange_code(settings: GoogleSettings, code: str, nonce: str) -> TokenResponse:
    flow = _flow(settings, nonce)
    try:
        flow.fetch_token(code=code)
    except Exception as exc:          # oauthlib errors: invalid_grant, invalid_client, ...
        raise GoogleError(f"Google token error: {getattr(exc, 'error', type(exc).__name__)}") from None
    creds = flow.credentials
    if not creds.refresh_token:
        log.warning("Google sent no refresh token (the access will stop after ~1 hour)")
    return TokenResponse(
        access_token=creds.token,
        expires_at=creds.expiry.replace(tzinfo=timezone.utc),     # google-auth uses naive UTC
        refresh_token=creds.refresh_token,
        scopes=sorted(creds.granted_scopes or creds.scopes or []),
        email=(email_from_id_token(creds.id_token, settings.client_id)
               or email_from_userinfo(creds)),
    )


def email_from_id_token(raw_id_token: str | None, client_id: str) -> str | None:
    """Checks the id_token signature + audience with google-auth, returns the verified email."""
    if not raw_id_token:
        return None
    try:
        # 60 s of tolerance: a PC clock a few seconds off made the check fail
        # ("Token used too early") and the email was lost.
        claims = google_id_token.verify_oauth2_token(raw_id_token, Request(), client_id,
                                                     clock_skew_in_seconds=60)
    except Exception as exc:     # bad token (ValueError) or Google's keys unreachable
        log.warning("id_token not checked: %s", type(exc).__name__)
        return None
    return str(claims["email"]) if claims.get("email") and claims.get("email_verified") else None


def email_from_userinfo(creds) -> str | None:
    """Second way to get the email: ask Google's userinfo endpoint with the new token."""
    try:
        resp = AuthorizedSession(creds).get(USERINFO_URL, timeout=15)
        data = resp.json() if resp.status_code == 200 else {}
    except Exception as exc:
        log.warning("userinfo not read: %s", type(exc).__name__)
        return None
    return str(data["email"]) if data.get("email") and data.get("email_verified") else None


def revoke(token: str, timeout: float = 15.0) -> bool:
    """Tell Google to cancel our access (used when the user disconnects). Best effort."""
    try:
        return requests.post(REVOKE_URL, data={"token": token}, timeout=timeout).status_code == 200
    except requests.RequestException:
        return False
