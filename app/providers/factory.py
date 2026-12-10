"""
Fábrica de proveedores según las feature flags.

Es el único punto donde se decide qué adaptador usar. Los módulos de dominio
(agente, RAG, inventario) dependen de las interfaces de `interfaces.py`, no de
las implementaciones concretas.

Los adaptadores locales y el de S3 ya existen. El resto de backends AWS lanza
`ConfigurationError` hasta que se implementen en su fase correspondiente.
"""

from app.core.config import settings as default_settings
from app.core.enums import (
    DocumentsBackends,
    EmbeddingsProviders,
    InventoryBackends,
    VectorBackends,
    WebSearchBackends,
)
from app.core.exceptions import ConfigurationError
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

_PENDING = "El adaptador {backend} todavía no está implementado; ver AWS_MIGRATION_PLAN.md."


def get_llm_provider(config=None) -> LLMProvider:
    config = config or default_settings
    provider = config.effective_llm_provider

    if provider in ("nvidia", "ollama"):
        return LocalLLMProvider(config)
    if provider == "bedrock":
        raise ConfigurationError(_PENDING.format(backend="Bedrock LLM (fase 7)"))
    raise ConfigurationError(f"LLM_PROVIDER no soportado: {provider}")


def get_embeddings_provider(config=None) -> EmbeddingsProvider:
    config = config or default_settings

    if config.EMBEDDINGS_PROVIDER == EmbeddingsProviders.OLLAMA:
        return OllamaEmbeddingsProvider(config)
    if config.EMBEDDINGS_PROVIDER == EmbeddingsProviders.BEDROCK:
        raise ConfigurationError(_PENDING.format(backend="Bedrock embeddings (fase 5)"))
    raise ConfigurationError(
        f"EMBEDDINGS_PROVIDER no soportado: {config.EMBEDDINGS_PROVIDER}"
    )


def get_vector_store(config=None, k: int = 4, search_type=None) -> VectorStore:
    config = config or default_settings

    if config.VECTOR_BACKEND == VectorBackends.CHROMA:
        return ChromaVectorStore(
            k=k,
            search_type=search_type,
            settings=config,
        )
    if config.VECTOR_BACKEND == VectorBackends.OPENSEARCH:
        raise ConfigurationError(
            _PENDING.format(backend="OpenSearch vector store (fase 5)")
        )
    raise ConfigurationError(
        f"VECTOR_BACKEND no soportado: {config.VECTOR_BACKEND}"
    )


def get_inventory_repository(config=None) -> InventoryRepository:
    config = config or default_settings

    if config.INVENTORY_BACKEND == InventoryBackends.GOOGLE_SHEETS:
        return GoogleSheetsInventoryRepository(config)
    if config.INVENTORY_BACKEND == InventoryBackends.DYNAMODB:
        raise ConfigurationError(
            _PENDING.format(backend="DynamoDB inventory (fase 4)")
        )
    if config.INVENTORY_BACKEND == InventoryBackends.NONE:
        return _EmptyInventoryRepository()
    raise ConfigurationError(
        f"INVENTORY_BACKEND no soportado: {config.INVENTORY_BACKEND}"
    )


def get_document_repository(config=None) -> DocumentRepository:
    config = config or default_settings

    if config.DOCS_BACKEND == DocumentsBackends.GOOGLE_DOCS:
        return GoogleDocsDocumentRepository(config)
    if config.DOCS_BACKEND == DocumentsBackends.S3:
        return S3DocumentRepository(settings=config)
    if config.DOCS_BACKEND == DocumentsBackends.NONE:
        return _EmptyDocumentRepository()
    raise ConfigurationError(
        f"DOCS_BACKEND no soportado: {config.DOCS_BACKEND}"
    )


def get_web_search_provider(config=None) -> WebSearchProvider:
    config = config or default_settings

    if config.WEB_SEARCH_BACKEND == WebSearchBackends.DUCKDUCKGO:
        return DuckDuckGoWebSearchProvider(config)
    if config.WEB_SEARCH_BACKEND == WebSearchBackends.BEDROCK_KB:
        raise ConfigurationError(
            _PENDING.format(backend="Bedrock Knowledge Bases (fase 8)")
        )
    if config.WEB_SEARCH_BACKEND == WebSearchBackends.NONE:
        return _EmptyWebSearchProvider()
    raise ConfigurationError(
        f"WEB_SEARCH_BACKEND no soportado: {config.WEB_SEARCH_BACKEND}"
    )


class _EmptyInventoryRepository:
    """Inventario vacío para escenarios sin backend de inventario."""

    def fetch_inventory(self):
        from app.inventory.schema import Inventario

        return Inventario(medicamentos=[], ultima_actualizacion=None)


class _EmptyDocumentRepository:
    """Repositorio documental vacío."""

    def search_as_context(self, query: str) -> str:
        return ""


class _EmptyWebSearchProvider:
    """Búsqueda externa desactivada."""

    def is_available(self) -> bool:
        return False

    def search_as_context(self, query: str) -> str:
        return ""
