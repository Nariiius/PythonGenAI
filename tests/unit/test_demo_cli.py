import json

from scripts import demo


class _Logger:
    def close(self):
        pass


class _Services:
    logger = _Logger()


def test_gc_cli_reports_batch_result_and_exit_status(monkeypatch, capsys):
    monkeypatch.setattr(demo, "build_services", lambda _settings: _Services())
    monkeypatch.setattr(
        demo,
        "sweep_expired",
        lambda _services, **kwargs: {"has_more": True, "processed": kwargs["limit"]},
    )
    code = demo.main(["gc", "--limit", "7"])
    output = json.loads(capsys.readouterr().out)
    assert code == 2
    assert output == {"has_more": True, "processed": 7}


def test_audit_drain_cli_reports_export_count(monkeypatch, capsys):
    monkeypatch.setattr(demo, "build_services", lambda _settings: _Services())
    monkeypatch.setattr(demo, "drain_outbox", lambda _services, *, limit: limit - 1)
    code = demo.main(["drain-audit", "--limit", "8"])
    assert code == 0
    assert json.loads(capsys.readouterr().out) == {"drained": 7}


def test_backup_cli_reports_published_archive(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(demo, "build_services", lambda _settings: _Services())
    monkeypatch.setattr(
        demo,
        "create_backup",
        lambda _services, _output: {
            "schema_version": 5,
            "counts": {"documents": 2, "encrypted_objects": 2},
        },
    )
    output = tmp_path / "backup"
    assert demo.main(["backup", "--output", str(output)]) == 0
    assert json.loads(capsys.readouterr().out) == {
        "archive": str(output),
        "schema_version": 5,
        "documents": 2,
        "encrypted_objects": 2,
    }


def test_restore_cli_reads_preserved_key_file_without_logging_it(monkeypatch, capsys, tmp_path):
    secrets_dir = tmp_path / "secrets"
    secrets_dir.mkdir()
    key = b"private-document-key-material-32b!"
    (secrets_dir / "document-key-v1.bin").write_bytes(key)
    seen = {}

    def restore(_archive, *, target_data, document_key, target_objects):
        seen["key"] = document_key
        seen["target"] = target_data
        seen["objects"] = target_objects
        return {"database": str(target_data / "app.sqlite3"), "objects_restored": 3}

    monkeypatch.setattr(demo, "restore_backup", restore)
    archive = tmp_path / "archive"
    target = tmp_path / "restore"
    assert (
        demo.main(
            [
                "restore",
                "--input",
                str(archive),
                "--target-data",
                str(target),
                "--secrets-dir",
                str(secrets_dir),
            ]
        )
        == 0
    )
    assert seen == {"key": key, "target": target, "objects": None}
    output = capsys.readouterr().out
    assert json.loads(output) == {"database": str(target / "app.sqlite3"), "objects_restored": 3}
    assert key.decode() not in output
