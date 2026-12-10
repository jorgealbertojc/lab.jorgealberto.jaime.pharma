#!/usr/bin/env python
"""
Sube los documentos locales a S3 (Floci en local).

Uso:
    uv run python scripts/upload_documents.py
    uv run python scripts/upload_documents.py --source documents --force
    uv run python scripts/upload_documents.py --bucket pharma-docs --prefix corpus

El script es idempotente: compara el SHA-256 guardado en los metadatos de S3
con el del archivo local y solo sube los que cambiaron, salvo `--force`.
"""

import argparse
import sys
from pathlib import Path

# Permite ejecutar el script directamente desde cualquier directorio.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import Settings
from app.providers.s3_documents import S3DocumentRepository


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Sube documentos a S3/Floci.")
    parser.add_argument("--source", default="documents", help="Directorio local.")
    parser.add_argument("--bucket", default=None, help="Bucket S3 destino.")
    parser.add_argument("--prefix", default=None, help="Prefijo dentro del bucket.")
    parser.add_argument(
        "--force",
        action="store_true",
        help="Sube todos los archivos aunque no hayan cambiado.",
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    source = Path(args.source)
    if not source.is_dir():
        print(f"No existe el directorio de origen: {source}", file=sys.stderr)
        return 1

    overrides = {}
    if args.bucket:
        overrides["S3_DOCUMENTS_BUCKET"] = args.bucket
    if args.prefix is not None:
        overrides["S3_DOCUMENTS_PREFIX"] = args.prefix

    settings = Settings(**overrides)
    if not settings.S3_DOCUMENTS_BUCKET:
        print(
            "S3_DOCUMENTS_BUCKET no está definido. Usa --bucket o configúralo "
            "en .env.",
            file=sys.stderr,
        )
        return 1

    repo = S3DocumentRepository(settings=settings)
    files = sorted(path for path in source.rglob("*") if path.is_file())
    if not files:
        print(f"No hay archivos en {source}.")
        return 0

    uploaded = 0
    skipped = 0
    for path in files:
        key = path.relative_to(source).as_posix()
        content = path.read_bytes()
        checksum = S3DocumentRepository.sha256(content)

        if not args.force and repo.document_sha256(key) == checksum:
            print(f"= {key} sin cambios")
            skipped += 1
            continue

        result = repo.put_document(key, content)
        print(f"+ {result['key']} ({len(content)} bytes, sha256 {checksum[:12]})")
        uploaded += 1

    print(
        f"\nSubida completada en s3://{settings.S3_DOCUMENTS_BUCKET}"
        f"/{settings.S3_DOCUMENTS_PREFIX}: {uploaded} subidos, {skipped} sin cambios."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
