"""
app.google: Google sign-in (OAuth 2.0) and Google Calendar (phase 4), built on
Google's official libraries (google-auth-oauthlib, google-api-python-client).

    config.py           GOOGLE_* settings from .env, scopes, Google URLs
    signing.py          small signed tokens (start link, OAuth state)
    oauth.py            sign-in flow around google-auth-oauthlib (state, cookie, PKCE)
    tokens.py           Credentials for a user (renewed + saved when needed)
    calendar_client.py  Calendar API via google-api-python-client, free slots
    calendar_sync.py    Google <-> our events table
    today.py            "what do I have today?" text for WhatsApp
    disconnect.py       revoke + forget the tokens
    web.py              /google/start and /google/callback pages (Flask blueprint)
"""
from app.google.config import GoogleSettings, google_configured, load_settings
from app.google.errors import GoogleError, NotConnected, ReconnectNeeded, ScopeMissing
