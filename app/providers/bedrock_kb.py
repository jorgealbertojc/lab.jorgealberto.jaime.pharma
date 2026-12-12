"""
Búsqueda externa con Amazon Bedrock Knowledge Bases.

Este adaptador se activa con ``WEB_SEARCH_BACKEND=bedrock_kb`` y consulta una
Knowledge Base gestionada mediante ``bedrock-agent-runtime``. Floci no emula
esta API: en local se mantiene DuckDuckGo y el adaptador se prueba con cliente
fake/contrato. Si la KB no está disponible, el agente degrada sin bloquear la
respuesta.
"""

import logging
from typing import Any, Dict, List, Optional
from urllib.parse import urlparse

import boto3

from app.core.config import settings as default_settings

logger = logging.getLogger(__name__)


def _is_trusted_source(url: str) -> bool:
    """Reutiliza el filtro de dominios médicos sin crear import circular."""
    from app.tools.web_search import WebSearch

    return WebSearch.is_trusted_source(url)


class BedrockKnowledgeBaseSearch:
    """Proveedor de búsqueda externa sobre una Knowledge Base de Bedrock."""

    def __init__(
        self,
        settings=None,
        client: Optional[Any] = None,
        trusted_source_checker=None,
    ):
        self.settings = settings or default_settings
        self._client = client
        self._is_trusted = trusted_source_checker or _is_trusted_source

    def _build_client(self) -> Any:
        kwargs: Dict[str, Any] = {}
        if self.settings.AWS_ENDPOINT_URL:
            kwargs["endpoint_url"] = self.settings.AWS_ENDPOINT_URL
        if self.settings.AWS_DEFAULT_REGION:
            kwargs["region_name"] = self.settings.AWS_DEFAULT_REGION
        if self.settings.AWS_ACCESS_KEY_ID:
            kwargs["aws_access_key_id"] = self.settings.AWS_ACCESS_KEY_ID
        secret = self.settings.AWS_SECRET_ACCESS_KEY
        if secret and secret.get_secret_value():
            kwargs["aws_secret_access_key"] = secret.get_secret_value()

        return boto3.client("bedrock-agent-runtime", **kwargs)

    def client(self) -> Any:
        if self._client is None:
            self._client = self._build_client()
        return self._client

    def is_available(self) -> bool:
        """La KB está configurada (no se hace una llamada de red aquí)."""
        return bool(self.settings.BEDROCK_KB_ID)

    def _retrieve(self, query: str) -> List[Dict[str, Any]]:
        response = self.client().retrieve(
            knowledgeBaseId=self.settings.BEDROCK_KB_ID,
            retrievalQuery={"text": query},
            retrievalConfiguration={
                "vectorSearchConfiguration": {
                    "numberOfResults": self.settings.WEB_SEARCH_MAX_RESULTS
                }
            },
        )
        return list(response.get("retrievalResults") or [])

    def _extract_source(self, result: Dict[str, Any]) -> str:
        """Obtiene la URL o URI exacta de una fuente de la KB."""
        location = result.get("location") or {}
        location_type = location.get("type")

        if location_type == "WEB":
            url = (location.get("webLocation") or {}).get("url")
            if url:
                return str(url)
        if location_type == "S3":
            uri = (location.get("s3Location") or {}).get("uri")
            if uri:
                return str(uri)
        if location_type == "CONFLUENCE":
            url = (location.get("confluenceLocation") or {}).get("url")
            if url:
                return str(url)
        if location_type == "SALESFORCE":
            url = (location.get("salesforceLocation") or {}).get("url")
            if url:
                return str(url)
        if location_type == "SHAREPOINT":
            url = (location.get("sharePointLocation") or {}).get("url")
            if url:
                return str(url)

        metadata = result.get("metadata") or {}
        for key in (
            "url",
            "source_url",
            "x-amz-bedrock-kb-source-uri",
            "source",
        ):
            value = metadata.get(key)
            if value:
                return str(value)
        return ""

    def _extract_title(self, result: Dict[str, Any], source: str) -> str:
        metadata = result.get("metadata") or {}
        for key in ("title", "document_title", "name"):
            value = metadata.get(key)
            if value:
                return str(value)

        if source:
            if source.startswith("http://") or source.startswith("https://"):
                return urlparse(source).netloc or source
            return source.rsplit("/", 1)[-1] or source

        content = (result.get("content") or {}).get("text", "")
        first_line = str(content).strip().splitlines()[0] if content else ""
        return first_line[:120] or "Fuente KB"

    def search(self, query: str) -> List[Dict[str, Any]]:
        """
        Consulta la KB y devuelve fuentes normalizadas.

        Cada resultado tiene ``title``, ``href``, ``body`` y ``score``. Se
        descartan fuentes web no médicas cuando ``WEB_SEARCH_MEDICAL_ONLY``
        está activo. Ante cualquier error de la KB se devuelve una lista vacía
        para que la cascada siga sin bloquear.
        """
        query = (query or "").strip()
        if not query or not self.is_available():
            return []

        try:
            raw_results = self._retrieve(query)
        except Exception as exc:
            logger.warning(
                "La consulta a Bedrock Knowledge Bases falló; se continúa sin "
                "ella: %s",
                exc,
            )
            return []

        results: List[Dict[str, Any]] = []
        seen: set[str] = set()

        for result in raw_results:
            score = float(result.get("score") or 0.0)
            if score < self.settings.BEDROCK_KB_SCORE_THRESHOLD:
                continue

            content = (result.get("content") or {}).get("text", "")
            source = self._extract_source(result)
            if not source or source in seen:
                continue

            if (
                self.settings.WEB_SEARCH_MEDICAL_ONLY
                and source.startswith(("http://", "https://"))
                and not self._is_trusted(source)
            ):
                logger.info("Se descartó una fuente KB no confiable: %s", source)
                continue

            seen.add(source)
            results.append(
                {
                    "title": self._extract_title(result, source),
                    "href": source,
                    "body": str(content).strip(),
                    "score": score,
                }
            )

        return results[: self.settings.WEB_SEARCH_MAX_RESULTS]

    def search_as_context(self, query: str) -> str:
        """Devuelve los fragmentos de la KB formateados con su fuente exacta."""
        results = self.search(query)
        if not results:
            return ""

        blocks = []
        for i, result in enumerate(results, start=1):
            blocks.append(
                f"[Fuente KB {i}] {result['title']}\n"
                f"URL: {result['href']}\n"
                f"{result['body']}"
            )
        return "\n\n".join(blocks)
