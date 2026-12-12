"""Tests unitarios del proveedor Bedrock y su fallback local."""

import time
from pathlib import Path

import pytest
from langchain_core.messages import AIMessage

from app.core.config import Settings
from app.core.exceptions import ConfigurationError
from app.providers.bedrock_llm import (
    BEDROCK_STUB_PREFIX,
    BedrockLLMProvider,
    is_bedrock_stub_response,
)


def _settings(**overrides) -> Settings:
    env_file = Path(f"/tmp/.bedrock-{time.time():.6f}.env")
    env_file.touch()
    try:
        return Settings(_env_file=env_file, **overrides)
    finally:
        env_file.unlink(missing_ok=True)


class FakeChatModel:
    def __init__(self, content: str, error: Exception | None = None):
        self.content = content
        self.error = error
        self.calls = []

    def invoke(self, input, config=None, **kwargs):
        self.calls.append({"input": input, "config": config, "kwargs": kwargs})
        if self.error is not None:
            raise self.error
        return AIMessage(content=self.content)

    def bind(self, **kwargs):
        return self


def _provider(**overrides):
    values = dict(
        LLM_PROVIDER="bedrock",
        LLM_BEDROCK_MODEL_ID="meta.llama3-1-8b-instruct-v1:0",
        BEDROCK_STUB_FALLBACK=True,
    )
    values.update(overrides)
    settings = _settings(**values)
    bedrock = FakeChatModel(f"{BEDROCK_STUB_PREFIX}meta.llama3-1-8b-instruct-v1:0")
    fallback = FakeChatModel("respuesta local de Ollama")
    provider = BedrockLLMProvider(
        settings,
        bedrock_factory=lambda: bedrock,
        fallback_factory=lambda: fallback,
    )
    return provider, bedrock, fallback


class TestStubDetection:
    def test_detects_plain_string(self):
        assert is_bedrock_stub_response(
            f"{BEDROCK_STUB_PREFIX}meta.llama3-1-8b-instruct-v1:0"
        )

    def test_detects_message_with_list_content(self):
        response = AIMessage(
            content=[{"type": "text", "text": f"{BEDROCK_STUB_PREFIX}model"}]
        )
        assert is_bedrock_stub_response(response)

    def test_rejects_real_response(self):
        assert not is_bedrock_stub_response(
            AIMessage(content="El ibuprofeno es un antiinflamatorio.")
        )


class TestBedrockLLMProvider:
    def test_missing_model_raises(self):
        provider = BedrockLLMProvider(
            _settings(LLM_PROVIDER="bedrock", LLM_BEDROCK_MODEL_ID="")
        )

        with pytest.raises(ConfigurationError, match="LLM_BEDROCK_MODEL_ID"):
            provider.build()

    def test_build_returns_bedrock_without_fallback(self):
        provider, bedrock, _ = _provider(BEDROCK_STUB_FALLBACK=False)

        model = provider.build()

        assert model is bedrock

    def test_build_returns_fallback_wrapper(self):
        provider, bedrock, _ = _provider()

        model = provider.build()

        assert model is not bedrock
        assert model.bind is not None

    def test_invoke_falls_back_when_stub_detected(self):
        provider, bedrock, fallback = _provider()
        model = provider.build()

        response = model.invoke("Hola")

        assert response.content == "respuesta local de Ollama"
        assert len(bedrock.calls) == 1
        assert len(fallback.calls) == 1

    def test_invoke_returns_real_bedrock_response(self):
        provider, bedrock, fallback = _provider()
        bedrock.content = "El ibuprofeno es un antiinflamatorio."
        model = provider.build()

        response = model.invoke("Hola")

        assert response.content == "El ibuprofeno es un antiinflamatorio."
        assert len(fallback.calls) == 0

    def test_invoke_falls_back_when_bedrock_fails_in_floci(self):
        provider, bedrock, fallback = _provider()
        bedrock.error = ConnectionError("bedrock caído")
        model = provider.build()

        response = model.invoke("Hola")

        assert response.content == "respuesta local de Ollama"
        assert len(fallback.calls) == 1

    def test_invoke_does_not_hide_errors_outside_floci(self):
        provider, bedrock, fallback = _provider(APP_ENV="staging")
        bedrock.error = ConnectionError("bedrock caído")
        model = provider.build()

        with pytest.raises(ConnectionError):
            model.invoke("Hola")

        assert len(fallback.calls) == 0

    def test_fallback_is_built_once(self):
        provider, _, fallback = _provider()
        calls = []
        original_factory = provider._fallback_factory

        def factory():
            calls.append(True)
            return original_factory()

        provider._fallback_factory = factory
        model = provider.build()

        model.invoke("uno")
        model.invoke("dos")

        assert calls == [True]
        assert provider.fallback_model() is fallback
