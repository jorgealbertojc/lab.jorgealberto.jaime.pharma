"""
Tests del pipeline de ingesta S3 -> SQS -> índice.
"""

import json
from types import SimpleNamespace

from app.ingestion.events import parse_s3_events
from app.ingestion.indexer import ChromaDocumentIndexer
from app.ingestion.worker import IngestionWorker
from app.providers.opensearch_vector import (
    OpenSearchDocumentIndexer,
    build_document_indexer,
)


class FakeRepository:
    def __init__(self, documents=None):
        self.documents = documents or {}
        self.sha = {key: "abc123" for key in self.documents}

    def get_text_document(self, key):
        return self.documents.get(key)

    def document_sha256(self, key):
        return self.sha.get(key)


class FakeIndexer:
    def __init__(self, fail=False):
        self.reindexed = []
        self.deleted = []
        self.fail = fail

    def reindex(self, key, text, sha256=None):
        if self.fail:
            raise RuntimeError("fallo de indexación")
        self.reindexed.append((key, text, sha256))
        return 2

    def delete(self, key):
        self.deleted.append(key)


class FakeQueue:
    def __init__(self, messages=None):
        self.messages = list(messages or [])
        self.deleted = []
        self.received_kwargs = None

    def receive_messages(self, max_messages=None, wait_time_seconds=None):
        self.received_kwargs = (max_messages, wait_time_seconds)
        messages, self.messages = self.messages, []
        return messages

    def delete(self, message):
        self.deleted.append(message["MessageId"])


class FakeVectorStore:
    def __init__(self):
        self.added = []
        self.deleted_where = []

    def add_documents(self, documents, ids=None):
        self.added.append((documents, ids))
        return ids or []

    def delete(self, where=None):
        self.deleted_where.append(where)

    def delete_collection(self):
        self.collection_deleted = True


def _s3_message(event_name, key, bucket="pharma-docs"):
    body = {
        "Records": [
            {
                "eventName": event_name,
                "s3": {
                    "bucket": {"name": bucket},
                    "object": {"key": key, "size": 10, "eTag": "etag"},
                },
            }
        ]
    }
    return {"MessageId": "m1", "Body": json.dumps(body)}


def _worker(repository=None, indexer=None, queue=None):
    return IngestionWorker(
        settings=object(),
        repository=repository or FakeRepository(),
        indexer=indexer or FakeIndexer(),
        queue=queue or FakeQueue(),
    )


def test_parse_s3_created_event_decodes_key():
    event = parse_s3_events(_s3_message("ObjectCreated:Put", "corpus/guia%20farmacia.txt")["Body"])[0]

    assert event.is_created is True
    assert event.is_removed is False
    assert event.key == "corpus/guia farmacia.txt"
    assert event.bucket == "pharma-docs"


def test_parse_s3_removed_event():
    event = parse_s3_events(_s3_message("ObjectRemoved:Delete", "corpus/guia.txt")["Body"])[0]

    assert event.is_removed is True
    assert event.is_created is False


def test_parse_ignores_test_event_and_invalid_json():
    test_event = json.dumps({"Service": "Amazon S3", "Event": "s3:TestEvent"})
    assert parse_s3_events(test_event) == []
    assert parse_s3_events("no es json") == []
    assert parse_s3_events("") == []


def test_worker_indexes_created_document():
    repository = FakeRepository({"corpus/guia.txt": "Ibuprofeno 400 mg"})
    indexer = FakeIndexer()
    worker = _worker(repository=repository, indexer=indexer)

    result = worker.handle_message(_s3_message("ObjectCreated:Put", "corpus/guia.txt"))

    assert result.created == 1
    assert result.failed == 0
    assert indexer.reindexed == [("corpus/guia.txt", "Ibuprofeno 400 mg", "abc123")]


def test_worker_deletes_removed_document():
    indexer = FakeIndexer()
    worker = _worker(indexer=indexer)

    result = worker.handle_message(_s3_message("ObjectRemoved:Delete", "corpus/guia.txt"))

    assert result.deleted == 1
    assert indexer.deleted == ["corpus/guia.txt"]


def test_worker_skips_binary_documents():
    repository = FakeRepository({})
    worker = _worker(repository=repository)

    result = worker.handle_message(_s3_message("ObjectCreated:Put", "corpus/foto.png"))

    assert result.skipped == 1
    assert result.created == 0


def test_worker_ignores_control_messages():
    worker = _worker()
    message = {"MessageId": "m1", "Body": json.dumps({"Event": "s3:TestEvent"})}

    result = worker.handle_message(message)

    assert result.ignored == 1


def test_run_once_deletes_successful_messages():
    queue = FakeQueue([_s3_message("ObjectRemoved:Delete", "corpus/guia.txt")])
    worker = _worker(queue=queue)

    result = worker.run_once(max_messages=1, wait_time_seconds=0)

    assert result.deleted == 1
    assert queue.deleted == ["m1"]
    assert queue.received_kwargs == (1, 0)


def test_run_once_keeps_failed_messages_for_retry():
    queue = FakeQueue([_s3_message("ObjectCreated:Put", "corpus/guia.txt")])
    repository = FakeRepository({"corpus/guia.txt": "contenido"})
    worker = _worker(repository=repository, indexer=FakeIndexer(fail=True), queue=queue)

    result = worker.run_once(max_messages=1, wait_time_seconds=0)

    assert result.failed == 1
    assert queue.deleted == []
    assert "fallo de indexación" in result.errors[0]


def test_chroma_indexer_replaces_document_chunks(monkeypatch):
    store = FakeVectorStore()
    indexer = ChromaDocumentIndexer(
        settings=SimpleNamespace(
            INGESTION_CHUNK_SIZE=20,
            INGESTION_CHUNK_OVERLAP=0,
        ),
        vectorstore=store,
        chunk_size=20,
        chunk_overlap=0,
    )
    # `_store` devuelve el vectorstore inyectado; no se tocan embeddings.
    chunks = indexer.reindex("corpus/guia.txt", "Ibuprofeno 400 mg. Dosis cada 8 horas.", "sha1")

    assert chunks >= 1
    assert store.deleted_where == [{"key": "corpus/guia.txt"}]
    documents, ids = store.added[0]
    assert all(doc.metadata["key"] == "corpus/guia.txt" for doc in documents)
    assert all(doc.metadata["sha256"] == "sha1" for doc in documents)
    assert ids[0].startswith("corpus__guia.txt:")


def test_chroma_indexer_clear_deletes_collection():
    store = FakeVectorStore()
    indexer = ChromaDocumentIndexer(
        settings=SimpleNamespace(
            INGESTION_CHUNK_SIZE=500,
            INGESTION_CHUNK_OVERLAP=50,
        ),
        vectorstore=store,
    )

    indexer.clear()

    assert store.collection_deleted is True


def test_chroma_indexer_delete_calls_store():
    store = FakeVectorStore()
    indexer = ChromaDocumentIndexer(
        settings=SimpleNamespace(
            INGESTION_CHUNK_SIZE=500,
            INGESTION_CHUNK_OVERLAP=50,
        ),
        vectorstore=store,
    )

    indexer.delete("corpus/guia.txt")

    assert store.deleted_where == [{"key": "corpus/guia.txt"}]


def test_build_document_indexer_selects_backend():
    from app.core.config import Settings

    opensearch_settings = Settings(
        _env_file=None,
        VECTOR_BACKEND="opensearch",
        OPENSEARCH_ENDPOINT="http://localhost:9200",
        OPENSEARCH_INDEX="pharma_docs_nomic_768",
    )
    chroma_settings = Settings(
        _env_file=None,
        VECTOR_BACKEND="chroma",
        CHROMA_HOST="localhost",
        CHROMA_PORT=8000,
    )

    assert isinstance(
        build_document_indexer(opensearch_settings), OpenSearchDocumentIndexer
    )
    assert isinstance(
        build_document_indexer(chroma_settings), ChromaDocumentIndexer
    )
