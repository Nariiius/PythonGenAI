import json
import sqlite3

import pytest

from app.infra.backup import create_backup
from app.infra.document_crypto import decrypt_document
from app.infra.objects import LocalObjectStore
from app.infra.restore import restore_backup


def test_restore_validates_key_and_restores_database_and_encrypted_objects(
    client, buyer_a, services, tmp_path
):
    uploaded = client.post(
        "/documents",
        headers=buyer_a,
        json={"title": "Restore notes", "text": "Isolated restore fixture.", "synthetic": True},
    ).json()
    archive = tmp_path / "archive"
    create_backup(services, archive)
    target = tmp_path / "restored-data"

    result = restore_backup(
        archive,
        target_data=target,
        document_key=services.extras["document_key"],
    )
    assert result["objects_restored"] == 1
    conn = sqlite3.connect(target / "app.sqlite3")
    conn.row_factory = sqlite3.Row
    try:
        document = conn.execute(
            "SELECT * FROM documents WHERE document_id=?", (uploaded["document_id"],)
        ).fetchone()
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()
    encrypted = LocalObjectStore(target / "objects").get(document["object_key"])
    assert (
        decrypt_document(
            services.extras["document_key"],
            encrypted,
            owner_user_id=document["owner_user_id"],
            document_id=document["document_id"],
            key_version=document["key_version"],
        )
        == b"Isolated restore fixture."
    )

    with pytest.raises(FileExistsError):
        restore_backup(archive, target_data=target, document_key=services.extras["document_key"])


def test_restore_rejects_tampered_objects_before_creating_target(
    client, buyer_a, services, tmp_path
):
    client.post(
        "/documents",
        headers=buyer_a,
        json={"title": "Tamper fixture", "text": "Archive object data.", "synthetic": True},
    )
    archive = tmp_path / "archive"
    create_backup(services, archive)
    manifest = json.loads((archive / "manifest.json").read_text(encoding="utf-8"))
    path = archive / manifest["objects"][0]["archive_path"]
    path.write_bytes(path.read_bytes() + b"tampered")
    target = tmp_path / "restore-target"

    with pytest.raises(ValueError, match="checksum"):
        restore_backup(archive, target_data=target, document_key=services.extras["document_key"])
    assert not target.exists()


def test_restore_rejects_wrong_key_before_creating_target(tmp_path):
    archive = tmp_path / "invalid-archive"
    archive.mkdir()
    (archive / "manifest.json").write_text("{}", encoding="utf-8")
    with pytest.raises(ValueError):
        restore_backup(archive, target_data=tmp_path / "wrong-key", document_key=b"x" * 32)

    assert not (tmp_path / "wrong-key").exists()
