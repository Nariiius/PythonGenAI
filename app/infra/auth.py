"""Demo callers, bearer credentials and ownership identity.

Tokens are generated once into app-only files (0600) and only their SHA-256
hashes are stored in SQLite.  The demo credential helper prints them; logs and
verification output never do.
"""

from __future__ import annotations

import fcntl
import hashlib
import os
import secrets
import sqlite3
from collections.abc import Callable
from pathlib import Path

from ..domain.types import Caller, DomainError

BUYER_A_ID = "11111111-1111-4111-8111-111111111111"
BUYER_B_ID = "22222222-2222-4222-8222-222222222222"
OPERATOR_ID = "33333333-3333-4333-8333-333333333333"

BUYER_A_TENANT = "tenant-a"
BUYER_B_TENANT = "tenant-b"
OPERATOR_TENANT = "operator"

CREDENTIAL_FILES = {
    "buyer_a": (BUYER_A_ID, BUYER_A_TENANT, "buyer"),
    "buyer_b": (BUYER_B_ID, BUYER_B_TENANT, "buyer"),
    "operator": (OPERATOR_ID, OPERATOR_TENANT, "operator"),
}

MAX_TOKEN_LENGTH = 256


def _read_or_create(path: Path, factory: Callable[[], bytes]) -> bytes:
    if path.exists():
        return path.read_bytes()
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_bytes()
    with os.fdopen(fd, "wb") as handle:
        data = factory()
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(path, 0o600)
    return data


def load_or_create_secret(secret_dir: Path) -> bytes:
    secret_dir.mkdir(parents=True, exist_ok=True)
    with open(secret_dir / "bootstrap.lock", "a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            return _read_or_create(secret_dir / "app.secret", lambda: secrets.token_bytes(32))
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def load_credentials(secret_dir: Path) -> dict[str, dict[str, str]]:
    result: dict[str, dict[str, str]] = {}
    for name, (user_id, tenant_id, role) in CREDENTIAL_FILES.items():
        path = secret_dir / f"{name}.token"
        if not path.exists():
            continue
        result[name] = {
            "user_id": user_id,
            "tenant_id": tenant_id,
            "role": role,
            "token": path.read_text(encoding="utf-8").strip(),
        }
    return result


def _token_factory() -> bytes:
    return secrets.token_urlsafe(32).encode("ascii")


def seed_demo_callers(
    connect: Callable[[], sqlite3.Connection],
    secret_dir: Path,
    *,
    now_iso: str = "2026-01-01T00:00:00.000Z",
) -> dict[str, dict[str, str]]:
    from .db import write_tx

    secret_dir.mkdir(parents=True, exist_ok=True)
    with open(secret_dir / "bootstrap.lock", "a+", encoding="utf-8") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            tokens: dict[str, str] = {}
            for name in CREDENTIAL_FILES:
                raw = _read_or_create(secret_dir / f"{name}.token", _token_factory)
                tokens[name] = raw.decode("ascii").strip()
            with write_tx(connect) as conn:
                for name, (user_id, tenant_id, role) in CREDENTIAL_FILES.items():
                    digest = hashlib.sha256(tokens[name].encode("utf-8")).hexdigest()
                    conn.execute(
                        """
                        INSERT INTO users(user_id, tenant_id, role, credential_hash, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        ON CONFLICT(user_id) DO UPDATE SET
                            tenant_id=excluded.tenant_id,
                            role=excluded.role,
                            credential_hash=excluded.credential_hash
                        """,
                        (user_id, tenant_id, role, digest, now_iso),
                    )
            return load_credentials(secret_dir)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def open_demo_caller(name: str) -> Caller:
    """Resolve an X-Demo-User name. Only buyers are reachable without a token."""
    entry = CREDENTIAL_FILES.get(name.strip()) if isinstance(name, str) else None
    if entry is None or entry[2] != "buyer":
        raise DomainError(
            "authentication_required",
            "Use X-Demo-User: buyer_a or buyer_b, or send a valid demo bearer token.",
            status=401,
        )
    user_id, tenant_id, role = entry
    return Caller(user_id=user_id, tenant_id=tenant_id, role=role)


def authenticate(token: str, connect: Callable[[], sqlite3.Connection]) -> Caller:
    if not isinstance(token, str) or not token or len(token) > MAX_TOKEN_LENGTH:
        raise DomainError(
            "authentication_required", "A valid demo bearer token is required.", status=401
        )
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    conn = connect()
    try:
        row = conn.execute(
            "SELECT user_id, tenant_id, role FROM users WHERE credential_hash = ?", (digest,)
        ).fetchone()
    finally:
        conn.close()
    if row is None:
        raise DomainError(
            "authentication_required", "A valid demo bearer token is required.", status=401
        )
    return Caller(user_id=row["user_id"], tenant_id=row["tenant_id"], role=row["role"])
