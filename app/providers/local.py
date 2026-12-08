"""
Adaptadores locales de los proveedores.

Todos delegan en las implementaciones actuales (Ollama, NVIDIA, Chroma,
Google Docs/Sheets y DuckDuckGo) y conservan el comportamiento previo a la
migración. Los adaptadores AWS se añadirán en sus fases correspondientes.

Las construcciones pesadas (Chroma, Google, red) son perezosas para que
importar o instanciar un adaptador no dependa de servicios externos.
"""

import logging
from typing import Any, Dict, List, Optional

import requests
from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings
from langchain_ollama import ChatOllama, OllamaEmbeddings
from langchain_nvidia_ai_endpoints import ChatNVIDIA

from app.core.config import settings as default_settings
from app.inventory.schema import Inventario

logger = logging.getLogger(__name__)


class LocalLLMProvider:
    """Selecciona NVIDIA NIM u Ollama según la configuración local."""

    def __init__(self, settings=None):
        self.settings = settings or default_settings

    def _available_models(self) -> List[str]:
        """Devuelve los modelos instalados en el servidor Ollama."""
        try:
            response = requests.get(
                f"{self.settings.IA_MODEL_HOST.rstrip('/')}/api/tags", timeout=5
            )
            response.raise_for_status()
            return [m.get("name", "") for m in response.json().get("models", [])]
        except Exception as e:
            logger.warning(f"No se pudo consultar los modelos de Ollama: {e}")
            return []

    def _build_ollama(self, model: str | None = None) -> ChatOllama:
        """Crea un cliente ChatOllama, con fallback a un modelo instalado."""
        model = model or self.settings.IA_MODEL_AGENT_NAME
        available = self._available_models()

        if available and model not in available:
            fallback = self.settings.IA_MODEL_FALLBACK_NAME
            if fallback not in available:
                candidates = [m for m in available if "embed" not in m.lower()]
                fallback = candidates[0] if candidates else available[0]
            logger.warning(
                f"El modelo '{model}' no está disponible en Ollama. "
                f"Se usará el modelo local '{fallback}'."
            )
            model = fallback

        return ChatOllama(
            model=model,
            base_url=self.settings.IA_MODEL_HOST,
            temperature=self.settings.IA_MODEL_TEMPERATURE,
            client_kwargs={"timeout": self.settings.IA_MODEL_TIMEOUT},
        )

    def build(self) -> Any:
        """
        Construye el chat model.

        - ``nvidia`` con API key usa NVIDIA NIM.
        - ``ollama`` (o ``nvidia`` sin API key) cae a un modelo local.
        """
        provider = self.settings.effective_llm_provider

        if provider == "nvidia":
            if self.settings.NVIDIA_API_KEY:
                kwargs: Dict[str, Any] = {
                    "model": self.settings.IA_MODEL_AGENT_NAME,
                    "api_key": self.settings.NVIDIA_API_KEY,
                    "temperature": self.settings.IA_MODEL_TEMPERATURE,
                    "timeout": self.settings.IA_MODEL_TIMEOUT,
                    "max_tokens": self.settings.IA_MODEL_MAX_TOKENS,
                }
                if self.settings.IA_MODEL_BASE_URL:
                    kwargs["base_url"] = self.settings.IA_MODEL_BASE_URL

                logger.info(
                    f"Usando NVIDIA NIM con el modelo "
                    f"'{self.settings.IA_MODEL_AGENT_NAME}'."
                )
                return ChatNVIDIA(**kwargs)

            logger.warning(
                "El proveedor de LLM es 'nvidia' pero NVIDIA_API_KEY está vacía. "
                "Configúrala en .env para usar Nemotron. Mientras tanto se "
                "usará un modelo local de Ollama."
            )

        return self._build_ollama()


class OllamaEmbeddingsProvider:
    """Embeddings locales con Ollama (nomic-embed-text por defecto)."""

    def __init__(self, settings=None):
        self.settings = settings or default_settings

    def get_embeddings(self) -> Embeddings:
        if not self.settings.IA_MODEL_EMBEDDED_NAME:
            raise ValueError(
                "IA_MODEL_EMBEDDED_NAME no está definido en la configuración."
            )

        return OllamaEmbeddings(
            model=self.settings.IA_MODEL_EMBEDDED_NAME,
            base_url=self.settings.IA_MODEL_HOST,
        )


class ChromaVectorStore:
    """Adaptador de la base vectorial Chroma actual."""

    def __init__(
        self,
        k: int = 4,
        search_type=None,
        settings=None,
        retriever=None,
    ):
        self.k = k
        self.settings = settings or default_settings
        self.search_type = search_type
        self._retriever = retriever

    def _build(self):
        if self._retriever is None:
            from app.rag.enums import SearchType
            from app.rag.retriever import Retriever

            self._retriever = Retriever(
                k=self.k,
                search_type=self.search_type or SearchType.SIMILARITY,
                settings=self.settings,
            )
        return self._retriever

    def retrieve(self, query: str) -> List[Document]:
        return self._build().retrieve(query)

    def retrieve_as_context(self, query: str) -> str:
        return self._build().retrieve_as_context(query)

    def retrieve_with_relevance(self, query: str):
        return self._build().retrieve_with_relevance(query)


class GoogleSheetsInventoryRepository:
    """Adaptador del inventario actual en Google Sheets."""

    def __init__(
        self,
        settings=None,
        sheet_name: str = "INV-TI.RE",
        client=None,
    ):
        self.settings = settings or default_settings
        self.sheet_name = sheet_name
        self._client = client

    def fetch_inventory(self) -> Inventario:
        if self._client is None:
            from app.inventory.client import InventoryClient

            self._client = InventoryClient(
                settings=self.settings,
                sheet_name=self.sheet_name,
            )
        return self._client.fetch_inventory()


class GoogleDocsDocumentRepository:
    """Adaptador del repositorio documental actual en Google Docs."""

    def __init__(self, settings=None, retriever=None):
        self.settings = settings or default_settings
        self._retriever = retriever

    def search_as_context(self, query: str) -> str:
        if self._retriever is None:
            from app.rag.google_docs import GoogleDocsRetriever

            self._retriever = GoogleDocsRetriever(settings=self.settings)
        return self._retriever.search_as_context(query)


class DuckDuckGoWebSearchProvider:
    """Adaptador de la búsqueda web actual con DuckDuckGo."""

    def __init__(self, settings=None, search=None):
        self.settings = settings or default_settings
        self._search = search

    def _build(self):
        if self._search is None:
            from app.tools.web_search import WebSearch

            self._search = WebSearch(settings=self.settings)
        return self._search

    def is_available(self) -> bool:
        return self._build().is_available()

    def search_as_context(self, query: str) -> str:
        return self._build().search_as_context(query)
