"""
Test de integración del repositorio S3 contra Floci.

Se ejecuta solo si `AWS_ENDPOINT_URL` apunta a un Floci con el bucket
`pharma-docs` creado (`./scripts/floci/bootstrap.sh`). En un entorno sin
Floci se omite con un motivo explícito.
"""

import os
import uuid

import pytest

from app.core.config import Settings
from app.providers.s3_documents import S3DocumentRepository

pytestmark = pytest.mark.integration

BUCKET = os.environ.get("S3_DOCUMENTS_BUCKET", "pharma-docs")


def _floci_settings() -> Settings:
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
    )

    try:
        config_client = S3DocumentRepository(settings=config).client()
        config_client.head_bucket(Bucket=BUCKET)
    except Exception as e:
        pytest.skip(f"Floci o el bucket {BUCKET} no están disponibles: {e}")

    return config


def test_s3_round_trip_against_floci():
    repo = S3DocumentRepository(settings=_floci_settings())
    key = f"tests/{uuid.uuid4().hex}.txt"
    content = "Ibuprofeno 400 mg cada 8 horas."

    try:
        result = repo.put_document(key, content)
        assert result["key"] == key
        assert repo.get_document(key) == content
        assert repo.document_sha256(key) == result["sha256"]
        assert key in repo.list_documents()

        context = repo.search_as_context("ibuprofeno")
        assert "[S3:" in context
    finally:
        repo.delete_document(key)
