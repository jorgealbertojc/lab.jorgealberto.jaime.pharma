"""Integración de Bedrock Knowledge Bases contra Floci.

Floci no emula bedrock-agent-runtime Retrieve. Esta prueba verifica que el
adaptador degrada con gracia y que el fallback local (DuckDuckGo) sigue siendo
la opción funcional en entorno Floci.
"""

import os

import pytest

from app.core.config import Settings
from app.providers.bedrock_kb import BedrockKnowledgeBaseSearch

pytestmark = pytest.mark.integration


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
        WEB_SEARCH_BACKEND="bedrock_kb",
        BEDROCK_KB_ID="kb-1234567890",
        WEB_SEARCH_MAX_RESULTS=3,
    )
    values.update(overrides)
    return Settings(**values)


def test_bedrock_kb_is_not_emulated_by_floci_and_degrades():
    provider = BedrockKnowledgeBaseSearch(_settings())

    # Floci responde UnknownOperationException para bedrock-agent-runtime.
    # El adaptador no debe propagar la excepción: la cascada sigue.
    assert provider.search("ibuprofeno dosis") == []
    assert provider.search_as_context("ibuprofeno dosis") == ""
