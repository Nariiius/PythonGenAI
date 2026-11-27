import hashlib
import json

import pytest

from app.infra.backup import create_backup


def test_backup_contains_consistent_database_manifest_and_ciphertext(
    client, buyer_a, services, tmp_path
):
    uploaded = client.post(
        "/documents",
        headers=buyer_a,
        json={"title": "Backup notes", "text": "Encrypted archive fixture.", "synthetic": True},
    ).json()
    conn = services.connect()
    try:
        original_key = conn.execute(
            "SELECT object_key FROM documents WHERE document_id=?", (uploaded["document_id"],)
        ).fetchone()["object_key"]
    finally:
        conn.close()
    ciphertext = services.objects.get(original_key)

    target = tmp_path / "archive"
    manifest = create_backup(services, target)
    persisted = json.loads((target / "manifest.json").read_text(encoding="utf-8"))
    item = persisted["objects"][0]
    assert manifest == persisted
    assert item["document_id"] == uploaded["document_id"]
    assert item["object_key"] == original_key
    assert (target / item["archive_path"]).read_bytes() == ciphertext
    assert item["sha256"] == hashlib.sha256(ciphertext).hexdigest()
    assert (
        persisted["database"]["sha256"]
        == hashlib.sha256((target / "database.sqlite3").read_bytes()).hexdigest()
    )
    assert (
        persisted["document_key_id"]
        == hashlib.sha256(services.extras["document_key"]).hexdigest()[:24]
    )
    with pytest.raises(FileExistsError):
        create_backup(services, target)


def test_backup_missing_active_blob_fails_without_publishing(client, buyer_a, services, tmp_path):
    uploaded = client.post(
        "/documents",
        headers=buyer_a,
        json={"title": "Missing blob", "text": "Must be recoverable.", "synthetic": True},
    ).json()
    conn = services.connect()
    try:
        key = conn.execute(
            "SELECT object_key FROM documents WHERE document_id=?", (uploaded["document_id"],)
        ).fetchone()["object_key"]
    finally:
        conn.close()
    services.objects.delete(key)
    output = tmp_path / "incomplete"
    with pytest.raises(RuntimeError, match="missing an active"):
        create_backup(services, output)
    assert not output.exists()
    assert not list(tmp_path.glob(".incomplete.staging-*"))
