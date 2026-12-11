#!/usr/bin/env python
"""
Worker de ingesta: consume eventos S3 desde SQS y actualiza el índice.

Uso:
    uv run python scripts/ingest_worker.py --once
    uv run python scripts/ingest_worker.py

Requiere Floci (o AWS) y la notificación S3 -> SQS configurada por
`./scripts/floci/bootstrap.sh`.
"""

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.core.config import Settings
from app.ingestion.worker import IngestionResult, IngestionWorker

logger = logging.getLogger(__name__)


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Worker de ingesta S3 -> SQS.")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Procesa un lote y termina (útil para tests y CI).",
    )
    parser.add_argument("--max-messages", type=int, default=None)
    parser.add_argument("--wait-seconds", type=int, default=None)
    return parser.parse_args()


def print_result(result: IngestionResult) -> None:
    print(
        f"created={result.created} deleted={result.deleted} "
        f"skipped={result.skipped} ignored={result.ignored} "
        f"failed={result.failed}"
    )
    for error in result.errors:
        print(f"  error: {error}", file=sys.stderr)


def main() -> int:
    args = parse_args()
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )

    worker = IngestionWorker(settings=Settings())

    if args.once:
        result = worker.run_once(
            max_messages=args.max_messages,
            wait_time_seconds=args.wait_seconds,
        )
        print_result(result)
        return 0 if result.failed == 0 else 1

    print("Worker de ingesta iniciado. Ctrl+C para salir.")
    try:
        while True:
            result = worker.run_once(
                max_messages=args.max_messages,
                wait_time_seconds=args.wait_seconds,
            )
            if (
                result.created
                or result.deleted
                or result.skipped
                or result.failed
            ):
                print_result(result)
    except KeyboardInterrupt:
        print("\nWorker detenido.")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
