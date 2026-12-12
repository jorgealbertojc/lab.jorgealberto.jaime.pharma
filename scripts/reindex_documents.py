#!/usr/bin/env python
"""
Reindexa desde S3 todos los documentos de texto.

Uso:
    uv run python scripts/reindex_documents.py
    uv run python scripts/reindex_documents.py --prefix corpus

Es idempotente por documento: cada archivo reemplaza sus fragmentos previos.
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import Settings
from app.providers.opensearch_vector import build_document_indexer
from app.providers.s3_documents import S3DocumentRepository


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Reindexa documentos desde S3.")
    parser.add_argument("--bucket", default=None)
    parser.add_argument("--prefix", default=None)
    parser.add_argument(
        "--clear",
        action="store_true",
        help="Elimina la colección antes de reindexar desde cero.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    overrides = {}
    if args.bucket:
        overrides["S3_DOCUMENTS_BUCKET"] = args.bucket
    if args.prefix is not None:
        overrides["S3_DOCUMENTS_PREFIX"] = args.prefix

    settings = Settings(**overrides)
    if not settings.S3_DOCUMENTS_BUCKET:
        print("S3_DOCUMENTS_BUCKET no está definido.", file=sys.stderr)
        return 1

    repository = S3DocumentRepository(settings=settings)
    indexer = build_document_indexer(settings=settings)
    if args.clear:
        indexer.clear()

    keys = repository.list_documents()
    text_keys = [key for key in keys if repository.is_text_key(key)]
    index_label = (
        settings.OPENSEARCH_INDEX
        if settings.VECTOR_BACKEND == "opensearch"
        else settings.CHROMA_COLLECTION_NAME
    )
    print(
        f"Backend vectorial: {settings.VECTOR_BACKEND.value} ({index_label})."
    )
    print(f"Documentos en S3: {len(keys)} ({len(text_keys)} de texto).")

    total_chunks = 0
    for key in text_keys:
        text = repository.get_text_document(key)
        if text is None:
            continue
        sha256 = repository.document_sha256(key)
        chunks = indexer.reindex(key, text, sha256)
        total_chunks += chunks
        print(f"  {key}: {chunks} fragmentos")

    print(f"Reindexación completada: {total_chunks} fragmentos.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
