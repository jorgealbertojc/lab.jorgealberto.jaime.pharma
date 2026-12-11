"""
Carga el inventario desde un CSV local o en S3 hacia DynamoDB.

La operación es idempotente: cada fila se escribe con ``put_item`` usando la
clave ``codigo + lote``. Repetir la carga actualiza los mismos registros.

Ejemplos::

    # CSV local contra Floci
    uv run python scripts/load_inventory.py data/inventory_sample_synthetic.csv

    # CSV subido a S3
    uv run python scripts/load_inventory.py s3://pharma-docs/inventory/inv.csv

    # Empezar de cero
    uv run python scripts/load_inventory.py data/inventory_sample_synthetic.csv --truncate
"""

import argparse
import csv
import io
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from app.core.config import settings
from app.inventory.schema import Medicamento
from app.providers.dynamodb_inventory import DynamoDBInventoryRepository
from app.providers.s3_documents import S3DocumentRepository


def _read_source(source: str) -> str:
    if source.startswith("s3://"):
        _, _, rest = source.partition("s3://")
        bucket, _, key = rest.partition("/")
        repository = S3DocumentRepository(settings=settings, bucket=bucket, prefix="")
        return repository.get_document(key)
    return Path(source).read_text(encoding="utf-8-sig")


def _parse_csv(text: str):
    reader = csv.DictReader(io.StringIO(text))
    medicamentos = []
    errors = []
    for line, row in enumerate(reader, start=2):
        row = {k.strip(): v for k, v in row.items() if k is not None}
        try:
            medicamentos.append(Medicamento(**row))
        except Exception as e:
            errors.append((line, str(e)))
    return medicamentos, errors


def main() -> int:
    parser = argparse.ArgumentParser(description="Carga inventario en DynamoDB.")
    parser.add_argument("source", help="Ruta CSV local o URI s3://bucket/key")
    parser.add_argument("--table", default=None, help="Tabla DynamoDB destino")
    parser.add_argument(
        "--truncate",
        action="store_true",
        help="Elimina todos los registros antes de cargar.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Solo parsea y muestra el resultado, sin escribir en DynamoDB.",
    )
    args = parser.parse_args()

    text = _read_source(args.source)
    medicamentos, errors = _parse_csv(text)

    for line, message in errors:
        print(f"Línea {line}: {message}", file=sys.stderr)
    print(f"Filas válidas: {len(medicamentos)}; con error: {len(errors)}")

    if args.dry_run:
        return 1 if errors else 0

    repository = DynamoDBInventoryRepository(
        settings=settings,
        table_name=args.table,
    )
    if args.truncate:
        deleted = repository.clear()
        print(f"Registros eliminados: {deleted}")

    saved = repository.put_many(medicamentos)
    print(f"Registros guardados en '{repository.table_name}': {saved}")
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
