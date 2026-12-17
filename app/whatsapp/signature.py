"""
Checks that a webhook POST really comes from Meta.

Meta signs every POST with our App Secret:
    X-Hub-Signature-256: sha256=<HMAC-SHA256 of the raw body, key = app secret>
Anybody on the internet can find our ngrok URL and POST fake messages to it
("delete all my events", fake senders...). Without the App Secret they cannot
produce a valid signature, so we reject those requests before reading them.
"""
import hashlib
import hmac


def compute_signature(app_secret: str, raw_body: bytes) -> str:
    digest = hmac.new(app_secret.encode(), raw_body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


def is_valid_signature(app_secret: str, raw_body: bytes, header_value: str | None) -> bool:
    if not app_secret or not header_value:
        return False
    expected = compute_signature(app_secret, raw_body)
    # compare_digest takes the same time whether the first or last character
    # differs, so an attacker cannot guess the signature byte by byte.
    return hmac.compare_digest(expected, header_value.strip())
