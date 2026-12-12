"""
Embeddings de Amazon Bedrock para la Fase 5.

En local se usa Ollama; en staging, Titan Text Embeddings V2 (1024 dims).
Este adaptador se activa solo con ``EMBEDDINGS_PROVIDER=bedrock`` y no se usa
contra el stub de Floci salvo que ``BEDROCK_LOCAL_STUB=true``.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, List, Optional

from langchain_core.embeddings import Embeddings

from app.core.config import settings as default_settings
from app.core.exceptions import ConfigurationError

logger = logging.getLogger(__name__)


class BedrockTitanEmbeddings(Embeddings):
    """Implementación mínima de ``Embeddings`` sobre Bedrock Runtime."""

    def __init__(
        self,
        client,
        model_id: str,
        dimensions: int = 1024,
        normalize: bool = True,
    ):
        self.client = client
        self.model_id = model_id
        self.dimensions = dimensions
        self.normalize = normalize

    def _invoke(self, text: str) -> List[float]:
        body = json.dumps(
            {
                "inputText": text,
                "dimensions": self.dimensions,
                "normalize": self.normalize,
            }
        )
        response = self.client.invoke_model(
            modelId=self.model_id,
            contentType="application/json",
            accept="application/json",
            body=body,
        )
        payload = json.loads(response["body"].read())
        return list(payload["embedding"])

    def embed_documents(self, texts: List[str]) -> List[List[float]]:
        return [self._invoke(text) for text in texts]

    def embed_query(self, text: str) -> List[float]:
        return self._invoke(text)


class BedrockEmbeddingsProvider:
    """Proveedor de embeddings de Bedrock (Titan V2 por defecto)."""

    def __init__(self, settings=None, client=None, dimensions: Optional[int] = None):
        self.settings = settings or default_settings
        self._client = client
        self.dimensions = dimensions or 1024

    def _build_client(self):
        import boto3

        kwargs: Dict[str, Any] = {
            "region_name": self.settings.AWS_DEFAULT_REGION,
        }
        if self.settings.AWS_ENDPOINT_URL:
            kwargs["endpoint_url"] = self.settings.AWS_ENDPOINT_URL
        if self.settings.AWS_ACCESS_KEY_ID:
            kwargs["aws_access_key_id"] = self.settings.AWS_ACCESS_KEY_ID
        secret = self.settings.AWS_SECRET_ACCESS_KEY
        if secret and secret.get_secret_value():
            kwargs["aws_secret_access_key"] = secret.get_secret_value()
        return boto3.client("bedrock-runtime", **kwargs)

    def get_embeddings(self) -> Embeddings:
        model_id = self.settings.EMBEDDINGS_BEDROCK_MODEL_ID
        if not model_id:
            raise ConfigurationError(
                "EMBEDDINGS_PROVIDER=bedrock requiere "
                "EMBEDDINGS_BEDROCK_MODEL_ID."
            )
        if "cohere" in model_id.lower():
            raise ConfigurationError(
                "El adaptador Bedrock actual solo implementa Titan Text "
                "Embeddings V2. Configura un modelo Titan."
            )

        client = self._client or self._build_client()
        logger.info("Usando embeddings Bedrock con el modelo '%s'.", model_id)
        return BedrockTitanEmbeddings(
            client=client,
            model_id=model_id,
            dimensions=self.dimensions,
        )
