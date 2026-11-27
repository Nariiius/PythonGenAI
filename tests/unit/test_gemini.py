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


class SequencedModels:
    def __init__(self, outcomes):
        self.outcomes = dict(outcomes)
        self.calls = []

    def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.outcomes[kwargs["model"]]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def make_generator(models, **overrides):
    options = {
        "api_key": "secret",
        "model": "primary",
        "timeout_seconds": 2,
        "max_output_tokens": 400,
        "fallback_models": ("backup", "last"),
        "client": SimpleNamespace(models=models),
    }
    return GeminiFlashTextGenerator(**(options | overrides))


def reply(text):
    return SimpleNamespace(text=text, model_version=None, usage_metadata=None)


def test_busy_primary_model_falls_through_to_the_next_one():
    models = SequencedModels(
        {"primary": RuntimeError("503 PRIVATE"), "backup": reply("Fine answer."), "last": None}
    )
    result = make_generator(models).answer(
        message="Is gold safe?", language="en", facts=["risk: x"], previous_reply=None
    )
    assert result.text == "Fine answer."
    assert result.model_version == "backup"
    assert [call["model"] for call in models.calls] == ["primary", "backup"]


def test_all_models_failing_raises_without_provider_text():
    models = SequencedModels(
        {name: RuntimeError("PRIVATE-BODY") for name in ("primary", "backup", "last")}
    )
    with pytest.raises(GeminiGenerationError) as error:
        make_generator(models).rephrase(message="hi", approved_reply="Hello there.", language="en")
    assert "PRIVATE-BODY" not in str(error.value)
    assert len(models.calls) == 3


def test_answer_sends_facts_language_and_context_without_tools_or_identity():
    models = SequencedModels({"primary": reply("ok")})
    make_generator(models).answer(
        message="why?", language="hinglish", facts=["gst: 3%"], previous_reply="Earlier reply."
    )
    call = models.calls[0]
    sent = json.loads(call["contents"])
    assert sent == {
        "FACTS": ["gst: 3%"],
        "PREVIOUS_ASSISTANT_REPLY": "Earlier reply.",
        "language": "hinglish",
        "user_message": "why?",
    }
    assert "tools" not in call["config"]
    assert call["config"]["thinking_config"] == {"thinking_level": "MINIMAL"}
    assert "secret" not in call["contents"]


def test_a_slow_failure_uses_up_the_budget_so_later_models_are_skipped():
    import time

    class SlowThenFail(SequencedModels):
        def generate_content(self, **kwargs):
            self.calls.append(kwargs)
            time.sleep(0.05)
            raise RuntimeError("timeout")

    models = SlowThenFail({})
    generator = make_generator(models, total_budget_seconds=0.01)
    with pytest.raises(GeminiGenerationError):
        generator.answer(message="hi", language="en", facts=[], previous_reply=None)
    assert [call["model"] for call in models.calls] == ["primary"]
