"""Key management and the encrypted file format.

Every protected profile owns an X25519 key pair. The public key is stored in the
clear, so files can be locked without the password (for example after a crash).
The private key is wrapped with AES-256-GCM under a scrypt key derived from the
password, so changing the password never touches the encrypted files.

File layout: MAGIC (8) | ephemeral public key (32) | AES-256-GCM chunks.
Each chunk nonce carries a counter and a "last chunk" flag, which makes
reordering and truncation detectable.
"""

from __future__ import annotations

import base64
import hashlib
import os
import threading
import unicodedata
from typing import BinaryIO

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

MAGIC = b"CUPFILE2"
KEY_SIZE = 32
TAG_SIZE = 16
HEADER_SIZE = len(MAGIC) + KEY_SIZE
CHUNK_SIZE = 1024 * 1024

SCRYPT_N = 2**17
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_MAX_MEMORY = 256 * 1024 * 1024

# scrypt needs 128 MiB per call, so concurrent attempts must not pile up.
_scrypt_lock = threading.Lock()


class WrongPassword(Exception):
    pass


class CorruptFile(Exception):
    pass


def b64encode(data: bytes) -> str:
    return base64.b64encode(data).decode("ascii")


def b64decode(data: str) -> bytes:
    return base64.b64decode(data, validate=True)


def _password_key(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    normalized = unicodedata.normalize("NFC", password).encode("utf-8")
    with _scrypt_lock:
        return hashlib.scrypt(
            normalized, salt=salt, n=n, r=r, p=p, maxmem=SCRYPT_MAX_MEMORY, dklen=KEY_SIZE
        )


def generate_private_key() -> bytes:
    return X25519PrivateKey.generate().private_bytes_raw()


def public_key_of(private_key: bytes) -> bytes:
    return X25519PrivateKey.from_private_bytes(private_key).public_key().public_bytes_raw()


def wrap_private_key(private_key: bytes, password: str) -> dict:
    salt = os.urandom(16)
    nonce = os.urandom(12)
    key = _password_key(password, salt, SCRYPT_N, SCRYPT_R, SCRYPT_P)
    return {
        "kdf": "scrypt",
        "n": SCRYPT_N,
        "r": SCRYPT_R,
        "p": SCRYPT_P,
        "salt": b64encode(salt),
        "nonce": b64encode(nonce),
        "private_key": b64encode(AESGCM(key).encrypt(nonce, private_key, public_key_of(private_key))),
    }


def unwrap_private_key(wrapped: dict, public_key: bytes, password: str) -> bytes:
    key = _password_key(
        password, b64decode(wrapped["salt"]), wrapped["n"], wrapped["r"], wrapped["p"]
    )
    try:
        return AESGCM(key).decrypt(
            b64decode(wrapped["nonce"]), b64decode(wrapped["private_key"]), public_key
        )
    except InvalidTag:
        raise WrongPassword() from None


def _file_key(shared_secret: bytes, ephemeral_public: bytes, recipient_public: bytes) -> bytes:
    return HKDF(
        algorithm=hashes.SHA256(),
        length=KEY_SIZE,
        salt=ephemeral_public + recipient_public,
        info=b"comfyui-user-profiles file v2",
    ).derive(shared_secret)


def _nonce(counter: int, last: bool) -> bytes:
    return counter.to_bytes(11, "big") + (b"\x01" if last else b"\x00")


def _read_exactly(stream: BinaryIO, size: int) -> bytes:
    parts = []
    while size > 0:
        part = stream.read(size)
        if not part:
            break
        parts.append(part)
        size -= len(part)
    return b"".join(parts)


def encrypt_stream(source: BinaryIO, target: BinaryIO, recipient_public: bytes) -> None:
    ephemeral = X25519PrivateKey.generate()
    ephemeral_public = ephemeral.public_key().public_bytes_raw()
    shared = ephemeral.exchange(X25519PublicKey.from_public_bytes(recipient_public))
    cipher = AESGCM(_file_key(shared, ephemeral_public, recipient_public))

    header = MAGIC + ephemeral_public
    target.write(header)
    counter = 0
    chunk = _read_exactly(source, CHUNK_SIZE)
    while True:
        following = _read_exactly(source, CHUNK_SIZE)
        last = not following
        target.write(cipher.encrypt(_nonce(counter, last), chunk, header))
        if last:
            return
        chunk = following
        counter += 1


def decrypt_stream(source: BinaryIO, target: BinaryIO, private_key: bytes) -> None:
    header = _read_exactly(source, HEADER_SIZE)
    if len(header) != HEADER_SIZE or not header.startswith(MAGIC):
        raise CorruptFile("Unknown file format")

    key = X25519PrivateKey.from_private_bytes(private_key)
    ephemeral_public = header[len(MAGIC):]
    try:
        shared = key.exchange(X25519PublicKey.from_public_bytes(ephemeral_public))
    except ValueError:
        raise CorruptFile("Invalid file header") from None
    cipher = AESGCM(_file_key(shared, ephemeral_public, public_key_of(private_key)))

    counter = 0
    chunk = _read_exactly(source, CHUNK_SIZE + TAG_SIZE)
    while True:
        following = _read_exactly(source, CHUNK_SIZE + TAG_SIZE)
        last = not following
        try:
            target.write(cipher.decrypt(_nonce(counter, last), chunk, header))
        except (InvalidTag, ValueError):
            raise CorruptFile("Wrong key or damaged file") from None
        if last:
            return
        chunk = following
        counter += 1
