"""
Repositorio documental sobre Amazon S3.

S3 es la fuente única de documentos en la migración. Este adaptador:

- lista y descarga documentos,
- sube documentos calculando su SHA-256,
- busca por términos para mantener la cascada de conocimiento.

En local se ejecuta contra Floci apuntando `AWS_ENDPOINT_URL` a
`http://localhost:4566`. En staging usa S3 real.
"""

import hashlib
import logging
import re
import unicodedata
from typing import Dict, List, Optional

from langchain_core.documents import Document

from app.core.config import settings as default_settings

logger = logging.getLogger(__name__)

_TEXT_EXTENSIONS = (".txt", ".md", ".markdown", ".csv", ".json", ".log")


class S3DocumentRepository:
    """Adaptador de documentos en S3."""

    def __init__(
        self,
        settings=None,
        client=None,
        bucket: Optional[str] = None,
        prefix: Optional[str] = None,
    ):
        self.settings = settings or default_settings
        self._client = client
        self.bucket = bucket or self.settings.S3_DOCUMENTS_BUCKET
        self.prefix = self.settings.S3_DOCUMENTS_PREFIX if prefix is None else prefix
        self.max_results = self.settings.S3_DOCS_MAX_RESULTS
        self.max_bytes = self.settings.S3_DOCS_MAX_BYTES

    # ------------------------------------------------------------
    # Cliente y utilidades
    # ------------------------------------------------------------
    def _build_client(self):
        import boto3

        kwargs = {}
        if self.settings.AWS_ENDPOINT_URL:
            kwargs["endpoint_url"] = self.settings.AWS_ENDPOINT_URL
        if self.settings.AWS_DEFAULT_REGION:
            kwargs["region_name"] = self.settings.AWS_DEFAULT_REGION
        if self.settings.AWS_ACCESS_KEY_ID:
            kwargs["aws_access_key_id"] = self.settings.AWS_ACCESS_KEY_ID
        secret = self.settings.AWS_SECRET_ACCESS_KEY
        if secret and secret.get_secret_value():
            kwargs["aws_secret_access_key"] = secret.get_secret_value()
        return boto3.client("s3", **kwargs)

    def client(self):
        if self._client is None:
            self._client = self._build_client()
        return self._client

    def _require_bucket(self) -> str:
        if not self.bucket:
            raise ValueError(
                "S3_DOCUMENTS_BUCKET no está definido en la configuración."
            )
        return self.bucket

    def _full_key(self, key: str) -> str:
        key = key.lstrip("/")
        prefix = self.prefix.rstrip("/")
        if prefix and key != prefix and not key.startswith(f"{prefix}/"):
            return f"{prefix}/{key}"
        return key

    @staticmethod
    def sha256(content: bytes) -> str:
        return hashlib.sha256(content).hexdigest()

    @staticmethod
    def _is_text_key(key: str) -> bool:
        return key.lower().endswith(_TEXT_EXTENSIONS)

    def is_text_key(self, key: str) -> bool:
        """Indica si una clave S3 corresponde a un documento de texto."""
        return self._is_text_key(key)

    @staticmethod
    def _normalize(text: str) -> str:
        text = text.lower()
        text = unicodedata.normalize("NFKD", text)
        return "".join(c for c in text if not unicodedata.combining(c))

    def _terms(self, query: str) -> List[str]:
        return [
            self._normalize(t)
            for t in re.findall(r"\w+", query or "")
            if len(t) > 2
        ]

    # ------------------------------------------------------------
    # Operaciones CRUD
    # ------------------------------------------------------------
    def list_documents(self) -> List[str]:
        """Lista todas las claves bajo el prefijo configurado."""
        bucket = self._require_bucket()
        keys: List[str] = []
        paginator = self.client().get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=bucket, Prefix=self.prefix):
            for item in page.get("Contents", []):
                keys.append(item["Key"])
        return keys

    def get_document(self, key: str) -> str:
        """Descarga un documento de texto como UTF-8."""
        bucket = self._require_bucket()
        response = self.client().get_object(Bucket=bucket, Key=self._full_key(key))
        body = response["Body"].read()
        return body.decode("utf-8", errors="replace")

    def get_text_document(self, key: str) -> Optional[str]:
        """
        Descarga un documento solo si es de texto y respeta el límite de bytes.

        Devuelve ``None`` para binarios o claves no soportadas, de modo que el
        worker de ingesta pueda ignorarlas sin fallar.
        """
        if not self._is_text_key(key):
            return None
        return self._read_limited(self._full_key(key))

    def put_document(
        self,
        key: str,
        content: str | bytes,
        content_type: str = "text/plain; charset=utf-8",
        metadata: Optional[Dict[str, str]] = None,
    ) -> Dict[str, str]:
        """Sube un documento y guarda su SHA-256 en los metadatos."""
        bucket = self._require_bucket()
        data = content.encode("utf-8") if isinstance(content, str) else content
        checksum = self.sha256(data)
        final_metadata = {"sha256": checksum}
        if metadata:
            final_metadata.update(metadata)

        response = self.client().put_object(
            Bucket=bucket,
            Key=self._full_key(key),
            Body=data,
            ContentType=content_type,
            Metadata=final_metadata,
        )
        return {
            "key": self._full_key(key),
            "sha256": checksum,
            "etag": response.get("ETag", "").strip('"'),
        }

    def delete_document(self, key: str) -> None:
        bucket = self._require_bucket()
        self.client().delete_object(Bucket=bucket, Key=self._full_key(key))

    def document_sha256(self, key: str) -> Optional[str]:
        """Devuelve el SHA-256 guardado en metadatos, o None si no existe."""
        bucket = self._require_bucket()
        try:
            response = self.client().head_object(
                Bucket=bucket, Key=self._full_key(key)
            )
        except Exception:
            return None
        return (response.get("Metadata") or {}).get("sha256")

    # ------------------------------------------------------------
    # Búsqueda para la cascada
    # ------------------------------------------------------------
    def _read_limited(self, key: str) -> str:
        bucket = self._require_bucket()
        response = self.client().get_object(Bucket=bucket, Key=key)
        body = response["Body"].read(self.max_bytes + 1)
        if len(body) > self.max_bytes:
            logger.warning(
                f"Documento S3 '{key}' supera {self.max_bytes} bytes; se trunca."
            )
            body = body[: self.max_bytes]
        return body.decode("utf-8", errors="replace")

    def search(self, query: str) -> List[Document]:
        """Busca documentos por coincidencia léxica simple."""
        terms = self._terms(query)
        if not terms:
            return []

        scored = []
        for key in self.list_documents():
            if not self._is_text_key(key):
                continue
            try:
                text = self._read_limited(key)
            except Exception as e:
                logger.warning(f"No se pudo leer s3://{self.bucket}/{key}: {e}")
                continue

            normalized = self._normalize(text)
            score = sum(1 for term in terms if term in normalized)
            if score > 0:
                scored.append((score, key, text))

        scored.sort(key=lambda item: item[0], reverse=True)

        documents = []
        for score, key, text in scored[: self.max_results]:
            documents.append(
                Document(
                    page_content=text[:4000],
                    metadata={
                        "source": "s3",
                        "key": key,
                        "title": key.rsplit("/", 1)[-1],
                        "score": score,
                    },
                )
            )
        return documents

    def search_as_context(self, query: str) -> str:
        """Devuelve los documentos encontrados como contexto para el LLM."""
        try:
            documents = self.search(query)
        except Exception as e:
            logger.warning(f"S3 no disponible: {e}")
            return ""

        if not documents:
            return ""
        return "\n\n".join(
            f"[S3: {doc.metadata.get('key', 'sin clave')}]\n{doc.page_content}"
            for doc in documents
        )
