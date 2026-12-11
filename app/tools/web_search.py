"""
Búsqueda en Internet como último recurso de la cascada de conocimiento.

Se usa cuando la Vector DB y los documentos S3 no ofrecen información suficiente.
"""

import logging
import re
from typing import Dict, List, Optional
from urllib.parse import urlparse

import requests

from app.core.config import settings as default_settings

logger = logging.getLogger(__name__)


class WebSearch:
    """
    Buscador web basado en DuckDuckGo.

    Args:
        max_results: Número máximo de resultados a devolver.
        timeout: Timeout en segundos para comprobar conectividad.
        settings: Instancia de Settings (opcional).
    """

    # Endpoints usados solo para comprobar si hay salida a Internet.
    _CONNECTIVITY_URLS = (
        "https://duckduckgo.com",
        "https://www.google.com",
        "https://1.1.1.1",
    )

    # Dominios médico-sanitarios considerados confiables.
    TRUSTED_DOMAINS = (
        "who.int",
        "paho.org",
        "fda.gov",
        "ema.europa.eu",
        "nih.gov",
        "ncbi.nlm.nih.gov",
        "pubmed.ncbi.nlm.nih.gov",
        "medlineplus.gov",
        "cdc.gov",
        "nhs.uk",
        "mayoclinic.org",
        "msdmanuals.com",
        "cochrane.org",
        "aemps.gob.es",
        "cima.aemps.es",
        "vademecum.es",
        "sciencedirect.com",
        "thelancet.com",
        "nejm.org",
        "bmj.com",
        "jamanetwork.com",
        "elsevier.es",
    )

    @classmethod
    def is_trusted_source(cls, url: str) -> bool:
        """Indica si una URL pertenece a un dominio médico-sanitario confiable."""
        host = urlparse(url or "").netloc.lower().split(":")[0]
        if not host:
            return False
        return any(
            host == domain or host.endswith(f".{domain}")
            for domain in cls.TRUSTED_DOMAINS
        )

    def __init__(self, max_results: Optional[int] = None, timeout: Optional[int] = None, settings=None):
        self.settings = settings or default_settings
        self.max_results = max_results or self.settings.WEB_SEARCH_MAX_RESULTS
        self.timeout = timeout or self.settings.WEB_SEARCH_TIMEOUT
        self._available: Optional[bool] = None

    def is_available(self) -> bool:
        """Comprueba si hay acceso a Internet (con caché por instancia)."""
        if self._available is not None:
            return self._available

        for url in self._CONNECTIVITY_URLS:
            try:
                response = requests.get(url, timeout=self.timeout, allow_redirects=True)
                if response.status_code < 500:
                    self._available = True
                    return True
            except requests.RequestException:
                continue

        self._available = False
        return False

    def _query_variants(self, query: str) -> List[str]:
        """Genera variantes para mejorar la tasa de resultados de DuckDuckGo."""
        clean = re.sub(r"[¿?¡!]", " ", query)
        clean = re.sub(r"\s+", " ", clean).strip()

        variants = [query, clean]
        if clean:
            variants.extend(
                [
                    f"{clean} ficha técnica medicamento",
                    f"{clean} información médica",
                ]
            )

        # Deduplicar conservando el orden.
        seen = set()
        return [v for v in variants if v and not (v in seen or seen.add(v))]

    def _run_ddgs(self, query: str) -> List[Dict[str, str]]:
        from ddgs import DDGS

        with DDGS(timeout=self.timeout) as ddgs:
            results = list(ddgs.text(query, max_results=self.max_results * 3))

        return [
            {
                "title": r.get("title", ""),
                "href": r.get("href", r.get("url", "")),
                "body": r.get("body", r.get("snippet", "")),
            }
            for r in results
        ]

    def search(self, query: str) -> List[Dict[str, str]]:
        """
        Ejecuta una búsqueda web con variantes de consulta limitadas.

        Returns:
            Lista de resultados con las claves ``title``, ``href`` y ``body``.
            Devuelve una lista vacía si no hay Internet o no hay resultados.
        """
        query = (query or "").strip()
        if not query:
            return []

        if not self.is_available():
            logger.warning("Sin acceso a Internet: no se puede buscar en la web.")
            return []

        formatted: List[Dict[str, str]] = []
        last_error: Optional[Exception] = None

        # Máximo 3 variantes para acotar el tiempo de espera.
        for variant in self._query_variants(query)[:3]:
            try:
                formatted = self._run_ddgs(variant)
            except Exception as e:
                last_error = e
                # "No results found" es una respuesta normal de DuckDuckGo,
                # no un fallo real de conexión.
                if "no results" in str(e).lower():
                    logger.debug(f"Sin resultados para: {variant}")
                else:
                    logger.warning(f"La búsqueda web falló para '{variant}': {e}")
                continue

            if formatted:
                break

        if not formatted:
            if last_error and "no results" not in str(last_error).lower():
                logger.warning(f"La búsqueda web no devolvió resultados: {last_error}")
            else:
                logger.info("La búsqueda web no devolvió resultados.")
            return []

        if self.settings.WEB_SEARCH_MEDICAL_ONLY:
            trusted = [r for r in formatted if self.is_trusted_source(r["href"])]
            if len(trusted) != len(formatted):
                logger.info(
                    f"Se descartaron {len(formatted) - len(trusted)} resultados "
                    "de fuentes no médicas o no confiables."
                )
            formatted = trusted

        if not formatted:
            logger.info("La búsqueda no devolvió fuentes médicas confiables.")
            return []

        return formatted[: self.max_results]

    def search_as_context(self, query: str) -> str:
        """Devuelve los resultados web formateados como contexto para el LLM."""
        results = self.search(query)
        if not results:
            return ""

        blocks = []
        for i, result in enumerate(results, start=1):
            blocks.append(
                f"[Fuente web {i}] {result['title']}\n"
                f"URL: {result['href']}\n"
                f"{result['body']}"
            )
        return "\n\n".join(blocks)
