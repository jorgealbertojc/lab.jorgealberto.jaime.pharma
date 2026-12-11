"""
Test de integración del pipeline S3 -> SQS -> worker contra Floci.

Se omite si no hay Floci o si la notificación S3 -> SQS no está configurada
(`./scripts/floci/bootstrap.sh`). Usa un indexador fake para no depender de
Chroma/Ollama.
"""

import os
import uuid

import pytest

from app.core.config import Settings
from app.ingestion.worker import IngestionWorker
from app.providers.s3_documents import S3DocumentRepository

pytestmark = pytest.mark.integration

BUCKET = os.environ.get("S3_DOCUMENTS_BUCKET", "pharma-docs")
QUEUE = os.environ.get("SQS_DOCUMENTS_QUEUE", "pharma-docs-events")


class FakeIndexer:
    def __init__(self):
        self.reindexed = []
        self.deleted = []

    def reindex(self, key, text, sha256=None):
        self.reindexed.append((key, text, sha256))
        return 1

    def delete(self, key):
        self.deleted.append(key)


def _settings() -> Settings:
    endpoint = os.environ.get("AWS_ENDPOINT_URL", "")
    if not endpoint:
        pytest.skip("AWS_ENDPOINT_URL no está definido; se omite Floci.")

    config = Settings(
        _env_file=None,
        AWS_ENDPOINT_URL=endpoint,
        AWS_DEFAULT_REGION=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
        AWS_ACCESS_KEY_ID=os.environ.get("AWS_ACCESS_KEY_ID", "test"),
        AWS_SECRET_ACCESS_KEY=os.environ.get("AWS_SECRET_ACCESS_KEY", "test"),
        DOCS_BACKEND="s3",
        S3_DOCUMENTS_BUCKET=BUCKET,
        S3_DOCUMENTS_PREFIX="",
        SQS_DOCUMENTS_QUEUE=QUEUE,
    )

    try:
        S3DocumentRepository(settings=config).client().head_bucket(Bucket=BUCKET)
    except Exception as e:
        pytest.skip(f"Floci o el bucket {BUCKET} no están disponibles: {e}")

    return config


def _wait_for(worker, predicate, attempts=10):
    for _ in range(attempts):
        worker.run_once(max_messages=10, wait_time_seconds=1)
        if predicate():
            return
    pytest.fail("El worker no procesó el evento esperado.")


def test_s3_sqs_worker_round_trip():
    settings = _settings()
    repository = S3DocumentRepository(settings=settings)
    indexer = FakeIndexer()
    worker = IngestionWorker(
        settings=settings,
        repository=repository,
        indexer=indexer,
    )

    key = f"tests/pipeline-{uuid.uuid4().hex}.txt"
    content = "Ibuprofeno 400 mg cada 8 horas."

    try:
        result = repository.put_document(key, content)

        _wait_for(
            worker,
            lambda: any(k == key for k, _, _ in indexer.reindexed),
        )
        indexed = next(item for item in indexer.reindexed if item[0] == key)
        assert indexed[1] == content
        assert indexed[2] == result["sha256"]

        repository.delete_document(key)
        _wait_for(worker, lambda: key in indexer.deleted)
    finally:
        repository.delete_document(key)
