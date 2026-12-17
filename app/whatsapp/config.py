"""Reads the META_* / WhatsApp settings from .env."""
import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def normalize_phone(number: str) -> str:
    """'+212 6-12 34 56 78' -> '212612345678' (the format Meta uses, "wa_id")."""
    return "".join(ch for ch in number if ch.isdigit())


@dataclass(frozen=True)
class WhatsAppSettings:
    access_token: str
    phone_number_id: str
    app_secret: str
    verify_token: str
    api_version: str = "v26.0"
    # Empty set = everybody may use the bot. With Meta's test number only
    # the (max 5) numbers you registered in the Meta dashboard can write anyway.
    allowed_phones: frozenset[str] = field(default_factory=frozenset)
    timeout_seconds: float = 15.0
    max_retries: int = 2
    # Anti-abuse: messages accepted per user per minute (the rest are ignored)
    max_messages_per_minute: int = 20

    @property
    def base_url(self) -> str:
        return f"https://graph.facebook.com/{self.api_version}"


REQUIRED = ("META_ACCESS_TOKEN", "META_PHONE_NUMBER_ID", "META_APP_SECRET", "META_VERIFY_TOKEN")


def load_settings() -> WhatsAppSettings:
    missing = [name for name in REQUIRED if not os.environ.get(name, "").strip()]
    if missing:
        raise RuntimeError(f"Missing in .env: {', '.join(missing)} (see .env.example)")
    allowed = os.environ.get("ALLOWED_PHONES", "")
    return WhatsAppSettings(
        access_token=os.environ["META_ACCESS_TOKEN"].strip(),
        phone_number_id=os.environ["META_PHONE_NUMBER_ID"].strip(),
        app_secret=os.environ["META_APP_SECRET"].strip(),
        verify_token=os.environ["META_VERIFY_TOKEN"].strip(),
        api_version=os.environ.get("META_API_VERSION", "").strip() or "v26.0",
        allowed_phones=frozenset(
            normalize_phone(p) for p in allowed.split(",") if normalize_phone(p)
        ),
        timeout_seconds=float(os.environ.get("META_TIMEOUT_SECONDS") or 15),
        max_retries=int(os.environ.get("META_MAX_RETRIES") or 2),
        max_messages_per_minute=int(os.environ.get("WHATSAPP_MAX_MESSAGES_PER_MINUTE") or 20),
    )
