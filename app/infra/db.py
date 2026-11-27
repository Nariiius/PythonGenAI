"""SQLite connections, transactions and ordered migrations.

One connection is opened per unit of work.  Write transactions use
``BEGIN IMMEDIATE`` so two processes cannot both observe "not committed" and
then insert the same financial result.  Unique constraints remain the final
protection.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from pathlib import Path

from ..domain.clock import utc_now_iso


def open_db(path: Path | str) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(
        str(path),
        timeout=3.0,
        isolation_level=None,
        check_same_thread=False,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA recursive_triggers = ON")
    conn.execute("PRAGMA busy_timeout = 3000")
    conn.execute("PRAGMA synchronous = FULL")
    return conn


def initialize_db(path: Path | str) -> None:
    conn = open_db(path)
    try:
        mode = conn.execute("PRAGMA journal_mode = WAL").fetchone()[0]
        if str(mode).lower() != "wal":
            raise RuntimeError(f"could not enable WAL (got {mode!r})")
        conn.execute("PRAGMA synchronous = FULL")
    finally:
        conn.close()


def _rollback(conn: sqlite3.Connection) -> None:
    with suppress(sqlite3.Error):
        conn.execute("ROLLBACK")


@contextmanager
def write_tx(connect: Callable[[], sqlite3.Connection]) -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        _rollback(conn)
        raise
    finally:
        conn.close()


@contextmanager
def read_tx(connect: Callable[[], sqlite3.Connection]) -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        conn.execute("BEGIN DEFERRED")
        yield conn
        conn.execute("COMMIT")
    except BaseException:
        _rollback(conn)
        raise
    finally:
        conn.close()


def _applied_versions(conn: sqlite3.Connection) -> set[int]:
    row = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name='schema_versions'"
    ).fetchone()
    if row is None:
        return set()
    return {int(r["version"]) for r in conn.execute("SELECT version FROM schema_versions")}


def migrate(connect: Callable[[], sqlite3.Connection], directory: Path) -> int:
    """Apply numbered migrations atomically and return the current version."""
    scripts = sorted(Path(directory).glob("*.sql"), key=lambda p: int(p.name.split("_", 1)[0]))
    conn = connect()
    try:
        applied = _applied_versions(conn)
        for script in scripts:
            version = int(script.name.split("_", 1)[0])
            if version in applied:
                continue
            body = script.read_text(encoding="utf-8")
            applied_at = utc_now_iso(datetime.now(UTC))
            statement = (
                "BEGIN IMMEDIATE;\n"
                + body
                + f"\nINSERT INTO schema_versions(version, applied_at) VALUES ({version}, "
                + f"'{applied_at}');\nCOMMIT;"
            )
            try:
                conn.executescript(statement)
            except BaseException:
                _rollback(conn)
                raise
            applied.add(version)
        return max(applied) if applied else 0
    finally:
        conn.close()
