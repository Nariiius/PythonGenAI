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
