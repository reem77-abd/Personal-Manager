"""
Encrypt / decrypt secrets (Google tokens) before they go into the database.

Uses Fernet (AES + HMAC) from the "cryptography" library. The key lives in
.env as TOKEN_ENCRYPTION_KEY. Create a key ONCE for the whole team with:

    python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"

If the key is lost, stored tokens cannot be read anymore (users just log in
to Google again). Never commit the key to Git.
"""
import os

from cryptography.fernet import Fernet
from dotenv import load_dotenv

load_dotenv()


def _fernet() -> Fernet:
    key = os.environ.get("TOKEN_ENCRYPTION_KEY")
    if not key:
        raise RuntimeError("TOKEN_ENCRYPTION_KEY is missing. Add it to your .env file.")
    return Fernet(key.encode())


def encrypt(text: str | None) -> bytes | None:
    if text is None:
        return None
    return _fernet().encrypt(text.encode("utf-8"))


def decrypt(data: bytes | None) -> str | None:
    if data is None:
        return None
    return _fernet().decrypt(bytes(data)).decode("utf-8")
