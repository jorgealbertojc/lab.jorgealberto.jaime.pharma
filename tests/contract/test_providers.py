"""
Tests de contrato de los proveedores.

Verifican que los adaptadores locales cumplen las interfaces de
`app/providers/interfaces.py` y que la fábrica respeta las feature flags.
No hacen llamadas de red: las dependencias pesadas se inyectan como fakes.
"""

import time
from pathlib import Path

from app.core.config import Settings
from app.core.enums import (
    CacheBackends,
    DocumentsBackends,
    EmbeddingsProviders,
    InventoryBackends,
    LLMProviders,
    VectorBackends,
    WebSearchBackends,
)
from app.inventory.schema import Inventario
from app.providers.factory import (
    get_cache_provider,
    get_document_repository,
    get_embeddings_provider,
    get_inventory_repository,
    get_llm_provider,
    get_vector_store,
    get_web_search_provider,
)
from app.providers.interfaces import (
    CacheProvider,
    DocumentRepository,
    EmbeddingsProvider,
    InventoryRepository,
    LLMProvider,
    VectorStore,
    WebSearchProvider,
)
from app.providers.bedrock_kb import BedrockKnowledgeBaseSearch
from app.providers.bedrock_llm import BedrockLLMProvider
from app.providers.elasticache import RedisCacheProvider
from app.providers.dynamodb_inventory import DynamoDBInventoryRepository
from app.providers.local import (
    ChromaVectorStore,
    DuckDuckGoWebSearchProvider,
    LocalLLMProvider,
    OllamaEmbeddingsProvider,
)
from app.providers.s3_documents import S3DocumentRepository


def _settings(**overrides) -> Settings:
    env_file = Path(f"/tmp/.contract-{time.time():.6f}.env")
    env_file.touch()
    try:
        return Settings(_env_file=env_file, **overrides)
    finally:
        env_file.unlink(missing_ok=True)


class FakeRetriever:
    k = 3

    def __init__(self):
        self.queries = []

    def retrieve(self, query):
        self.queries.append(query)
        return []

    def retrieve_as_context(self, query):
        self.queries.append(query)
        return "contexto"

    def retrieve_with_relevance(self, query):
        self.queries.append(query)
        return []


class FakeDynamoDBTable:
    def __init__(self, items=None):
        self.items = list(items or [])

    def scan(self, **kwargs):
        return {"Items": list(self.items)}


class FakeDynamoDBResource:
    def __init__(self, table):
        self._table = table

    def Table(self, name):
        return self._table


class FakeS3Paginator:
    def paginate(self, Bucket, Prefix=""):
        yield {"Contents": [{"Key": "guia.txt"}]}


class FakeS3Client:
    def get_paginator(self, name):
        return FakeS3Paginator()

    def get_object(self, Bucket, Key):
        class Body:
            def read(self, amount=-1):
                return b"Guia de ibuprofeno"

        return {"Body": Body()}


class FakeWebSearch:
    def __init__(self):
        self.queries = []

    def is_available(self):
        return True

    def search_as_context(self, query):
        self.queries.append(query)
        return "resultado"


def test_ollama_embeddings_provider_contract():
    provider = OllamaEmbeddingsProvider(_settings())

    assert isinstance(provider, EmbeddingsProvider)
    embeddings = provider.get_embeddings()
    assert hasattr(embeddings, "embed_documents")
    assert hasattr(embeddings, "embed_query")


def test_local_llm_provider_contract():
    provider = LocalLLMProvider(_settings())

    assert isinstance(provider, LLMProvider)
    assert callable(provider.build)


def test_chroma_vector_store_contract_delegates():
    fake = FakeRetriever()
    store = ChromaVectorStore(k=3, retriever=fake)

    assert isinstance(store, VectorStore)
    assert store.k == 3
    assert store.retrieve_with_relevance("ibuprofeno") == []
    assert fake.queries == ["ibuprofeno"]


def test_dynamodb_inventory_repository_contract():
    item = {
        "codigo": "123",
        "lote": "L1",
        "producto": "Ibuprofeno",
        "tipo_venta": "LIBRE VENTA",
        "marca": "Genérico",
        "stock": 10,
        "stock_real": 8,
        "precio_compra": 1.5,
        "precio_publico": 2.5,
    }
    repo = DynamoDBInventoryRepository(
        settings=_settings(DYNAMODB_INVENTORY_TABLE="pharma-inventory"),
        client=FakeDynamoDBResource(FakeDynamoDBTable([item])),
    )

    assert isinstance(repo, InventoryRepository)
    inventory = repo.fetch_inventory()
    assert isinstance(inventory, Inventario)
    assert len(inventory.medicamentos) == 1
    assert inventory.medicamentos[0].codigo == "123"


def test_s3_document_repository_contract():
    repo = S3DocumentRepository(
        settings=_settings(S3_DOCUMENTS_BUCKET="pharma-docs"),
        client=FakeS3Client(),
    )

    assert isinstance(repo, DocumentRepository)
    assert "Guia de ibuprofeno" in repo.search_as_context("ibuprofeno")


def test_duckduckgo_web_search_provider_contract_delegates():
    fake = FakeWebSearch()
    provider = DuckDuckGoWebSearchProvider(search=fake)

    assert isinstance(provider, WebSearchProvider)
    assert provider.is_available() is True
    assert provider.search_as_context("ibuprofeno") == "resultado"
    assert fake.queries == ["ibuprofeno"]


def test_factory_respects_local_flags():
    config = _settings(
        LLM_PROVIDER=LLMProviders.OLLAMA,
        EMBEDDINGS_PROVIDER=EmbeddingsProviders.OLLAMA,
        VECTOR_BACKEND=VectorBackends.CHROMA,
        INVENTORY_BACKEND=InventoryBackends.DYNAMODB,
        DOCS_BACKEND=DocumentsBackends.S3,
        S3_DOCUMENTS_BUCKET="pharma-docs",
        WEB_SEARCH_BACKEND=WebSearchBackends.DUCKDUCKGO,
    )

    assert isinstance(get_llm_provider(config), LLMProvider)
    assert isinstance(get_embeddings_provider(config), EmbeddingsProvider)
    assert isinstance(get_vector_store(config), VectorStore)
    assert isinstance(get_inventory_repository(config), InventoryRepository)
    assert isinstance(get_cache_provider(config), CacheProvider)
    assert isinstance(get_document_repository(config), DocumentRepository)
    assert isinstance(get_web_search_provider(config), WebSearchProvider)


def test_cache_provider_selects_elasticache_and_redis():
    elasticache = get_cache_provider(
        _settings(
            CACHE_BACKEND=CacheBackends.ELASTICACHE,
            ELASTICACHE_ENDPOINT="cache.local:6479",
        )
    )
    local_redis = get_cache_provider(
        _settings(
            CACHE_BACKEND=CacheBackends.REDIS,
            REDIS_HOST="localhost",
            REDIS_PORT=6379,
        )
    )

    assert isinstance(elasticache, CacheProvider)
    assert isinstance(elasticache, RedisCacheProvider)
    assert isinstance(local_redis, CacheProvider)


def test_factory_selects_s3_document_repository():
    config = _settings(
        DOCS_BACKEND=DocumentsBackends.S3,
        S3_DOCUMENTS_BUCKET="pharma-docs",
    )

    repo = get_document_repository(config)

    assert isinstance(repo, S3DocumentRepository)
    assert isinstance(repo, DocumentRepository)


def test_factory_selects_bedrock_llm_provider():
    config = _settings(
        LLM_PROVIDER=LLMProviders.BEDROCK,
        LLM_BEDROCK_MODEL_ID="meta.llama3-1-8b-instruct-v1:0",
        BEDROCK_LOCAL_STUB=True,
    )

    provider = get_llm_provider(config)

    assert isinstance(provider, LLMProvider)
    assert isinstance(provider, BedrockLLMProvider)


def test_factory_selects_bedrock_kb_web_search_provider():
    config = _settings(
        WEB_SEARCH_BACKEND=WebSearchBackends.BEDROCK_KB,
        BEDROCK_KB_ID="kb-1234567890",
    )

    provider = get_web_search_provider(config)

    assert isinstance(provider, WebSearchProvider)
    assert isinstance(provider, BedrockKnowledgeBaseSearch)


def test_factory_selects_opensearch_vector_store():
    config = _settings(
        VECTOR_BACKEND=VectorBackends.OPENSEARCH,
        OPENSEARCH_ENDPOINT="http://localhost:9400",
        OPENSEARCH_INDEX="pharma_docs_nomic_768",
    )

    store = get_vector_store(config)

    assert isinstance(store, VectorStore)
    assert store.store.index_name == "pharma_docs_nomic_768"
