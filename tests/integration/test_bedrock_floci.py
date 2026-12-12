"""Tests de integración de Bedrock Runtime contra Floci."""

import os

import pytest
from langchain_core.messages import AIMessage

from app.core.config import Settings
from app.providers.bedrock_llm import BedrockLLMProvider, is_bedrock_stub_response

pytestmark = pytest.mark.integration

MODEL = os.environ.get(
    "LLM_BEDROCK_MODEL_ID", "meta.llama3-1-8b-instruct-v1:0"
)


def _settings(**overrides) -> Settings:
    endpoint = os.environ.get("AWS_ENDPOINT_URL")
    if not endpoint:
        pytest.skip("AWS_ENDPOINT_URL no está definido; se omite Floci.")

    values = dict(
        _env_file=None,
        APP_ENV="floci",
        AWS_ENDPOINT_URL=endpoint,
        AWS_DEFAULT_REGION=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
        AWS_ACCESS_KEY_ID=os.environ.get("AWS_ACCESS_KEY_ID", "test"),
        AWS_SECRET_ACCESS_KEY=os.environ.get("AWS_SECRET_ACCESS_KEY", "test"),
        LLM_PROVIDER="bedrock",
        LLM_BEDROCK_MODEL_ID=MODEL,
        BEDROCK_LOCAL_STUB=True,
        BEDROCK_STUB_FALLBACK=True,
        IA_MODEL_MAX_TOKENS=128,
        IA_MODEL_TIMEOUT=15,
    )
    values.update(overrides)
    return Settings(**values)


class FakeFallback:
    def __init__(self):
        self.calls = 0

    def invoke(self, input, config=None, **kwargs):
        self.calls += 1
        return AIMessage(content="respuesta local de fallback")


def test_floci_bedrock_runtime_returns_stub():
    provider = BedrockLLMProvider(_settings(BEDROCK_STUB_FALLBACK=False))

    try:
        response = provider.build().invoke("Hola")
    except Exception as exc:  # pragma: no cover - depende de Floci
        pytest.skip(f"Bedrock Runtime no está disponible en Floci: {exc}")

    assert is_bedrock_stub_response(response)
    assert MODEL in response.content


def test_stub_is_replaced_by_local_fallback():
    fallback = FakeFallback()
    provider = BedrockLLMProvider(
        _settings(),
        fallback_factory=lambda: fallback,
    )

    try:
        response = provider.build().invoke("Hola")
    except Exception as exc:  # pragma: no cover - depende de Floci
        pytest.skip(f"Bedrock Runtime no está disponible en Floci: {exc}")

    assert response.content == "respuesta local de fallback"
    assert fallback.calls == 1
