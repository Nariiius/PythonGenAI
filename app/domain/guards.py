"""Guards for financial writes, proposals and price availability."""

from __future__ import annotations

import sqlite3

from .types import DomainError


def get_bool(conn: sqlite3.Connection, name: str, default: bool = False) -> bool:
    row = conn.execute("SELECT value FROM settings WHERE name = ?", (name,)).fetchone()
    if row is None:
        return default
    return str(row["value"]).strip().lower() == "true"


def write_paused(conn: sqlite3.Connection) -> bool:
    return get_bool(conn, "write_pause", False)


def price_outage(conn: sqlite3.Connection) -> bool:
    return get_bool(conn, "simulated_price_outage", False)


def require_proposal_not_revoked(revoked_at: str | None) -> None:
    if revoked_at is not None:
        raise DomainError(
            "proposal_revoked", "This proposal was replaced or dismissed. Request a fresh proposal."
        )


def require_writes_allowed(conn: sqlite3.Connection) -> None:
    if write_paused(conn):
        raise DomainError(
            "financial_write_paused",
            "New financial commitments are temporarily paused by the operator.",
            status=503,
            details={"retryable": True},
        )
