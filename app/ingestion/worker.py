"""
Worker de ingesta de documentos.

Consume eventos S3 desde SQS y mantiene la base vectorial sincronizada:

- ``ObjectCreated``: descarga el documento, calcula su SHA-256 y lo reindexa.
- ``ObjectRemoved``: elimina sus fragmentos del índice.

Los mensajes se borran de la cola solo si se procesan correctamente. Si fallan,
quedan visibles de nuevo y, tras varios intentos, SQS los envía a la DLQ.
"""

import logging
from dataclasses import dataclass, field
from typing import Dict, Optional

from app.core.config import settings as default_settings
from app.ingestion.events import DocumentEvent, parse_s3_events
from app.ingestion.indexer import DocumentIndexer
from app.providers.opensearch_vector import build_document_indexer
from app.providers.s3_documents import S3DocumentRepository
from app.providers.sqs import SQSQueue

logger = logging.getLogger(__name__)


@dataclass
class IngestionResult:
    """Contadores del procesamiento de uno o varios mensajes."""

    created: int = 0
    deleted: int = 0
    skipped: int = 0
    ignored: int = 0
    failed: int = 0
    errors: list[str] = field(default_factory=list)

    def add(self, other: "IngestionResult") -> None:
        self.created += other.created
        self.deleted += other.deleted
        self.skipped += other.skipped
        self.ignored += other.ignored
        self.failed += other.failed
        self.errors.extend(other.errors)


class IngestionWorker:
    """Procesa eventos S3 de uno en uno y actualiza el índice."""

    def __init__(
        self,
        settings=None,
        repository: Optional[S3DocumentRepository] = None,
        indexer: Optional[DocumentIndexer] = None,
        queue: Optional[SQSQueue] = None,
    ):
        self.settings = settings or default_settings
        self.repository = repository or S3DocumentRepository(settings=self.settings)
        self.indexer = indexer or build_document_indexer(self.settings)
        self.queue = queue or SQSQueue(settings=self.settings)

    def process_event(self, event: DocumentEvent) -> IngestionResult:
        result = IngestionResult()

        if event.is_created:
            text = self.repository.get_text_document(event.key)
            if text is None:
                logger.info(f"Se ignora el binario s3://{event.key}.")
                result.skipped += 1
                return result

            sha256 = self.repository.document_sha256(event.key)
            chunks = self.indexer.reindex(event.key, text, sha256)
            logger.info(f"Documento s3://{event.key} indexado ({chunks} chunks).")
            result.created += 1
            return result

        if event.is_removed:
            self.indexer.delete(event.key)
            logger.info(f"Documento s3://{event.key} eliminado del índice.")
            result.deleted += 1
            return result

        logger.info(f"Evento no soportado: {event.event_name}.")
        result.skipped += 1
        return result

    def handle_message(self, message: Dict) -> IngestionResult:
        result = IngestionResult()
        events = parse_s3_events(message.get("Body", ""))

        if not events:
            # TestEvent de S3 u otros mensajes de control.
            result.ignored += 1
            return result

        for event in events:
            try:
                result.add(self.process_event(event))
            except Exception as e:
                logger.exception(f"Error procesando s3://{event.key}: {e}")
                result.failed += 1
                result.errors.append(f"{event.key}: {e}")
        return result

    def run_once(
        self,
        max_messages: Optional[int] = None,
        wait_time_seconds: Optional[int] = None,
    ) -> IngestionResult:
        """Recibe y procesa un lote de mensajes. Devuelve los contadores."""
        result = IngestionResult()
        messages = self.queue.receive_messages(
            max_messages=max_messages,
            wait_time_seconds=wait_time_seconds,
        )
        if not messages:
            return result

        for message in messages:
            message_result = self.handle_message(message)
            result.add(message_result)
            if message_result.failed:
                # No borrar: SQS lo reintentará y acabará en la DLQ.
                continue
            self.queue.delete(message)

        return result
