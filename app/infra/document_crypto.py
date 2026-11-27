"""Authenticated encryption for private document objects."""

from __future__ import annotations

import fcntl
import json
import os
import secrets
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_MAGIC = b"SGD1"
_KEY_BYTES = 32
_NONCE_BYTES = 12


class DocumentCryptoError(ValueError):
    """The encrypted object is malformed or failed authentication."""


def load_or_create_key(secrets_dir: Path, *, version: int = 1) -> bytes:
    if version < 1:
        raise ValueError("key version must be positive")
    secrets_dir.mkdir(parents=True, exist_ok=True)
    path = secrets_dir / f"document-key-v{version}.bin"
    lock_path = secrets_dir / "document-key.lock"
    with lock_path.open("a+b") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            if path.exists():
                key = path.read_bytes()
                if len(key) != _KEY_BYTES:
                    raise DocumentCryptoError("document key has an invalid length")
                os.chmod(path, 0o600)
                return key
            key = secrets.token_bytes(_KEY_BYTES)
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(descriptor, "wb") as handle:
                handle.write(key)
                handle.flush()
                os.fsync(handle.fileno())
            return key
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _associated_data(owner_user_id: str, document_id: str, key_version: int) -> bytes:
    if not owner_user_id or not document_id or key_version < 1:
        raise ValueError("owner, document and positive key version are required")
    return json.dumps(
        ["document-v1", owner_user_id, document_id, key_version], separators=(",", ":")
    ).encode("utf-8")


def encrypt_document(
    key: bytes, plaintext: bytes, *, owner_user_id: str, document_id: str, key_version: int = 1
) -> bytes:
    if len(key) != _KEY_BYTES:
        raise ValueError("AES-256 key must be 32 bytes")
    nonce = secrets.token_bytes(_NONCE_BYTES)
    ciphertext = AESGCM(key).encrypt(
        nonce, plaintext, _associated_data(owner_user_id, document_id, key_version)
    )
    return _MAGIC + nonce + ciphertext


def decrypt_document(
    key: bytes, payload: bytes, *, owner_user_id: str, document_id: str, key_version: int = 1
) -> bytes:
    if len(key) != _KEY_BYTES:
        raise ValueError("AES-256 key must be 32 bytes")
    if len(payload) < len(_MAGIC) + _NONCE_BYTES + 16 or not payload.startswith(_MAGIC):
        raise DocumentCryptoError("encrypted document has an invalid format")
    nonce_start = len(_MAGIC)
    nonce = payload[nonce_start : nonce_start + _NONCE_BYTES]
    ciphertext = payload[nonce_start + _NONCE_BYTES :]
    try:
        return AESGCM(key).decrypt(
            nonce, ciphertext, _associated_data(owner_user_id, document_id, key_version)
        )
    except InvalidTag as exc:
        raise DocumentCryptoError("encrypted document authentication failed") from exc
