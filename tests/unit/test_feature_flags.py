"""
Tests de las feature flags de la migración AWS.

Comprueban que los valores por defecto son seguros para local y que las
combinaciones inválidas se detectan antes de arrancar la app.
"""

import time
from pathlib import Path

import pytest

from app.core.config import Settings, validate_settings
from app.core.enums import (
    CacheBackends,
    ComputeModes,
    DocumentsBackends,
    EmbeddingsProviders,
    Environments,
    InventoryBackends,
    LLMProviders,
    VectorBackends,
    WebSearchBackends,
)
from app.core.exceptions import ConfigurationError


def _settings(**overrides) -> Settings:
    """Crea Settings ignorando el .env real y el entorno del desarrollador."""
    env_file = Path(f"/tmp/.flags-{time.time():.6f}.env")
    env_file.touch()
    try:
        return Settings(_env_file=env_file, **overrides)
    finally:
        env_file.unlink(missing_ok=True)


def test_safe_local_defaults():
    config = _settings()

    assert config.APP_ENV == Environments.FLOCI
    assert config.COMPUTE_MODE == ComputeModes.LOCAL
    assert config.EMBEDDINGS_PROVIDER == EmbeddingsProviders.OLLAMA
    assert config.VECTOR_BACKEND == VectorBackends.OPENSEARCH
    assert config.INVENTORY_BACKEND == InventoryBackends.DYNAMODB
    assert config.CACHE_BACKEND == CacheBackends.ELASTICACHE
    assert config.ELASTICACHE_REPLICATION_GROUP == "pharma-cache"
    assert config.BEDROCK_STUB_FALLBACK is True
    assert config.DOCS_BACKEND == DocumentsBackends.S3
    assert config.AWS_ENDPOINT_URL == "http://localhost:4566"
    assert config.WEB_SEARCH_BACKEND == WebSearchBackends.DUCKDUCKGO
    assert config.IAM_ENFORCEMENT is False
    assert config.validate_backends() == []


def test_effective_llm_provider_prefers_new_flag():
    legacy = _settings(IA_MODEL_PROVIDER="ollama")
    explicit = _settings(IA_MODEL_PROVIDER="ollama", LLM_PROVIDER=LLMProviders.BEDROCK)

    assert legacy.effective_llm_provider == "ollama"
    assert explicit.effective_llm_provider == "bedrock"


def test_opensearch_requires_endpoint_and_index():
    config = _settings(
        VECTOR_BACKEND=VectorBackends.OPENSEARCH,
        OPENSEARCH_ENDPOINT="",
        OPENSEARCH_INDEX="",
        AWS_ENDPOINT_URL="",
    )
    errors = config.validate_backends()

    assert any("OPENSEARCH_ENDPOINT" in error for error in errors)
    assert any("OPENSEARCH_INDEX" in error for error in errors)


def test_opensearch_with_matching_dimensions_is_valid():
    config = _settings(
        VECTOR_BACKEND=VectorBackends.OPENSEARCH,
        OPENSEARCH_ENDPOINT="http://localhost:9400",
        OPENSEARCH_INDEX="pharma_docs_nomic_768",
        EMBEDDINGS_PROVIDER=EmbeddingsProviders.OLLAMA,
    )

    assert config.index_dimension() == 768
    assert config.embeddings_dimension() == 768
    assert config.validate_backends() == []


def test_embeddings_dimension_must_match_index():
    config = _settings(
        VECTOR_BACKEND=VectorBackends.OPENSEARCH,
        OPENSEARCH_ENDPOINT="http://localhost:9400",
        OPENSEARCH_INDEX="pharma_docs_nomic_768",
        EMBEDDINGS_PROVIDER=EmbeddingsProviders.BEDROCK,
        EMBEDDINGS_BEDROCK_MODEL_ID="amazon.titan-embed-text-v2:0",
    )
    errors = config.validate_backends()

    assert any("no coincide" in error for error in errors)


def test_elasticache_requires_endpoint_or_group():
    config = _settings(
        CACHE_BACKEND=CacheBackends.ELASTICACHE,
        ELASTICACHE_ENDPOINT="",
        ELASTICACHE_REPLICATION_GROUP="",
    )
    errors = config.validate_backends()

    assert any("ELASTICACHE_ENDPOINT" in error for error in errors)


def test_redis_cache_backend_requires_host():
    config = _settings(
        CACHE_BACKEND=CacheBackends.REDIS,
        REDIS_HOST="",
    )
    errors = config.validate_backends()

    assert any("REDIS_HOST" in error for error in errors)


def test_bedrock_kb_requires_kb_id():
    config = _settings(
        WEB_SEARCH_BACKEND=WebSearchBackends.BEDROCK_KB,
        BEDROCK_KB_ID="",
    )
    errors = config.validate_backends()

    assert any("BEDROCK_KB_ID" in error for error in errors)


def test_floci_bedrock_requires_explicit_stub():
    config = _settings(
        APP_ENV=Environments.FLOCI,
        LLM_PROVIDER=LLMProviders.BEDROCK,
        BEDROCK_LOCAL_STUB=False,
    )
    errors = config.validate_backends()

    assert any("BEDROCK_LOCAL_STUB" in error for error in errors)


def test_bedrock_requires_model_id():
    config = _settings(
        LLM_PROVIDER=LLMProviders.BEDROCK,
        LLM_BEDROCK_MODEL_ID="",
        BEDROCK_LOCAL_STUB=True,
    )
    errors = config.validate_backends()

    assert any("LLM_BEDROCK_MODEL_ID" in error for error in errors)


def test_staging_requires_mandatory_resources():
    config = _settings(
        APP_ENV=Environments.STAGING,
        LLM_PROVIDER=LLMProviders.BEDROCK,
        EMBEDDINGS_PROVIDER=EmbeddingsProviders.BEDROCK,
        VECTOR_BACKEND=VectorBackends.OPENSEARCH,
        INVENTORY_BACKEND=InventoryBackends.DYNAMODB,
        DYNAMODB_INVENTORY_TABLE="",
        DOCS_BACKEND=DocumentsBackends.S3,
        S3_DOCUMENTS_BUCKET="",
        WEB_SEARCH_BACKEND=WebSearchBackends.BEDROCK_KB,
    )
    errors = "\n".join(config.validate_backends())

    assert "LLM_BEDROCK_MODEL_ID" in errors
    assert "EMBEDDINGS_BEDROCK_MODEL_ID" in errors
    assert "OPENSEARCH_ENDPOINT" in errors
    assert "DYNAMODB_INVENTORY_TABLE" in errors
    assert "S3_DOCUMENTS_BUCKET" in errors
    assert "BEDROCK_KB_ID" in errors


def test_complete_staging_configuration_is_valid():
    config = _settings(
        APP_ENV=Environments.STAGING,
        LLM_PROVIDER=LLMProviders.BEDROCK,
        LLM_BEDROCK_MODEL_ID="meta.llama3-70b-instruct-v1:0",
        EMBEDDINGS_PROVIDER=EmbeddingsProviders.BEDROCK,
        EMBEDDINGS_BEDROCK_MODEL_ID="amazon.titan-embed-text-v2:0",
        VECTOR_BACKEND=VectorBackends.OPENSEARCH,
        OPENSEARCH_ENDPOINT="https://search.example.amazonaws.com",
        OPENSEARCH_INDEX="pharma_docs_titan_1024",
        INVENTORY_BACKEND=InventoryBackends.DYNAMODB,
        DYNAMODB_INVENTORY_TABLE="pharma-inventory",
        DOCS_BACKEND=DocumentsBackends.S3,
        S3_DOCUMENTS_BUCKET="pharma-docs",
        WEB_SEARCH_BACKEND=WebSearchBackends.BEDROCK_KB,
        BEDROCK_KB_ID="kb-123",
        IAM_ENFORCEMENT=True,
    )

    assert config.validate_backends() == []
    assert config.summary_line().startswith("app_env=staging")


def test_validate_settings_raises_with_details():
    config = _settings(
        VECTOR_BACKEND=VectorBackends.OPENSEARCH,
        OPENSEARCH_ENDPOINT="",
        OPENSEARCH_INDEX="",
        AWS_ENDPOINT_URL="",
    )

    with pytest.raises(ConfigurationError) as exc_info:
        validate_settings(config)

    assert "Configuración de backends inválida" in str(exc_info.value)
    assert "OPENSEARCH_ENDPOINT" in str(exc_info.value)
