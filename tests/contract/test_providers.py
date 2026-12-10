"""
Tests de contrato de los proveedores.

Verifican que los adaptadores locales cumplen las interfaces de
`app/providers/interfaces.py` y que la fábrica respeta las feature flags.
No hacen llamadas de red: las dependencias pesadas se inyectan como fakes.
"""

import time
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.enums import (
    DocumentsBackends,
    EmbeddingsProviders,
    InventoryBackends,
    LLMProviders,
    VectorBackends,
    WebSearchBackends,
)
from app.core.exceptions import ConfigurationError
from app.inventory.schema import Inventario
from app.providers.factory import (
    get_document_repository,
    get_embeddings_provider,
    get_inventory_repository,
    get_llm_provider,
    get_vector_store,
    get_web_search_provider,
)
from app.providers.interfaces import (
    DocumentRepository,
    EmbeddingsProvider,
    InventoryRepository,
    LLMProvider,
    VectorStore,
    WebSearchProvider,
)
from app.providers.local import (
    ChromaVectorStore,
    DuckDuckGoWebSearchProvider,
    GoogleDocsDocumentRepository,
    GoogleSheetsInventoryRepository,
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


class FakeInventoryClient:
    def fetch_inventory(self):
        return Inventario(medicamentos=[], ultima_actualizacion="2026-01-01")


class FakeDocsRetriever:
    def __init__(self):
        self.queries = []

    def search_as_context(self, query):
        self.queries.append(query)
        return "contexto"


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


def test_google_sheets_inventory_repository_contract_delegates():
    repo = GoogleSheetsInventoryRepository(client=FakeInventoryClient())

    assert isinstance(repo, InventoryRepository)
    inventory = repo.fetch_inventory()
    assert isinstance(inventory, Inventario)
    assert inventory.medicamentos == []


def test_google_docs_document_repository_contract_delegates():
    fake = FakeDocsRetriever()
    repo = GoogleDocsDocumentRepository(retriever=fake)

    assert isinstance(repo, DocumentRepository)
    assert repo.search_as_context("dosis") == "contexto"
    assert fake.queries == ["dosis"]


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
        INVENTORY_BACKEND=InventoryBackends.GOOGLE_SHEETS,
        DOCS_BACKEND=DocumentsBackends.GOOGLE_DOCS,
        WEB_SEARCH_BACKEND=WebSearchBackends.DUCKDUCKGO,
    )

    assert isinstance(get_llm_provider(config), LLMProvider)
    assert isinstance(get_embeddings_provider(config), EmbeddingsProvider)
    assert isinstance(get_vector_store(config), VectorStore)
    assert isinstance(get_inventory_repository(config), InventoryRepository)
    assert isinstance(get_document_repository(config), DocumentRepository)
    assert isinstance(get_web_search_provider(config), WebSearchProvider)


def test_factory_selects_s3_document_repository():
    config = _settings(
        DOCS_BACKEND=DocumentsBackends.S3,
        S3_DOCUMENTS_BUCKET="pharma-docs",
    )

    repo = get_document_repository(config)

    assert isinstance(repo, S3DocumentRepository)
    assert isinstance(repo, DocumentRepository)


def test_factory_rejects_pending_aws_backends():
    config = _settings(LLM_PROVIDER=LLMProviders.BEDROCK, BEDROCK_LOCAL_STUB=True)

    with pytest.raises(ConfigurationError):
        get_llm_provider(config)

    config = _settings(
        VECTOR_BACKEND=VectorBackends.OPENSEARCH,
        OPENSEARCH_ENDPOINT="http://localhost:9400",
        OPENSEARCH_INDEX="pharma_docs_nomic_768",
    )
    with pytest.raises(ConfigurationError):
        get_vector_store(config)
