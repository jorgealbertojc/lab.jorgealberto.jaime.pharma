"""Tests unitarios del adaptador OpenSearch y de embeddings Bedrock."""

import json

import pytest

from app.core.config import Settings
from app.core.exceptions import ConfigurationError
from app.providers.bedrock_embeddings import (
    BedrockEmbeddingsProvider,
    BedrockTitanEmbeddings,
)
from app.providers.opensearch_vector import (
    OpenSearchDocumentIndexer,
    OpenSearchDocumentStore,
    OpenSearchVectorStore,
    resolve_opensearch_endpoint,
)
from app.rag.enums import SearchType
from langchain_core.documents import Document


def _settings(**overrides) -> Settings:
    defaults = dict(
        _env_file=None,
        APP_ENV="floci",
        EMBEDDINGS_PROVIDER="ollama",
        OPENSEARCH_ENDPOINT="http://localhost:9200",
        OPENSEARCH_INDEX="pharma_docs_nomic_768",
        OPENSEARCH_ALIAS="pharma_docs",
        INGESTION_CHUNK_SIZE=50,
        INGESTION_CHUNK_OVERLAP=0,
    )
    defaults.update(overrides)
    return Settings(**defaults)


class FakeEmbeddings:
    def embed_documents(self, texts):
        return [self.embed_query(text) for text in texts]

    def embed_query(self, text):
        base = float(len(text) % 7 + 1)
        return [base, 1.0, 0.5]


class FakeIndices:
    def __init__(self, mapping=None, alias=None):
        self.mapping = mapping
        self.alias = alias
        self.index_name = None
        self.created = None
        self.put_alias_calls = []
        self.deleted = None
        self.updated_aliases = None

    def exists(self, index):
        return self.mapping is not None

    def create(self, index, body):
        self.created = (index, body)
        self.index_name = index
        self.mapping = body.get("mappings")
        if body.get("aliases"):
            self.alias = list(body["aliases"])[0]
        return {"acknowledged": True}

    def get_mapping(self, index):
        return {index: {"mappings": self.mapping}}

    def get_alias(self, name):
        if not self.alias:
            raise Exception("alias no existe")
        return {self.index_name or "pharma_docs_nomic_768": {"aliases": {self.alias: {}}}}

    def put_alias(self, index, name, body=None):
        self.alias = name
        self.put_alias_calls.append((index, name))

    def delete(self, index, ignore=None):
        self.deleted = index
        return {"acknowledged": True}

    def update_aliases(self, body):
        self.updated_aliases = body
        return {"acknowledged": True}


class FakeClient:
    def __init__(self, mapping=None, alias=None, hits=None):
        self.indices = FakeIndices(mapping=mapping, alias=alias)
        self.hits = hits or []
        self.bulk_calls = []
        self.search_calls = []
        self.delete_calls = []

    def bulk(self, body, refresh=None):
        self.bulk_calls.append((body, refresh))
        return {"errors": False}

    def search(self, index, body):
        self.search_calls.append((index, body))
        return {"hits": {"hits": self.hits}}

    def delete_by_query(self, index, body, refresh=None, ignore=None):
        self.delete_calls.append((index, body))
        return {"deleted": 1}


def _hit(text, score, metadata=None, key=None):
    source = {"text": text, "metadata": metadata or {}}
    if key:
        source["key"] = key
    return {"_source": source, "_score": score}


# ------------------------------------------------------------
# Índice y mapping
# ------------------------------------------------------------

def test_ensure_index_creates_knn_mapping_and_alias():
    client = FakeClient()
    store = OpenSearchDocumentStore(settings=_settings(), client=client)

    store.ensure_index()

    index, body = client.indices.created
    assert index == "pharma_docs_nomic_768"
    assert body["aliases"] == {"pharma_docs": {"is_write_index": True}}
    vector = body["mappings"]["properties"]["vector_field"]
    assert vector["dimension"] == 768
    assert vector["method"]["space_type"] == "cosinesimil"
    assert vector["method"]["engine"] == "lucene"


def test_dimension_mismatch_raises_configuration_error():
    mapping = {
        "properties": {
            "vector_field": {"type": "knn_vector", "dimension": 384}
        }
    }
    client = FakeClient(mapping=mapping, alias="pharma_docs")
    store = OpenSearchDocumentStore(settings=_settings(), client=client)

    with pytest.raises(ConfigurationError, match="dimensión 384"):
        store.ensure_index()


def test_alias_pointing_elsewhere_only_warns():
    mapping = {"properties": {"vector_field": {"dimension": 768}}}
    client = FakeClient(mapping=mapping, alias="pharma_docs")
    client.indices.index_name = "otro_indice"
    store = OpenSearchDocumentStore(settings=_settings(), client=client)

    store.ensure_index()

    assert client.indices.put_alias_calls == []


def test_swap_alias_moves_atomically():
    client = FakeClient(mapping={"properties": {"vector_field": {"dimension": 768}}}, alias="pharma_docs")
    store = OpenSearchDocumentStore(settings=_settings(), client=client)
    store.ensure_index()

    store.swap_alias("pharma_docs_titan_1024")

    actions = client.indices.updated_aliases["actions"]
    assert {"remove": {"index": "pharma_docs_nomic_768", "alias": "pharma_docs"}} in actions
    assert {"add": {"index": "pharma_docs_titan_1024", "alias": "pharma_docs"}} in actions


# ------------------------------------------------------------
# Escritura / lectura
# ------------------------------------------------------------

def test_index_documents_bulk_and_search_filter():
    client = FakeClient(hits=[_hit("Ibuprofeno 400 mg", 0.91, {"source": "s3"}, key="guia.txt")])
    store = OpenSearchDocumentStore(settings=_settings(), client=client)

    documents = [
        Document(page_content="Ibuprofeno 400 mg", metadata={"key": "guia.txt", "sha256": "abc"}),
    ]
    store.index_documents(documents, ids=["guia.txt:0"], vectors=[[1.0, 0.0, 0.0]])

    body, refresh = client.bulk_calls[0]
    assert refresh == "wait_for"
    assert body[0] == {"index": {"_index": "pharma_docs_nomic_768", "_id": "guia.txt:0"}}
    assert body[1]["text"] == "Ibuprofeno 400 mg"
    assert body[1]["key"] == "guia.txt"
    assert body[1]["metadata"]["sha256"] == "abc"

    results = store.search([1.0, 0.0, 0.0], k=2, filters={"key": "guia.txt"})
    _, search_body = client.search_calls[0]
    assert search_body["size"] == 2
    assert search_body["query"]["knn"]["vector_field"]["filter"] == {
        "bool": {"filter": [{"term": {"key": "guia.txt"}}]}
    }
    assert results[0][0].page_content == "Ibuprofeno 400 mg"
    assert results[0][1] == 0.91


def test_delete_by_key_uses_delete_by_query():
    client = FakeClient(mapping={"properties": {"vector_field": {"dimension": 768}}}, alias="pharma_docs")
    store = OpenSearchDocumentStore(settings=_settings(), client=client)

    store.delete("corpus/guia.txt")

    _, body = client.delete_calls[0]
    assert body == {"query": {"term": {"key": "corpus/guia.txt"}}}


def test_clear_deletes_index():
    client = FakeClient(mapping={"properties": {"vector_field": {"dimension": 768}}}, alias="pharma_docs")
    store = OpenSearchDocumentStore(settings=_settings(), client=client)

    store.clear()

    assert client.indices.deleted == "pharma_docs_nomic_768"
    assert store._ensured is False


# ------------------------------------------------------------
# Recuperación
# ------------------------------------------------------------

def test_vector_store_retrieve_with_relevance_filters_threshold():
    client = FakeClient(
        hits=[
            _hit("muy relevante", 0.9),
            _hit("poco relevante", 0.2),
        ]
    )
    store = OpenSearchDocumentStore(settings=_settings(), client=client)
    vector_store = OpenSearchVectorStore(
        k=2,
        score_threshold=0.5,
        search_type=SearchType.SIMILARITY_SCORE_THRESHOLD,
        settings=_settings(),
        embeddings=FakeEmbeddings(),
        store=store,
    )

    results = vector_store.retrieve_with_relevance("ibuprofeno")

    assert [doc.page_content for doc, _ in results] == ["muy relevante"]


def test_vector_store_mmr_diversifies_duplicates():
    client = FakeClient(
        hits=[
            _hit("AAAA", 0.9),
            _hit("AAAA", 0.8),
            _hit("BBBBBBBBBBBBBB", 0.7),
        ]
    )
    store = OpenSearchDocumentStore(settings=_settings(), client=client)
    vector_store = OpenSearchVectorStore(
        k=2,
        search_type=SearchType.MMR,
        fetch_k=3,
        lambda_mult=0.5,
        settings=_settings(),
        embeddings=FakeEmbeddings(),
        store=store,
    )

    documents = vector_store.retrieve("consulta")

    assert len(documents) == 2
    assert documents[0].page_content == "AAAA"
    assert documents[1].page_content == "BBBBBBBBBBBBBB"


def test_vector_store_empty_query_returns_empty():
    vector_store = OpenSearchVectorStore(
        settings=_settings(), embeddings=FakeEmbeddings(), store=FakeClient()
    )

    assert vector_store.retrieve("   ") == []


def test_indexer_reindex_replaces_and_tags_chunks():
    client = FakeClient(
        mapping={"properties": {"vector_field": {"dimension": 768}}},
        alias="pharma_docs",
    )
    store = OpenSearchDocumentStore(settings=_settings(), client=client)
    indexer = OpenSearchDocumentIndexer(
        settings=_settings(),
        embeddings=FakeEmbeddings(),
        store=store,
        chunk_size=20,
        chunk_overlap=0,
    )

    chunks = indexer.reindex("corpus/guia.txt", "Ibuprofeno 400 mg cada 8 horas.", "sha1")

    assert chunks >= 1
    assert client.delete_calls[0][1] == {"query": {"term": {"key": "corpus/guia.txt"}}}
    body, _ = client.bulk_calls[0]
    indexed = body[1::2]
    assert all(doc["key"] == "corpus/guia.txt" for doc in indexed)
    assert all(doc["sha256"] == "sha1" for doc in indexed)
    assert [doc["chunk_index"] for doc in indexed] == list(range(chunks))


def test_resolve_endpoint_prefers_explicit_value():
    assert (
        resolve_opensearch_endpoint(_settings(OPENSEARCH_ENDPOINT="http://os:9200"))
        == "http://os:9200"
    )


def test_resolve_endpoint_requires_floci_when_empty():
    with pytest.raises(ConfigurationError, match="OPENSEARCH_ENDPOINT"):
        resolve_opensearch_endpoint(
            _settings(OPENSEARCH_ENDPOINT="", AWS_ENDPOINT_URL="", OPENSEARCH_DOMAIN="")
        )


# ------------------------------------------------------------
# Embeddings Bedrock
# ------------------------------------------------------------

class FakeBody:
    def __init__(self, payload):
        self.payload = payload

    def read(self):
        return json.dumps(self.payload).encode()


class FakeBedrockClient:
    def __init__(self):
        self.calls = []

    def invoke_model(self, **kwargs):
        self.calls.append(kwargs)
        return {"body": FakeBody({"embedding": [0.1, 0.2, 0.3]})}


def test_bedrock_titan_embeddings_contract():
    client = FakeBedrockClient()
    embeddings = BedrockTitanEmbeddings(
        client=client, model_id="amazon.titan-embed-text-v2:0", dimensions=1024
    )

    assert embeddings.embed_query("ibuprofeno") == [0.1, 0.2, 0.3]
    assert embeddings.embed_documents(["a", "b"]) == [
        [0.1, 0.2, 0.3],
        [0.1, 0.2, 0.3],
    ]
    body = json.loads(client.calls[0]["body"])
    assert body["dimensions"] == 1024


def test_bedrock_provider_requires_model_id():
    provider = BedrockEmbeddingsProvider(_settings(EMBEDDINGS_BEDROCK_MODEL_ID=""))

    with pytest.raises(ConfigurationError, match="EMBEDDINGS_BEDROCK_MODEL_ID"):
        provider.get_embeddings()
