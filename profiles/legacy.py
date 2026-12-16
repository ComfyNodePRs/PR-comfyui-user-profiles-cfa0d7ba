"""Read-only support for data written by version 1.x."""

from __future__ import annotations

import base64
import hashlib
import secrets

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

from .crypto import CorruptFile

# Fernet tokens start with version byte 0x80 followed by a 64-bit timestamp.
FERNET_PREFIX = b"gAAAA"


def verify_password(password: str, password_hash: str, salt: str) -> bool:
    computed = hashlib.sha256((password + salt).encode("utf-8")).hexdigest()
    return secrets.compare_digest(computed, password_hash)


def file_cipher(password: str, encryption_salt: str) -> Fernet:
    kdf = PBKDF2HMAC(
        algorithm=hashes.SHA256(),
        length=32,
        salt=base64.b64decode(encryption_salt),
        iterations=100_000,
    )
    return Fernet(base64.urlsafe_b64encode(kdf.derive(password.encode("utf-8"))))


def decrypt(cipher: Fernet, token: bytes) -> bytes:
    try:
        return cipher.decrypt(token)
    except InvalidToken:
        raise CorruptFile("Encrypted with a different password or damaged") from None
