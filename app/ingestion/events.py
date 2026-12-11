"""
Eventos de S3 recibidos por SQS.

S3 envía el cuerpo como JSON con una lista `Records` (o un `TestEvent` cuando
se configura una notificación). Las claves llegan URL-encoded, por lo que se
decodifican antes de usarlas.
"""

import json
import logging
from dataclasses import dataclass
from typing import Any, Dict, List
from urllib.parse import unquote_plus

logger = logging.getLogger(__name__)

CREATED_PREFIX = "ObjectCreated:"
REMOVED_PREFIX = "ObjectRemoved:"


@dataclass(frozen=True)
class DocumentEvent:
    """Evento normalizado de creación o borrado de un objeto S3."""

    event_name: str
    bucket: str
    key: str
    version_id: str | None = None
    size: int | None = None
    etag: str | None = None

    @property
    def is_created(self) -> bool:
        return self.event_name.startswith(CREATED_PREFIX)

    @property
    def is_removed(self) -> bool:
        return self.event_name.startswith(REMOVED_PREFIX)


def _record_to_event(record: Dict[str, Any]) -> DocumentEvent | None:
    s3 = record.get("s3") or {}
    bucket = (s3.get("bucket") or {}).get("name", "")
    obj = s3.get("object") or {}
    key = unquote_plus(obj.get("key", ""))
    event_name = record.get("eventName", "")

    if not bucket or not key or not event_name:
        return None

    size = obj.get("size")
    return DocumentEvent(
        event_name=event_name,
        bucket=bucket,
        key=key,
        version_id=obj.get("versionId"),
        size=int(size) if size is not None else None,
        etag=obj.get("eTag"),
    )


def parse_s3_events(body: str | bytes) -> List[DocumentEvent]:
    """Devuelve los eventos S3 válidos del cuerpo de un mensaje SQS."""
    if isinstance(body, bytes):
        body = body.decode("utf-8", errors="replace")

    try:
        payload = json.loads(body)
    except (TypeError, json.JSONDecodeError) as e:
        logger.warning(f"Mensaje SQS no es JSON válido: {e}")
        return []

    records = payload.get("Records")
    if not isinstance(records, list):
        # TestEvent u otros mensajes de control: no hay documentos.
        return []

    events = []
    for record in records:
        event = _record_to_event(record)
        if event is not None:
            events.append(event)
    return events
