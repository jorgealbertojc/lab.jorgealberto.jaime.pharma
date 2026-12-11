"""
Cola SQS usada por el pipeline de ingesta de documentos.

En local apunta a Floci (`AWS_ENDPOINT_URL`). En staging usa SQS real; la URL
puede venir de Terraform mediante `SQS_DOCUMENTS_QUEUE_URL`.
"""

import json
import logging
from typing import Dict, List, Optional

from app.core.config import settings as default_settings

logger = logging.getLogger(__name__)


class SQSQueue:
    """Adaptador mínimo de SQS para enviar, recibir y borrar mensajes."""

    def __init__(
        self,
        settings=None,
        client=None,
        queue_url: Optional[str] = None,
        queue_name: Optional[str] = None,
    ):
        self.settings = settings or default_settings
        self._client = client
        self.queue_name = queue_name or self.settings.SQS_DOCUMENTS_QUEUE
        self._queue_url = queue_url or self.settings.SQS_DOCUMENTS_QUEUE_URL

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
        return boto3.client("sqs", **kwargs)

    def client(self):
        if self._client is None:
            self._client = self._build_client()
        return self._client

    @property
    def queue_url(self) -> str:
        if self._queue_url:
            return self._queue_url

        endpoint = (self.settings.AWS_ENDPOINT_URL or "").rstrip("/")
        if endpoint:
            # Floci usa la cuenta por defecto en la ruta.
            self._queue_url = f"{endpoint}/000000000000/{self.queue_name}"
        else:
            response = self.client().get_queue_url(QueueName=self.queue_name)
            self._queue_url = response["QueueUrl"]
        return self._queue_url

    def send_message(self, body: str, delay_seconds: int = 0) -> Dict:
        return self.client().send_message(
            QueueUrl=self.queue_url,
            MessageBody=body,
            DelaySeconds=delay_seconds,
        )

    def send_json(self, payload: Dict, delay_seconds: int = 0) -> Dict:
        return self.send_message(json.dumps(payload), delay_seconds=delay_seconds)

    def receive_messages(
        self,
        max_messages: Optional[int] = None,
        wait_time_seconds: Optional[int] = None,
    ) -> List[Dict]:
        return self.client().receive_message(
            QueueUrl=self.queue_url,
            MaxNumberOfMessages=max_messages or self.settings.SQS_MAX_MESSAGES,
            WaitTimeSeconds=(
                self.settings.SQS_WAIT_TIME_SECONDS
                if wait_time_seconds is None
                else wait_time_seconds
            ),
            AttributeNames=["All"],
            MessageAttributeNames=["All"],
        ).get("Messages", [])

    def delete_message(self, receipt_handle: str) -> None:
        self.client().delete_message(
            QueueUrl=self.queue_url,
            ReceiptHandle=receipt_handle,
        )

    def delete(self, message: Dict) -> None:
        self.delete_message(message["ReceiptHandle"])
