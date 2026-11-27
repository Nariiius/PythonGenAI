"""Create checksummed SQLite and encrypted-object archives."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import sqlite3
import tempfile
from pathlib import Path

from ..domain.clock import utc_now_iso
from .document_crypto import decrypt_document
from .documents import document_lock


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _database_snapshot(services, destination: Path) -> None:
    source = services.connect()
    target = sqlite3.connect(destination)
    try:
        source.backup(target)
        target.execute("PRAGMA wal_checkpoint(FULL)")
        target.commit()
    finally:
        target.close()
        source.close()


def create_backup(services, output: Path) -> dict:
    output = Path(output).expanduser().absolute()
    if output.exists():
        raise FileExistsError("backup output already exists")
    output.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix=f".{output.name}.staging-", dir=output.parent))
    try:
        with document_lock(services):
            database_path = stage / "database.sqlite3"
            _database_snapshot(services, database_path)
            connection = sqlite3.connect(database_path)
            connection.row_factory = sqlite3.Row
            try:
                integrity = connection.execute("PRAGMA integrity_check").fetchone()[0]
                foreign_keys = connection.execute("PRAGMA foreign_key_check").fetchall()
                if integrity != "ok" or foreign_keys:
                    raise RuntimeError("database snapshot failed integrity checks")
                schema_version = connection.execute(
                    "SELECT MAX(version) FROM schema_versions"
                ).fetchone()[0]
                rows = connection.execute(
                    """SELECT d.document_id,d.owner_user_id,d.object_key,d.key_version,d.status
                       FROM documents d LEFT JOIN document_jobs j USING(document_id)
                       WHERE d.status='active' OR (d.status='staging' AND j.state='staging')
                       ORDER BY d.document_id"""
                ).fetchall()
                counts = {
                    "documents": connection.execute(
                        "SELECT COUNT(*) FROM documents WHERE status='active'"
                    ).fetchone()[0],
                    "ledger": connection.execute("SELECT COUNT(*) FROM ledger").fetchone()[0],
                    "audit_events": connection.execute(
                        "SELECT COUNT(*) FROM audit_events"
                    ).fetchone()[0],
                }
            finally:
                connection.close()

            object_dir = stage / "objects"
            object_dir.mkdir(mode=0o700)
            object_items = []
            for index, row in enumerate(rows):
                try:
                    encrypted = services.objects.get(row["object_key"])
                except Exception:
                    if row["status"] == "active":
                        raise RuntimeError(
                            "backup is missing an active encrypted document"
                        ) from None
                    continue
                decrypt_document(
                    services.extras["document_key"],
                    encrypted,
                    owner_user_id=row["owner_user_id"],
                    document_id=row["document_id"],
                    key_version=row["key_version"],
                )
                relative = f"objects/{index:06d}.blob"
                path = stage / relative
                path.write_bytes(encrypted)
                os.chmod(path, 0o600)
                object_items.append(
                    {
                        "document_id": row["document_id"],
                        "object_key": row["object_key"],
                        "archive_path": relative,
                        "sha256": _sha256(encrypted),
                    }
                )

            manifest = {
                "format_version": 1,
                "created_at": utc_now_iso(services.clock.now()),
                "release_version": services.settings.release_version,
                "schema_version": int(schema_version or 0),
                "database": {
                    "path": "database.sqlite3",
                    "sha256": _sha256(database_path.read_bytes()),
                },
                "document_key_id": _sha256(services.extras["document_key"])[:24],
                "counts": {**counts, "encrypted_objects": len(object_items)},
                "objects": object_items,
            }
            manifest_path = stage / "manifest.json"
            manifest_path.write_text(
                json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n",
                encoding="utf-8",
            )
            os.chmod(manifest_path, 0o600)
            os.chmod(database_path, 0o600)
        os.replace(stage, output)
        return manifest
    except BaseException:
        shutil.rmtree(stage, ignore_errors=True)
        raise
