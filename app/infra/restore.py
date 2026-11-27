"""Validate and restore a backup into a fresh isolated local database."""

from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import tempfile
from contextlib import suppress
from pathlib import Path

from .backup import _sha256
from .document_crypto import decrypt_document
from .objects import LocalObjectStore

_ARCHIVE_OBJECT = re.compile(r"objects/[0-9]{6}\.blob\Z")
_OBJECT_KEY = re.compile(r"documents/[0-9a-f]{48}\Z")


def _load_archive(archive: Path, document_key: bytes) -> tuple[dict, Path, list[tuple[str, bytes]]]:
    manifest = json.loads((archive / "manifest.json").read_text(encoding="utf-8"))
    if manifest.get("format_version") != 1:
        raise ValueError("unsupported backup format")
    if manifest.get("document_key_id") != _sha256(document_key)[:24]:
        raise ValueError("document key does not match this backup")
    database = manifest.get("database", {})
    if database.get("path") != "database.sqlite3":
        raise ValueError("backup database path is invalid")
    database_path = archive / "database.sqlite3"
    if _sha256(database_path.read_bytes()) != database.get("sha256"):
        raise ValueError("backup database checksum failed")

    connection = sqlite3.connect(f"file:{database_path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        if connection.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("backup database integrity check failed")
        if connection.execute("PRAGMA foreign_key_check").fetchall():
            raise ValueError("backup database foreign-key check failed")
        docs = {
            row["document_id"]: row
            for row in connection.execute(
                "SELECT document_id,owner_user_id,object_key,key_version,status FROM documents"
            )
        }
        active_count = connection.execute(
            "SELECT COUNT(*) FROM documents WHERE status='active'"
        ).fetchone()[0]
        ledger_count = connection.execute("SELECT COUNT(*) FROM ledger").fetchone()[0]
        audit_count = connection.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0]
    finally:
        connection.close()

    objects = []
    seen_paths = set()
    seen_keys = set()
    seen_docs = set()
    for item in manifest.get("objects", []):
        archive_path = item.get("archive_path", "")
        object_key = item.get("object_key", "")
        document_id = item.get("document_id", "")
        if not _ARCHIVE_OBJECT.fullmatch(archive_path) or archive_path in seen_paths:
            raise ValueError("backup object path is invalid")
        if not _OBJECT_KEY.fullmatch(object_key) or object_key in seen_keys:
            raise ValueError("backup object key is invalid")
        if document_id not in docs or document_id in seen_docs:
            raise ValueError("backup object document is invalid")
        row = docs[document_id]
        if row["object_key"] != object_key or row["status"] not in {"active", "staging"}:
            raise ValueError("backup object does not match database metadata")
        ciphertext = (archive / archive_path).read_bytes()
        if _sha256(ciphertext) != item.get("sha256"):
            raise ValueError("backup object checksum failed")
        decrypt_document(
            document_key,
            ciphertext,
            owner_user_id=row["owner_user_id"],
            document_id=document_id,
            key_version=row["key_version"],
        )
        objects.append((object_key, ciphertext))
        seen_paths.add(archive_path)
        seen_keys.add(object_key)
        seen_docs.add(document_id)
    active_keys = {row["object_key"] for row in docs.values() if row["status"] == "active"}
    if not active_keys.issubset(seen_keys):
        raise ValueError("backup is missing an active document object")
    expected = manifest.get("counts", {})
    if (active_count, ledger_count, audit_count, len(objects)) != (
        expected.get("documents"),
        expected.get("ledger"),
        expected.get("audit_events"),
        expected.get("encrypted_objects"),
    ):
        raise ValueError("backup record counts do not match")
    return manifest, database_path, objects


def restore_backup(
    archive: Path,
    *,
    target_data: Path,
    document_key: bytes,
    target_objects=None,
) -> dict:
    archive = Path(archive).expanduser().absolute()
    target_data = Path(target_data).expanduser().absolute()
    database_target = target_data / "app.sqlite3"
    object_dir = target_data / "objects"
    if database_target.exists():
        raise FileExistsError("restore target already contains an application database")
    if object_dir.exists() and any(object_dir.iterdir()):
        raise FileExistsError("restore object directory must be empty")
    if target_data.exists() and any(child != object_dir for child in target_data.iterdir()):
        raise FileExistsError("restore target must be a fresh isolated data directory")

    manifest, database_path, objects = _load_archive(archive, document_key)
    target_data.mkdir(parents=True, exist_ok=True)
    store = target_objects or LocalObjectStore(object_dir)
    parent = target_data.parent
    stage = Path(tempfile.mkdtemp(prefix=f".{target_data.name}.restore-", dir=parent))
    installed_keys: list[str] = []
    try:
        staged_database = stage / "app.sqlite3"
        shutil.copyfile(database_path, staged_database)
        os.chmod(staged_database, 0o600)
        for key, ciphertext in objects:
            store.put(key, ciphertext)
            installed_keys.append(key)
        os.replace(staged_database, database_target)
        check = sqlite3.connect(database_target)
        try:
            if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise RuntimeError("restored database failed integrity check")
            if check.execute("PRAGMA foreign_key_check").fetchall():
                raise RuntimeError("restored database failed foreign-key check")
        finally:
            check.close()
        return {
            "database": str(database_target),
            "objects_restored": len(objects),
            "manifest": manifest,
        }
    except BaseException:
        for key in installed_keys:
            with suppress(Exception):
                store.delete(key)
        if database_target.exists():
            database_target.unlink()
        raise
    finally:
        shutil.rmtree(stage, ignore_errors=True)
