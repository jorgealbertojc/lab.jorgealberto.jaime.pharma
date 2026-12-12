"""
Interfaces de proveedores para la migración a AWS.

Cada backend (LLM, embeddings, vector store, inventario, documentos,
búsqueda web, secretos y observabilidad) implementa uno de estos contratos.
Los tests de contrato viven en `tests/contract/`.

Regla del proyecto: la capa de dominio no importa SDKs de AWS. Los
adaptadores concretos viven en `app/providers/` y se seleccionan por
feature flags en `app/core/config.py`.
"""

from typing import Any, Dict, List, Protocol, Tuple, runtime_checkable

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

from app.inventory.schema import Inventario


@runtime_checkable
class LLMProvider(Protocol):
    """Construye el cliente de lenguaje que usa el agente."""

    def build(self) -> Any:
        """Devuelve un chat model compatible con LangChain."""
        ...


@runtime_checkable
class EmbeddingsProvider(Protocol):
    """Proporciona el modelo de embeddings del RAG."""

    def get_embeddings(self) -> Embeddings:
        """Devuelve un objeto Embeddings de LangChain."""
        ...


@runtime_checkable
class VectorStore(Protocol):
    """Recupera fragmentos relevantes de la base vectorial."""

    k: int

    def retrieve(self, query: str) -> List[Document]:
        """Devuelve los documentos relevantes para la consulta."""
        ...

    def retrieve_as_context(self, query: str) -> str:
        """Devuelve el contexto concatenado listo para el prompt."""
        ...

    def retrieve_with_relevance(self, query: str) -> List[Tuple[Document, float]]:
        """Devuelve documentos junto a una puntuación de relevancia 0-1."""
        ...


@runtime_checkable
class InventoryRepository(Protocol):
    """Obtiene el inventario de la farmacia."""

    def fetch_inventory(self) -> Inventario:
        """Devuelve el inventario completo."""
        ...


@runtime_checkable
class DocumentRepository(Protocol):
    """Recupera contexto desde el repositorio documental."""

    def search_as_context(self, query: str) -> str:
        """Devuelve contexto listo para el prompt (vacío si no hay nada)."""
        ...


@runtime_checkable
class WebSearchProvider(Protocol):
    """Búsqueda externa usada como última capa de la cascada."""

    def is_available(self) -> bool:
        """Indica si la fuente externa está disponible."""
        ...

    def search_as_context(self, query: str) -> str:
        """Devuelve contexto citables desde la fuente externa."""
        ...


@runtime_checkable
class CacheProvider(Protocol):
    """Proporciona el cliente de caché/memoria (ElastiCache o Redis local)."""

    def client(self) -> Any:
        """Devuelve un cliente compatible con redis-py."""
        ...

    def ping(self) -> bool:
        """Comprueba la conexión con el backend de caché."""
        ...

    def reset(self, refresh_endpoint: bool = True) -> None:
        """Cierra el cliente actual para permitir reconectar."""
        ...


@runtime_checkable
class SecretsProvider(Protocol):
    """Acceso a secretos y parámetros de configuración."""

    def get_secret(self, name: str) -> str:
        """Devuelve el valor de un secreto o parámetro."""
        ...


@runtime_checkable
class ObservabilityProvider(Protocol):
    """Emisión de logs y métricas."""

    def emit(self, event: str, payload: Dict[str, Any]) -> None:
        """Registra un evento estructurado."""
        ...
