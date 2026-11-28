"""Request fingerprints and durable replay records.

Key material is HMACed with an app-lifetime secret before it touches SQLite or
logs.  A replayed request returns the original stored result; the same key
with a different payload is a 409.
"""

from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from ..domain.types import Caller, DomainError


@dataclass(frozen=True)
class ReplayIntent:
    owner_user_id: str
    operation: str
    key_digest: str
    request_digest: str
    explicit: bool
    scope_kind: str | None = None
    scope_id: str | None = None
    prior_request_digest: str | None = None


@dataclass(frozen=True)
class StoredResponse:
    http_status: int
    payload: dict[str, Any]


def _canonical(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _canonical(item) for key, item in sorted(value.items())}
    if isinstance(value, list | tuple):
        return [_canonical(item) for item in value]
    return value


def canonical_json(payload: dict[str, Any]) -> str:
    return json.dumps(
        _canonical(payload), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def _digest(secret: bytes, material: str) -> str:
    return hmac.new(secret, material.encode("utf-8"), hashlib.sha256).hexdigest()


def build_intent(
    caller: Caller,
    operation: str,
    key: str | None,
    payload: dict[str, Any],
    fallback: str,
    *,
    secret: bytes,
    scope_kind: str | None = None,
    scope_id: str | None = None,
    prior_payload: dict[str, Any] | None = None,
) -> ReplayIntent:
    explicit = key is not None
    material = f"explicit:{key}" if explicit else f"fallback:{fallback}"
    return ReplayIntent(
        owner_user_id=caller.user_id,
        operation=operation,
        key_digest=_digest(secret, material),
        request_digest=_digest(secret, canonical_json(payload)),
        explicit=explicit,
        scope_kind=scope_kind,
        scope_id=scope_id,
        prior_request_digest=(
            _digest(secret, canonical_json(prior_payload)) if prior_payload is not None else None
        ),
    )


def namespace_fallback(intent: ReplayIntent, scope: str, *, secret: bytes) -> ReplayIntent:
    if intent.explicit:
        return intent
    return replace(intent, key_digest=_digest(secret, f"scoped:{intent.key_digest}:{scope}"))


def find_replay(
    conn, intent: ReplayIntent, now: datetime, *, include_expired: bool = False
) -> StoredResponse | None:
    row = conn.execute(
        """
        SELECT request_digest, http_status, response_json, expires_at, erased
        FROM idempotency_records
        WHERE owner_user_id = ? AND operation = ? AND key_digest = ?
        """,
        (intent.owner_user_id, intent.operation, intent.key_digest),
    ).fetchone()
    if row is None:
        return None
    if row["expires_at"] is not None and not include_expired:
        expires = datetime.fromisoformat(str(row["expires_at"]).replace("Z", "+00:00"))
        if expires <= now:
            return None
    if row["request_digest"] not in (intent.request_digest, intent.prior_request_digest):
        raise DomainError(
            "idempotency_mismatch",
            "This Idempotency-Key was already used with different request data.",
            status=409,
        )
    if int(row["erased"]) == 1:
        raise DomainError(
            "replay_erased",
            "The original response for this request was deleted.",
            status=410,
        )
    if row["response_json"] is None:
        return None
    return StoredResponse(
        http_status=int(row["http_status"]), payload=json.loads(row["response_json"])
    )


def save_result(
    conn,
    intent: ReplayIntent,
    payload: dict[str, Any],
    now: datetime,
    *,
    http_status: int = 200,
    expires_at: datetime | None = None,
    retryable: bool = False,
) -> None:
    conn.execute(
        """
        DELETE FROM idempotency_records
        WHERE owner_user_id = ? AND operation = ? AND key_digest = ?
          AND (expires_at <= ? OR (response_json IS NULL AND erased = 0 AND request_digest = ?))
        """,
        (
            intent.owner_user_id,
            intent.operation,
            intent.key_digest,
            now.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            intent.request_digest,
        ),
    )
    conn.execute(
        """
        INSERT INTO idempotency_records(
            owner_user_id, operation, key_digest, request_digest, http_status,
            response_json, created_at, expires_at, scope_kind, scope_id, erased
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
        """,
        (
            intent.owner_user_id,
            intent.operation,
            intent.key_digest,
            intent.request_digest,
            http_status,
            None
            if retryable
            else json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")),
            now.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            expires_at.astimezone(UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")
            if expires_at
            else None,
            intent.scope_kind,
            intent.scope_id,
        ),
    )


def apply_replay(payload: dict[str, Any]) -> dict[str, Any]:
    return {**payload, "idempotent_replay": True}


def erase_scope(conn, *, scope_kind: str, scope_id: str) -> int:
    rows = conn.execute(
        """
        SELECT owner_user_id, operation, key_digest FROM idempotency_records
        WHERE scope_kind = ? AND scope_id = ? AND erased = 0
        """,
        (scope_kind, scope_id),
    ).fetchall()
    for row in rows:
        conn.execute(
            """
            UPDATE idempotency_records
            SET erased = 1, response_json = NULL
            WHERE owner_user_id = ? AND operation = ? AND key_digest = ?
            """,
            (row["owner_user_id"], row["operation"], row["key_digest"]),
        )
    return len(rows)
