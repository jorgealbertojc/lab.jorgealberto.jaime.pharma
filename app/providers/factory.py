"""
Fábrica de proveedores según las feature flags.

Es el único punto donde se decide qué adaptador usar. Los módulos de dominio
(agente, RAG, inventario) dependen de las interfaces de `interfaces.py`, no de
las implementaciones concretas.

Los adaptadores locales, S3, DynamoDB, OpenSearch y ElastiCache ya existen. El
resto de backends AWS lanza `ConfigurationError` hasta que se implementen en su
fase correspondiente.
"""

from app.core.config import settings as default_settings
from app.core.enums import (
    CacheBackends,
    DocumentsBackends,
    EmbeddingsProviders,
    Environments,
    InventoryBackends,
    VectorBackends,
    WebSearchBackends,
)
from app.core.exceptions import ConfigurationError
from app.providers.bedrock_embeddings import BedrockEmbeddingsProvider
from app.providers.bedrock_llm import BedrockLLMProvider
from app.providers.elasticache import (
    ElastiCacheEndpointResolver,
    LocalRedisEndpointResolver,
    RedisCacheProvider,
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
from app.providers.dynamodb_inventory import DynamoDBInventoryRepository
from app.providers.local import (
    ChromaVectorStore,
    DuckDuckGoWebSearchProvider,
    LocalLLMProvider,
    OllamaEmbeddingsProvider,
)
from app.providers.opensearch_vector import OpenSearchVectorStore
from app.providers.s3_documents import S3DocumentRepository

_PENDING = "El adaptador {backend} todavía no está implementado; ver AWS_MIGRATION_PLAN.md."


def get_llm_provider(config=None) -> LLMProvider:
    config = config or default_settings
    provider = config.effective_llm_provider

    if provider in ("nvidia", "ollama"):
        return LocalLLMProvider(config)
    if provider == "bedrock":
        return BedrockLLMProvider(config)
    raise ConfigurationError(f"LLM_PROVIDER no soportado: {provider}")


def get_embeddings_provider(config=None) -> EmbeddingsProvider:
    config = config or default_settings

    if config.EMBEDDINGS_PROVIDER == EmbeddingsProviders.OLLAMA:
        return OllamaEmbeddingsProvider(config)
    if config.EMBEDDINGS_PROVIDER == EmbeddingsProviders.BEDROCK:
        if (
            config.APP_ENV in (Environments.FLOCI, Environments.DEVELOPMENT)
            and not config.BEDROCK_LOCAL_STUB
        ):
            raise ConfigurationError(
                "En local se usan embeddings de Ollama. Para probar Bedrock "
                "contra Floci, configura BEDROCK_LOCAL_STUB=true; en staging "
                "usa APP_ENV=staging."
            )
        return BedrockEmbeddingsProvider(config)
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
        from app.rag.enums import SearchType

        return OpenSearchVectorStore(
            k=k,
            search_type=search_type or SearchType.SIMILARITY,
            settings=config,
        )
    raise ConfigurationError(
        f"VECTOR_BACKEND no soportado: {config.VECTOR_BACKEND}"
    )


def get_cache_provider(config=None) -> CacheProvider:
    """Selecciona ElastiCache, Redis local o caché desactivada."""
    config = config or default_settings

    if config.CACHE_BACKEND == CacheBackends.ELASTICACHE:
        return RedisCacheProvider(
            config,
            resolver=ElastiCacheEndpointResolver(config),
        )
    if config.CACHE_BACKEND == CacheBackends.REDIS:
        return RedisCacheProvider(
            config,
            resolver=LocalRedisEndpointResolver(config),
        )
    if config.CACHE_BACKEND == CacheBackends.NONE:
        return _NullCacheProvider()
    raise ConfigurationError(
        f"CACHE_BACKEND no soportado: {config.CACHE_BACKEND}"
    )


def get_inventory_repository(config=None) -> InventoryRepository:
    config = config or default_settings

    if config.INVENTORY_BACKEND == InventoryBackends.DYNAMODB:
        return DynamoDBInventoryRepository(
            config,
            cache_provider=get_cache_provider(config),
        )
    if config.INVENTORY_BACKEND == InventoryBackends.NONE:
        return _EmptyInventoryRepository()
    raise ConfigurationError(
        f"INVENTORY_BACKEND no soportado: {config.INVENTORY_BACKEND}"
    )


def get_document_repository(config=None) -> DocumentRepository:
    config = config or default_settings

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


class _NullCacheProvider:
    """Caché desactivada explícitamente."""

    def client(self):
        raise ConfigurationError("CACHE_BACKEND=none no proporciona cliente.")

    def ping(self) -> bool:
        return False

    def reset(self, refresh_endpoint: bool = True) -> None:
        return None
