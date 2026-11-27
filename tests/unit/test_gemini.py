import json
from types import SimpleNamespace

import pytest
from pydantic import SecretStr

from app.agent.gemini import GeminiFlashTextGenerator, GeminiGenerationError
from app.config import Settings
from app.services import build_services


class FakeModels:
    def __init__(self, response):
        self.response = response
        self.call = None

    def generate_content(self, **kwargs):
        self.call = kwargs
        return self.response


def test_generator_sends_only_the_current_turn_and_approved_reply():
    models = FakeModels(
        SimpleNamespace(
            text="Gold prices can move both ways. Digital gold is not SEBI-regulated.",
            model_version="gemini-test",
            usage_metadata=SimpleNamespace(prompt_token_count=23, candidates_token_count=12),
        )
    )
    generator = GeminiFlashTextGenerator(
        api_key="test-secret",
        model="gemini-test",
        timeout_seconds=3.5,
        max_output_tokens=64,
        client=SimpleNamespace(models=models),
    )

    result = generator.generate(
        message="Is gold safe?",
        approved_reply="Gold prices can move both ways. Digital gold is not SEBI-regulated.",
        intent="gold_qa",
        language="en",
    )

    sent = json.loads(models.call["contents"])
    assert set(sent) == {"message", "approved_reply", "intent", "language"}
    assert sent["message"] == "Is gold safe?"
    assert "test-secret" not in models.call["contents"]
    assert models.call["model"] == "gemini-test"
    assert models.call["config"]["max_output_tokens"] == 64
    assert "tools" not in models.call["config"]
    assert result.text.startswith("Gold prices")
    assert result.model_version == "gemini-test"
    assert result.input_tokens == 23
    assert result.output_tokens == 12


def test_generator_rejects_empty_provider_output():
    models = FakeModels(SimpleNamespace(text="  ", model_version=None, usage_metadata=None))
    generator = GeminiFlashTextGenerator(
        api_key="secret",
        model="gemini-test",
        timeout_seconds=2,
        max_output_tokens=64,
        client=SimpleNamespace(models=models),
    )
    with pytest.raises(GeminiGenerationError):
        generator.generate(message="hi", approved_reply="Hello.", intent="gold_qa", language="en")


def test_gemini_api_key_is_secret_and_model_is_configurable():
    settings = Settings(
        gemini_api_key="never-print-this",
        gemini_model="gemini-test",
        gemini_rate_per_minute=3,
        gemini_global_per_minute=20,
    )
    assert isinstance(settings.gemini_api_key, SecretStr)
    assert "never-print-this" not in repr(settings)
    assert settings.gemini_model == "gemini-test"
    assert settings.gemini_rate_per_minute == 3
    assert settings.gemini_global_per_minute == 20


def test_service_factory_builds_generator_only_when_key_is_configured(settings, monkeypatch):
    from app.agent import gemini

    constructed = {}

    class FakeGenerator:
        def __init__(self, **kwargs):
            constructed.update(kwargs)

        def close(self):
            pass

    monkeypatch.setattr(gemini, "GeminiFlashTextGenerator", FakeGenerator)
    settings.gemini_api_key = SecretStr("api-secret")
    services = build_services(settings)
    try:
        assert isinstance(services.text_generator, FakeGenerator)
        assert constructed["api_key"] == "api-secret"
        assert constructed["model"] == settings.gemini_model
    finally:
        services.logger.close()


def test_generator_close_releases_client():
    class Client:
        models = FakeModels(None)
        closed = False

        def close(self):
            self.closed = True

    client = Client()
    generator = GeminiFlashTextGenerator(
        api_key="secret",
        model="gemini-test",
        timeout_seconds=2,
        max_output_tokens=64,
        client=client,
    )
    generator.close()
    assert client.closed is True
