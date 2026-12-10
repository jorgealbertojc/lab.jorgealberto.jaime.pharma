"""
Tests unitarios del repositorio documental S3.

No hacen red: usan un cliente S3 falso que imita las operaciones usadas por
`S3DocumentRepository` (list_objects_v2, get_object, put_object,
delete_object).
"""

import hashlib
import time
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.enums import DocumentsBackends
from app.providers.s3_documents import S3DocumentRepository


def _settings(**overrides) -> Settings:
    env_file = Path(f"/tmp/.s3docs-{time.time():.6f}.env")
    env_file.touch()
    values = {
        "DOCS_BACKEND": DocumentsBackends.S3,
        "S3_DOCUMENTS_BUCKET": "pharma-docs",
    }
    values.update(overrides)
    try:
        return Settings(_env_file=env_file, **values)
    finally:
        env_file.unlink(missing_ok=True)


class FakeBody:
    def __init__(self, data: bytes):
        self._data = data

    def read(self, amount: int = -1) -> bytes:
        if amount is None or amount < 0:
            return self._data
        return self._data[:amount]


class FakePaginator:
    def __init__(self, client):
        self.client = client

    def paginate(self, Bucket, Prefix=""):
        keys = sorted(self.client.objects)
        contents = [{"Key": key} for key in keys if key.startswith(Prefix)]
        yield {"Contents": contents}


class FakeS3Client:
    def __init__(self):
        self.objects = {}
        self.put_calls = []
        self.deleted = []

    def get_paginator(self, name):
        assert name == "list_objects_v2"
        return FakePaginator(self)

    def get_object(self, Bucket, Key):
        if Key not in self.objects:
            raise KeyError(f"no existe {Key}")
        return {"Body": FakeBody(self.objects[Key]["body"])}

    def head_object(self, Bucket, Key):
        if Key not in self.objects:
            raise KeyError(f"no existe {Key}")
        return {"Metadata": self.objects[Key]["metadata"]}

    def put_object(self, Bucket, Key, Body, ContentType=None, Metadata=None):
        self.objects[Key] = {
            "body": Body,
            "content_type": ContentType,
            "metadata": Metadata or {},
        }
        self.put_calls.append(Key)
        return {"ETag": f'"{hashlib.md5(Body).hexdigest()}"'}

    def delete_object(self, Bucket, Key):
        self.deleted.append(Key)
        self.objects.pop(Key, None)


def _repo(**overrides):
    client = FakeS3Client()
    return S3DocumentRepository(settings=_settings(**overrides), client=client), client


def test_put_document_stores_sha256_and_returns_key():
    repo, client = _repo()

    result = repo.put_document("docs/ibuprofeno.txt", "Ibuprofeno 400 mg")

    assert result["key"] == "docs/ibuprofeno.txt"
    assert result["sha256"] == hashlib.sha256(b"Ibuprofeno 400 mg").hexdigest()
    assert client.objects["docs/ibuprofeno.txt"]["metadata"]["sha256"] == result["sha256"]
    assert client.put_calls == ["docs/ibuprofeno.txt"]


def test_prefix_is_applied_on_write_and_read():
    repo, client = _repo(S3_DOCUMENTS_PREFIX="corpus")

    repo.put_document("guia.txt", "contenido")
    assert "corpus/guia.txt" in client.objects

    # La lectura aplica el prefijo una sola vez.
    assert repo.get_document("guia.txt") == "contenido"
    assert repo.get_document("corpus/guia.txt") == "contenido"


def test_list_documents_returns_keys():
    repo, client = _repo()
    client.objects["a.txt"] = {"body": b"a"}
    client.objects["b.md"] = {"body": b"b"}

    assert repo.list_documents() == ["a.txt", "b.md"]


def test_search_scores_documents_and_filters_non_text():
    repo, client = _repo()
    client.objects["ibuprofeno.txt"] = {
        "body": "El ibuprofeno es un antiinflamatorio. Ibuprofeno dosis.".encode()
    }
    client.objects["paracetamol.txt"] = {"body": b"Paracetamol para la fiebre."}
    client.objects["imagen.png"] = {"body": b"\x89PNG"}

    documents = repo.search("ibuprofeno dosis")

    assert len(documents) == 1
    assert documents[0].metadata["source"] == "s3"
    assert documents[0].metadata["key"] == "ibuprofeno.txt"
    assert documents[0].metadata["score"] == 2
    assert "ibuprofeno" in documents[0].page_content.lower()


def test_search_without_terms_returns_empty():
    repo, _ = _repo()
    assert repo.search("") == []
    assert repo.search("de la") == []


def test_search_as_context_degrades_on_error():
    repo, _ = _repo()
    repo.client = lambda: (_ for _ in ()).throw(RuntimeError("sin conexión"))

    assert repo.search_as_context("ibuprofeno") == ""


def test_search_as_context_formats_sources():
    repo, client = _repo()
    client.objects["guia.txt"] = {"body": "Guía de ibuprofeno".encode()}

    context = repo.search_as_context("ibuprofeno")

    assert "[S3: guia.txt]" in context
    assert "Guía de ibuprofeno" in context


def test_document_sha256_returns_metadata_or_none():
    repo, _ = _repo()
    assert repo.document_sha256("no-existe.txt") is None

    result = repo.put_document("guia.txt", "contenido")
    assert repo.document_sha256("guia.txt") == result["sha256"]


def test_delete_document_removes_key():
    repo, client = _repo()
    repo.put_document("temporal.txt", "x")

    repo.delete_document("temporal.txt")

    assert client.deleted == ["temporal.txt"]
    assert client.objects == {}


def test_requires_bucket():
    repo = S3DocumentRepository(
        settings=_settings(S3_DOCUMENTS_BUCKET=""), client=FakeS3Client()
    )

    with pytest.raises(ValueError):
        repo.list_documents()
