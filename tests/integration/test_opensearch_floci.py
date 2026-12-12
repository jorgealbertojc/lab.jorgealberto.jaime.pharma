"""
Tests de integración del backend OpenSearch contra Floci.

Requieren:
- Floci en ejecución con el dominio `pharma-docs`.
- Ollama con `nomic-embed-text` para validar la paridad con Chroma.

Crean índices y alias temporales con sufijo único y los eliminan al terminar.
"""

import uuid

import pytest
from langchain_core.documents import Document

from app.core.config import Settings
from app.core.exceptions import ConfigurationError
from app.ingestion.indexer import ChromaDocumentIndexer
from app.providers.opensearch_vector import (
    OpenSearchDocumentIndexer,
    OpenSearchDocumentStore,
    OpenSearchVectorStore,
    resolve_opensearch_endpoint,
)
from app.providers.local import ChromaVectorStore, OllamaEmbeddingsProvider

pytestmark = pytest.mark.integration

DOCS = {
    "corpus/ibuprofeno.txt": (
        "El ibuprofeno es un antiinflamatorio no esteroideo (AINE). "
        "Se usa para el dolor, la fiebre y la inflamación. "
        "La dosis habitual en adultos es de 400 mg cada 8 horas."
    ),
    "corpus/paracetamol.txt": (
        "El paracetamol es un analgésico y antipirético. "
        "La dosis máxima diaria en adultos es de 4 gramos. "
        "Es hepatotóxico en sobredosis."
    ),
    "corpus/omeprazol.txt": (
        "El omeprazol es un inhibidor de la bomba de protones. "
        "Se usa para el reflujo gastroesofágico y la úlcera gástrica."
    ),
}


def _settings(**overrides) -> Settings:
    suffix = uuid.uuid4().hex[:10]
    values = dict(
        _env_file=None,
        OPENSEARCH_INDEX=f"pharma_test_{suffix}_768",
        OPENSEARCH_ALIAS=f"pharma_test_alias_{suffix}",
        INGESTION_CHUNK_SIZE=120,
        INGESTION_CHUNK_OVERLAP=20,
    )
    values.update(overrides)
    return Settings(**values)


def _embeddings(settings):
    try:
        provider = OllamaEmbeddingsProvider(settings)
        embeddings = provider.get_embeddings()
        embeddings.embed_query("ping")
        return embeddings
    except Exception as exc:  # pragma: no cover - depende del entorno
        pytest.skip(f"Ollama no está disponible: {exc}")


def _require_opensearch(settings) -> None:
    try:
        endpoint = resolve_opensearch_endpoint(settings)
        from opensearchpy import OpenSearch

        client = OpenSearch(hosts=[endpoint], timeout=3)
        if not client.ping():
            raise RuntimeError("ping falso")
    except Exception as exc:  # pragma: no cover - depende del entorno
        pytest.skip(f"OpenSearch/Floci no está disponible: {exc}")


def _client(settings):
    from opensearchpy import OpenSearch

    endpoint = resolve_opensearch_endpoint(settings)
    if not endpoint.startswith(("http://", "https://")):
        endpoint = f"http://{endpoint}"
    return OpenSearch(
        hosts=[endpoint],
        timeout=settings.OPENSEARCH_TIMEOUT_SECONDS,
        http_compress=True,
    )


def _delete(settings) -> None:
    _client(settings).indices.delete(
        index=settings.OPENSEARCH_INDEX, ignore=[404]
    )


def _index_docs(settings, embeddings, docs=DOCS):
    indexer = OpenSearchDocumentIndexer(
        settings=settings,
        embeddings=embeddings,
    )
    for key, text in docs.items():
        indexer.reindex(key, text, sha256=f"sha-{key}")
    return indexer


def test_opensearch_index_search_filter_and_delete():
    settings = _settings()
    _require_opensearch(settings)
    embeddings = _embeddings(settings)
    indexer = _index_docs(settings, embeddings)

    try:
        store = OpenSearchDocumentStore(settings=settings)

        vector_store = OpenSearchVectorStore(
            k=1, settings=settings, embeddings=embeddings
        )
        results = vector_store.retrieve("¿Para qué sirve el ibuprofeno?")
        assert results
        assert "ibuprofeno" in results[0].page_content.lower()

        query_vector = embeddings.embed_query("dolor y fiebre")
        filtered = store.search(
            query_vector, k=3, filters={"key": "corpus/ibuprofeno.txt"}
        )
        assert filtered
        assert {doc.metadata["key"] for doc, _ in filtered} == {
            "corpus/ibuprofeno.txt"
        }
        assert 0.0 <= filtered[0][1] <= 1.0

        indexer.delete("corpus/paracetamol.txt")
        remaining = store.search(embeddings.embed_query("paracetamol"), k=3)
        assert all(
            doc.metadata.get("key") != "corpus/paracetamol.txt"
            for doc, _ in remaining
        )

        mapping = _client(settings).indices.get_mapping(
            index=settings.OPENSEARCH_INDEX
        )
        dimension = mapping[settings.OPENSEARCH_INDEX]["mappings"]["properties"][
            "vector_field"
        ]["dimension"]
        assert dimension == 768

        aliases = _client(settings).indices.get_alias(
            name=settings.OPENSEARCH_ALIAS
        )
        assert settings.OPENSEARCH_INDEX in aliases
    finally:
        _delete(settings)


def test_opensearch_detects_dimension_mismatch():
    settings = _settings()
    _require_opensearch(settings)
    store = OpenSearchDocumentStore(settings=settings, dimension=3)

    try:
        store.ensure_index()
        wrong = OpenSearchDocumentStore(settings=settings)
        with pytest.raises(ConfigurationError, match="dimensión"):
            wrong.ensure_index()
    finally:
        _delete(settings)


def test_opensearch_alias_swap_changes_search_target():
    settings = _settings()
    _require_opensearch(settings)
    embeddings = _embeddings(settings)
    second_index = f"{settings.OPENSEARCH_INDEX}_v2"
    client = _client(settings)

    try:
        indexer = _index_docs(settings, embeddings)
        second_store = OpenSearchDocumentStore(
            settings=settings,
            index_name=second_index,
            alias=None,
        )
        second_store.ensure_index()
        second_store.index_documents(
            [Document(page_content="Contenido nuevo sobre vacunas.", metadata={"key": "corpus/vacunas.txt"})],
            ids=["corpus__vacunas.txt:0"],
            vectors=[embeddings.embed_query("Contenido nuevo sobre vacunas.")],
        )

        store = OpenSearchDocumentStore(settings=settings)
        store.swap_alias(second_index)

        aliases = client.indices.get_alias(name=settings.OPENSEARCH_ALIAS)
        assert second_index in aliases
        assert settings.OPENSEARCH_INDEX not in aliases

        vector_store = OpenSearchVectorStore(
            k=1, settings=settings, embeddings=embeddings
        )
        results = vector_store.retrieve("vacunas")
        assert results
        assert results[0].metadata["key"] == "corpus/vacunas.txt"
    finally:
        client.indices.delete(index=settings.OPENSEARCH_INDEX, ignore=[404])
        client.indices.delete(index=second_index, ignore=[404])


def test_opensearch_chroma_parity_top_result():
    """La primera respuesta coincide con Chroma para consultas representativas."""
    settings = _settings()
    _require_opensearch(settings)
    embeddings = _embeddings(settings)

    chroma_settings = settings.model_copy(
        update={"CHROMA_COLLECTION_NAME": f"parity_{uuid.uuid4().hex[:10]}"}
    )

    try:
        _index_docs(settings, embeddings)
        opensearch = OpenSearchVectorStore(
            k=1, settings=settings, embeddings=embeddings
        )

        chroma_indexer = ChromaDocumentIndexer(
            settings=chroma_settings, embeddings=embeddings
        )
        for key, text in DOCS.items():
            chroma_indexer.reindex(key, text, sha256=f"sha-{key}")
        chroma = ChromaVectorStore(k=1, settings=chroma_settings)

        for query in (
            "¿Para qué sirve el ibuprofeno?",
            "dosis máxima de paracetamol",
            "reflujo gastroesofágico",
        ):
            os_docs = opensearch.retrieve(query)
            chroma_docs = chroma.retrieve(query)
            assert os_docs and chroma_docs
            assert os_docs[0].metadata["key"] == chroma_docs[0].metadata["key"]
    finally:
        _delete(settings)
        try:
            chroma_indexer.clear()
        except Exception:
            pass
