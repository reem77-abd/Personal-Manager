"""
Small signed tokens for the OAuth flow, so we need no extra database table.

A token is  base64(json payload) + "." + base64(HMAC-SHA256 signature).
Nobody can change the payload (for example the user id) without breaking the
signature, and every token has an expiry time and a purpose, so a "start"
token cannot be used as a "state" token.

The HMAC key is derived from TOKEN_ENCRYPTION_KEY (already shared by the team),
so there is no new secret to manage.
"""
import base64
import hashlib
import hmac
import json
import os
import time


class BadToken(Exception):
    pass


def _key(purpose: str) -> bytes:
    secret = os.environ.get("TOKEN_ENCRYPTION_KEY")
    if not secret:
        raise RuntimeError("TOKEN_ENCRYPTION_KEY is missing. Add it to your .env file.")
    return hmac.new(secret.encode(), f"pm-signing:{purpose}".encode(), hashlib.sha256).digest()


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def sign(purpose: str, payload: dict, ttl_seconds: int, now=time.time) -> str:
    body = dict(payload, exp=int(now()) + ttl_seconds)
    raw = _b64(json.dumps(body, separators=(",", ":"), sort_keys=True).encode())
    sig = _b64(hmac.new(_key(purpose), raw.encode(), hashlib.sha256).digest())
    return f"{raw}.{sig}"


def verify(purpose: str, token: str, now=time.time) -> dict:
    """Returns the payload, or raises BadToken (bad format, bad signature, expired)."""
    try:
        raw, sig = (token or "").split(".")
        expected = _b64(hmac.new(_key(purpose), raw.encode(), hashlib.sha256).digest())
        if not hmac.compare_digest(sig, expected):
            raise BadToken("bad signature")
        payload = json.loads(_unb64(raw))
    except (ValueError, TypeError) as exc:
        raise BadToken("malformed token") from exc
    if not isinstance(payload, dict) or payload.get("exp", 0) < now():
        raise BadToken("expired")
    return payload


def derive(purpose: str, value: str) -> str:
    """A secret value computed from another one (used for the PKCE verifier)."""
    return _b64(hmac.new(_key(purpose), value.encode(), hashlib.sha256).digest())


def new_nonce() -> str:
    import secrets
    return secrets.token_urlsafe(24)
