"""
Adaptador de base vectorial sobre OpenSearch.

Implementa dos piezas complementarias:

- ``OpenSearchVectorStore``: recuperación de fragmentos para el agente.
- ``OpenSearchDocumentIndexer``: indexación incremental del pipeline S3 → SQS.

El índice se crea con un mapping k-NN explícito y un alias estable
(``pharma_docs`` por defecto). El nombre real del índice incluye modelo y
dimensión (``pharma_docs_nomic_768``) para no mezclar embeddings de modelos
distintos. La relevancia que devuelve OpenSearch con ``cosinesimil`` ya está en
el rango 0-1, que es lo que espera la cascada del agente.

En local el endpoint se resuelve desde Floci cuando ``OPENSEARCH_ENDPOINT``
está vacío. En staging se configura explícitamente y se usa HTTPS/IAM.
"""

from __future__ import annotations

import logging
import math
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from langchain_core.documents import Document
from langchain_core.embeddings import Embeddings

from app.core.config import settings as default_settings
from app.core.exceptions import ConfigurationError

logger = logging.getLogger(__name__)

_UNSET = object()

VECTOR_FIELD = "vector_field"
TEXT_FIELD = "text"
METADATA_FIELD = "metadata"


def _doc_id(key: str) -> str:
    """ID estable y apto para OpenSearch a partir de la clave S3."""
    return key.replace("/", "__")


def _cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if not norm_a or not norm_b:
        return 0.0
    return dot / (norm_a * norm_b)


def resolve_opensearch_endpoint(settings=None) -> str:
    """
    Devuelve el endpoint de OpenSearch.

    Prioridad:
    1. ``OPENSEARCH_ENDPOINT`` configurado explícitamente.
    2. Endpoint del dominio `OPENSEARCH_DOMAIN` resuelto desde Floci/AWS con
       la API de OpenSearch Service.
    """
    settings = settings or default_settings
    if settings.OPENSEARCH_ENDPOINT:
        return settings.OPENSEARCH_ENDPOINT

    if not settings.AWS_ENDPOINT_URL or not settings.OPENSEARCH_DOMAIN:
        raise ConfigurationError(
            "OpenSearch requiere OPENSEARCH_ENDPOINT o un dominio resoluble "
            "desde AWS_ENDPOINT_URL/OPENSEARCH_DOMAIN."
        )

    import boto3

    kwargs: Dict[str, Any] = {
        "endpoint_url": settings.AWS_ENDPOINT_URL,
        "region_name": settings.AWS_DEFAULT_REGION,
    }
    if settings.AWS_ACCESS_KEY_ID:
        kwargs["aws_access_key_id"] = settings.AWS_ACCESS_KEY_ID
    secret = settings.AWS_SECRET_ACCESS_KEY
    if secret and secret.get_secret_value():
        kwargs["aws_secret_access_key"] = secret.get_secret_value()

    client = boto3.client("opensearch", **kwargs)
    response = client.describe_domain(DomainName=settings.OPENSEARCH_DOMAIN)
    endpoint = ((response or {}).get("DomainStatus") or {}).get("Endpoint")
    if not endpoint:
        raise ConfigurationError(
            f"El dominio OpenSearch '{settings.OPENSEARCH_DOMAIN}' no tiene "
            "endpoint disponible."
        )
    return endpoint


class OpenSearchDocumentStore:
    """
    Capa de bajo nivel sobre un índice OpenSearch con k-NN.

    Gestiona el mapping, el alias y las operaciones de escritura/lectura. No
    depende de embeddings: el vector se pasa ya calculado.
    """

    def __init__(
        self,
        settings=None,
        client=None,
        index_name: Optional[str] = None,
        alias: Any = _UNSET,
        dimension: Optional[int] = None,
        refresh: str = "wait_for",
    ):
        self.settings = settings or default_settings
        self._client = client
        self.index_name = index_name or self.settings.OPENSEARCH_INDEX
        self.alias = self.settings.OPENSEARCH_ALIAS if alias is _UNSET else alias
        self._dimension = dimension
        self.refresh = refresh
        self._ensured = False

    # ------------------------------------------------------------
    # Cliente e índice
    # ------------------------------------------------------------
    def client(self):
        if self._client is None:
            from opensearchpy import OpenSearch

            endpoint = resolve_opensearch_endpoint(self.settings)
            if not endpoint.startswith(("http://", "https://")):
                scheme = "https" if self.settings.OPENSEARCH_USE_SSL else "http"
                endpoint = f"{scheme}://{endpoint}"

            kwargs: Dict[str, Any] = {
                "hosts": [endpoint],
                "timeout": self.settings.OPENSEARCH_TIMEOUT_SECONDS,
                "max_retries": 2,
                "retry_on_timeout": True,
            }
            if self.settings.OPENSEARCH_USERNAME:
                password = self.settings.OPENSEARCH_PASSWORD
                kwargs["http_auth"] = (
                    self.settings.OPENSEARCH_USERNAME,
                    password.get_secret_value() if password else "",
                )
            if self.settings.OPENSEARCH_USE_SSL or endpoint.startswith("https://"):
                kwargs["use_ssl"] = True
                kwargs["verify_certs"] = self.settings.OPENSEARCH_VERIFY_CERTS

            self._client = OpenSearch(**kwargs)
        return self._client

    @property
    def dimension(self) -> int:
        if self._dimension is None:
            self._dimension = self.settings.embeddings_dimension()
        if not self._dimension:
            raise ConfigurationError(
                "No se pudo determinar la dimensión de embeddings; configura "
                "EMBEDDINGS_PROVIDER y EMBEDDINGS_BEDROCK_MODEL_ID o usa Ollama."
            )
        return self._dimension

    def _mapping(self) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "settings": {
                "index": {
                    "knn": True,
                    "knn.algo_param.ef_search": 512,
                }
            },
            "mappings": {
                "properties": {
                    TEXT_FIELD: {"type": "text"},
                    VECTOR_FIELD: {
                        "type": "knn_vector",
                        "dimension": self.dimension,
                        "method": {
                            "name": "hnsw",
                            "space_type": "cosinesimil",
                            "engine": "lucene",
                            "parameters": {"ef_construction": 512, "m": 16},
                        },
                    },
                    METADATA_FIELD: {"type": "object", "dynamic": True},
                    "key": {"type": "keyword"},
                    "sha256": {"type": "keyword"},
                    "chunk_index": {"type": "integer"},
                }
            },
        }
        if self.alias:
            body["aliases"] = {self.alias: {"is_write_index": True}}
        return body

    def ensure_index(self) -> None:
        """Crea el índice y el alias si no existen y valida la dimensión."""
        if self._ensured:
            return

        if not self.index_name:
            raise ConfigurationError(
                "OPENSEARCH_INDEX no está definido en la configuración."
            )

        client = self.client()
        if client.indices.exists(index=self.index_name):
            self._validate_dimension()
            self._ensure_alias()
        else:
            logger.info(
                "Creando índice OpenSearch '%s' (dimensión %s) con alias '%s'.",
                self.index_name,
                self.dimension,
                self.alias or "-",
            )
            client.indices.create(index=self.index_name, body=self._mapping())

        self._ensured = True

    def _validate_dimension(self) -> None:
        response = self.client().indices.get_mapping(index=self.index_name)
        properties = (
            (response or {})
            .get(self.index_name, {})
            .get("mappings", {})
            .get("properties", {})
        )
        mapping = properties.get(VECTOR_FIELD, {})
        existing = mapping.get("dimension")
        method = mapping.get("method", {}) or {}
        if existing is None:
            existing = method.get("dimension")

        expected = self.settings.embeddings_dimension()
        if existing is not None and expected is not None and int(existing) != int(expected):
            raise ConfigurationError(
                f"El índice '{self.index_name}' tiene dimensión {existing}, "
                f"pero los embeddings configurados usan {expected}. "
                "Crea un índice nuevo con la dimensión correcta y cambia el alias."
            )
        if existing is not None and self._dimension is not None and int(existing) != int(self._dimension):
            raise ConfigurationError(
                f"El índice '{self.index_name}' tiene dimensión {existing}, "
                f"pero se esperaba {self._dimension}."
            )

    def _ensure_alias(self) -> None:
        if not self.alias:
            return
        try:
            existing = self.client().indices.get_alias(name=self.alias)
        except Exception:
            existing = None

        if existing:
            if self.index_name not in existing:
                logger.warning(
                    "El alias '%s' apunta a %s y no a '%s'. Las lecturas usan "
                    "el alias; para escribir en este índice usa swap_alias().",
                    self.alias,
                    list(existing),
                    self.index_name,
                )
            return

        self.client().indices.put_alias(
            index=self.index_name, name=self.alias, body={"is_write_index": True}
        )
        logger.info("Alias '%s' creado sobre '%s'.", self.alias, self.index_name)

    def swap_alias(self, new_index: str) -> None:
        """Mueve el alias de forma atómica al índice indicado."""
        if not self.alias:
            return
        actions: List[Dict[str, Any]] = []
        try:
            current = self.client().indices.get_alias(name=self.alias)
            for index in current:
                actions.append({"remove": {"index": index, "alias": self.alias}})
        except Exception:
            pass
        actions.append({"add": {"index": new_index, "alias": self.alias}})
        self.client().indices.update_aliases(body={"actions": actions})

    def clear(self) -> None:
        """Elimina el índice completo (y su alias) para reindexar desde cero."""
        self.client().indices.delete(index=self.index_name, ignore=[404])
        self._ensured = False
        logger.info("Índice OpenSearch '%s' eliminado.", self.index_name)

    # ------------------------------------------------------------
    # Escritura
    # ------------------------------------------------------------
    def index_documents(
        self,
        documents: Iterable[Document],
        ids: Sequence[str],
        vectors: Sequence[Sequence[float]],
    ) -> int:
        self.ensure_index()
        operations: List[Dict[str, Any]] = []
        count = 0
        for document, doc_id, vector in zip(documents, ids, vectors):
            metadata = dict(document.metadata or {})
            operations.append(
                {"index": {"_index": self.index_name, "_id": doc_id}}
            )
            operations.append(
                {
                    TEXT_FIELD: document.page_content,
                    VECTOR_FIELD: list(vector),
                    METADATA_FIELD: metadata,
                    "key": metadata.get("key"),
                    "sha256": metadata.get("sha256"),
                    "chunk_index": metadata.get("chunk_index"),
                }
            )
            count += 1

        if not operations:
            return 0

        self.client().bulk(body=operations, refresh=self.refresh)
        return count

    def delete(self, key: str) -> None:
        self.ensure_index()
        self.client().delete_by_query(
            index=self.index_name,
            body={"query": {"term": {"key": key}}},
            refresh=True,
            ignore=[404],
        )

    # ------------------------------------------------------------
    # Lectura
    # ------------------------------------------------------------
    def search(
        self,
        vector: Sequence[float],
        k: int = 4,
        filters: Optional[Dict[str, Any]] = None,
    ) -> List[Tuple[Document, float]]:
        self.ensure_index()
        knn: Dict[str, Any] = {"vector": list(vector), "k": k}
        if filters:
            knn["filter"] = self._build_filter(filters)

        response = self.client().search(
            index=self.alias or self.index_name,
            body={"size": k, "query": {"knn": {VECTOR_FIELD: knn}}},
        )

        results: List[Tuple[Document, float]] = []
        for hit in (response.get("hits", {}) or {}).get("hits", []):
            source = hit.get("_source", {}) or {}
            metadata = dict(source.get(METADATA_FIELD) or {})
            if "key" in source and "key" not in metadata:
                metadata["key"] = source["key"]
            if "sha256" in source and "sha256" not in metadata:
                metadata["sha256"] = source["sha256"]
            document = Document(
                page_content=source.get(TEXT_FIELD, ""),
                metadata=metadata,
            )
            score = float(hit.get("_score") or 0.0)
            results.append((document, max(0.0, min(1.0, score))))
        return results

    @staticmethod
    def _build_filter(filters: Dict[str, Any]) -> Dict[str, Any]:
        clauses = []
        for field, value in filters.items():
            target = field if field in {"key", "sha256"} else f"{METADATA_FIELD}.{field}"
            if isinstance(value, (list, tuple, set)):
                clauses.append({"terms": {target: list(value)}})
            else:
                clauses.append({"term": {target: value}})
        return {"bool": {"filter": clauses}}


class OpenSearchVectorStore:
    """Adaptador de la base vectorial OpenSearch para el agente."""

    def __init__(
        self,
        k: int = 4,
        search_type: Any = "similarity",
        score_threshold: Optional[float] = None,
        fetch_k: Optional[int] = None,
        lambda_mult: float = 0.5,
        embeddings: Optional[Embeddings] = None,
        settings=None,
        client=None,
        store: Optional[OpenSearchDocumentStore] = None,
    ):
        self.k = k
        self.search_type = search_type
        self.score_threshold = score_threshold
        self.fetch_k = fetch_k
        self.lambda_mult = lambda_mult
        self.settings = settings or default_settings
        self._embeddings = embeddings
        self._store = store or OpenSearchDocumentStore(
            settings=self.settings, client=client
        )

        if self._search_type == "similarity_score_threshold":
            if self.score_threshold is None:
                raise ValueError(
                    "score_threshold es obligatorio para "
                    "search_type='similarity_score_threshold'"
                )

    @property
    def _search_type(self) -> str:
        return str(getattr(self.search_type, "value", self.search_type))

    @property
    def embeddings(self) -> Embeddings:
        if self._embeddings is None:
            from app.rag.embeddings import get_embeddings

            self._embeddings = get_embeddings()
        return self._embeddings

    @property
    def store(self) -> OpenSearchDocumentStore:
        return self._store

    def _embed(self, query: str) -> List[float]:
        return list(self.embeddings.embed_query(query))

    def _search(self, query: str, k: int) -> List[Tuple[Document, float]]:
        if not query or not query.strip():
            return []
        return self.store.search(self._embed(query), k=k)

    @staticmethod
    def _mmr(
        candidates: List[Tuple[Document, float]],
        query: str,
        k: int,
        lambda_mult: float,
        embeddings: Embeddings,
    ) -> List[Tuple[Document, float]]:
        if not candidates:
            return []
        query_vector = embeddings.embed_query(query)
        vectors = [
            embeddings.embed_query(document.page_content)
            for document, _ in candidates
        ]

        selected: List[int] = []
        remaining = list(range(len(candidates)))
        while remaining and len(selected) < k:
            best_index = None
            best_score = float("-inf")
            for index in remaining:
                relevance = _cosine(query_vector, vectors[index])
                diversity = max(
                    (_cosine(vectors[index], vectors[chosen]) for chosen in selected),
                    default=0.0,
                )
                score = lambda_mult * relevance - (1 - lambda_mult) * diversity
                if score > best_score:
                    best_score = score
                    best_index = index
            if best_index is None:
                break
            selected.append(best_index)
            remaining.remove(best_index)

        return [candidates[index] for index in selected]

    def retrieve(self, query: str) -> List[Document]:
        return [document for document, _ in self._retrieve_scored(query)]

    def _retrieve_scored(self, query: str) -> List[Tuple[Document, float]]:
        if self._search_type == "mmr":
            fetch_k = self.fetch_k or self.k
            candidates = self._search(query, fetch_k)
            return self._mmr(
                candidates,
                query,
                self.k,
                self.lambda_mult,
                self.embeddings,
            )

        results = self._search(query, self.k)
        if self._search_type == "similarity_score_threshold":
            threshold = self.score_threshold or 0.0
            results = [(doc, score) for doc, score in results if score >= threshold]
        return results

    def retrieve_with_scores(self, query: str) -> List[Tuple[Document, float]]:
        if self._search_type != "similarity":
            raise ValueError(
                "retrieve_with_scores solo está disponible con "
                f"search_type='similarity'. Actual: {self.search_type}"
            )
        return self._search(query, self.k)

    def retrieve_with_relevance(self, query: str) -> List[Tuple[Document, float]]:
        return self._retrieve_scored(query)

    def retrieve_as_context(self, query: str) -> str:
        documents = self.retrieve(query)
        if not documents:
            return "No se encontró información relevante."
        return "\n\n".join(document.page_content for document in documents)


class OpenSearchDocumentIndexer:
    """Indexador incremental sobre OpenSearch con metadatos de origen S3."""

    def __init__(
        self,
        settings=None,
        embeddings: Optional[Embeddings] = None,
        store: Optional[OpenSearchDocumentStore] = None,
        chunk_size: Optional[int] = None,
        chunk_overlap: Optional[int] = None,
    ):
        self.settings = settings or default_settings
        self._embeddings = embeddings
        self._store = store
        self.chunk_size = chunk_size or self.settings.INGESTION_CHUNK_SIZE
        self.chunk_overlap = (
            chunk_overlap
            if chunk_overlap is not None
            else self.settings.INGESTION_CHUNK_OVERLAP
        )

    @property
    def embeddings(self) -> Embeddings:
        if self._embeddings is None:
            from app.rag.embeddings import get_embeddings

            self._embeddings = get_embeddings()
        return self._embeddings

    @property
    def store(self) -> OpenSearchDocumentStore:
        if self._store is None:
            self._store = OpenSearchDocumentStore(settings=self.settings)
        return self._store

    def _split(self, key: str, text: str, sha256: Optional[str]) -> List[Document]:
        from langchain_text_splitters import RecursiveCharacterTextSplitter

        metadata = {"source": "s3", "key": key}
        if sha256:
            metadata["sha256"] = sha256

        splitter = RecursiveCharacterTextSplitter(
            chunk_size=self.chunk_size,
            chunk_overlap=self.chunk_overlap,
        )
        return splitter.split_documents(
            [Document(page_content=text, metadata=metadata)]
        )

    def reindex(self, key: str, text: str, sha256: Optional[str] = None) -> int:
        chunks = self._split(key, text, sha256)
        self.delete(key)
        if not chunks:
            return 0

        ids = []
        for index, chunk in enumerate(chunks):
            chunk.metadata["chunk_index"] = index
            ids.append(f"{_doc_id(key)}:{index}")

        vectors = self.embeddings.embed_documents(
            [chunk.page_content for chunk in chunks]
        )
        indexed = self.store.index_documents(chunks, ids=ids, vectors=vectors)
        logger.info("Reindexado s3://%s: %s fragmentos.", key, indexed)
        return indexed

    def delete(self, key: str) -> None:
        self.store.delete(key)
        logger.info("Eliminados fragmentos de s3://%s.", key)

    def clear(self) -> None:
        self.store.clear()
        logger.info("Índice vectorial eliminado para reindexar desde cero.")


def build_document_indexer(settings=None):
    """Selecciona el indexador según ``VECTOR_BACKEND``."""
    settings = settings or default_settings
    from app.core.enums import VectorBackends

    if settings.VECTOR_BACKEND == VectorBackends.OPENSEARCH:
        return OpenSearchDocumentIndexer(settings=settings)

    from app.ingestion.indexer import ChromaDocumentIndexer

    return ChromaDocumentIndexer(settings=settings)
