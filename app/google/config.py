"""
Google settings, read from .env.

    GOOGLE_CLIENT_ID=....apps.googleusercontent.com   # OAuth client of type "Web application"
    GOOGLE_CLIENT_SECRET=...
    PUBLIC_BASE_URL=https://<your-dev-domain>.ngrok-free.dev   # your ngrok URL, no "/" at the end
    GOOGLE_SCOPES=                                     # empty = only what phase 4 needs

The redirect URI is PUBLIC_BASE_URL + "/google/callback". It must be added,
character for character, in Google Cloud > Clients > your client >
"Authorized redirect URIs" (each teammate adds their own ngrok URL).
"""
import os
from dataclasses import dataclass

from dotenv import load_dotenv

load_dotenv()

CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events"
# Least privilege: ask only for what is used now. Gmail and Drive scopes are
# added in their own phases (Google keeps the old ones: include_granted_scopes).
DEFAULT_SCOPES = ("openid", "email", CALENDAR_SCOPE)

AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"
REVOKE_URL = "https://oauth2.googleapis.com/revoke"


@dataclass(frozen=True)
class GoogleSettings:
    client_id: str
    client_secret: str
    public_base_url: str
    scopes: tuple[str, ...] = DEFAULT_SCOPES
    max_retries: int = 2

    @property
    def redirect_uri(self) -> str:
        return f"{self.public_base_url}/google/callback"


REQUIRED = ("GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "PUBLIC_BASE_URL")


def google_configured() -> bool:
    return all(os.environ.get(name, "").strip() for name in REQUIRED)


def load_settings() -> GoogleSettings:
    missing = [name for name in REQUIRED if not os.environ.get(name, "").strip()]
    if missing:
        raise RuntimeError(f"Missing in .env: {', '.join(missing)} (see .env.example)")
    base = os.environ["PUBLIC_BASE_URL"].strip().rstrip("/")
    if not base.startswith("https://"):
        raise RuntimeError("PUBLIC_BASE_URL must start with https:// (your ngrok URL)")
    scopes = tuple(os.environ.get("GOOGLE_SCOPES", "").split()) or DEFAULT_SCOPES
    return GoogleSettings(
        client_id=os.environ["GOOGLE_CLIENT_ID"].strip(),
        client_secret=os.environ["GOOGLE_CLIENT_SECRET"].strip(),
        public_base_url=base,
        scopes=scopes,
        max_retries=int(os.environ.get("GOOGLE_MAX_RETRIES") or 2),
    )
