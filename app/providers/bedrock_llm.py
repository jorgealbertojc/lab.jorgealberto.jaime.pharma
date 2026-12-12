"""
LLM de Amazon Bedrock para la Fase 7.

Este adaptador usa ``ChatBedrockConverse`` y se activa con
``LLM_PROVIDER=bedrock``. En local, Floci solo emula ``bedrock-runtime`` con
una respuesta fija; cuando ``BEDROCK_STUB_FALLBACK=true`` se detecta esa
respuesta y se delega en Ollama para que el agente siga dando respuestas
reales. En staging, Bedrock devuelve inferencia real y el fallback no se usa.
"""

import logging
from typing import Any, Callable, Optional

from app.core.config import settings as default_settings
from app.core.enums import Environments
from app.core.exceptions import ConfigurationError
from app.providers.local import LocalLLMProvider

logger = logging.getLogger(__name__)

BEDROCK_STUB_PREFIX = "Floci stub response for model="


def is_bedrock_stub_response(response: Any) -> bool:
    """Detecta la respuesta fija que devuelve el runtime de Bedrock en Floci."""
    content = getattr(response, "content", response)
    if isinstance(content, list):
        parts = []
        for block in content:
            if isinstance(block, dict):
                parts.append(str(block.get("text", "")))
            else:
                parts.append(str(block))
        text = " ".join(parts)
    else:
        text = str(content)
    return text.strip().startswith(BEDROCK_STUB_PREFIX)


class BedrockLLMProvider:
    """Proveedor de LLM con Amazon Bedrock y fallback local explícito."""

    def __init__(
        self,
        settings=None,
        bedrock_factory: Optional[Callable[[], Any]] = None,
        fallback_factory: Optional[Callable[[], Any]] = None,
    ):
        self.settings = settings or default_settings
        self._bedrock_factory = bedrock_factory or self._build_bedrock
        self._fallback_factory = fallback_factory or self._build_fallback
        self._bedrock: Any = None
        self._fallback: Any = None

    def _build_bedrock(self) -> Any:
        model_id = self.settings.LLM_BEDROCK_MODEL_ID
        if not model_id:
            raise ConfigurationError(
                "LLM_PROVIDER=bedrock requiere LLM_BEDROCK_MODEL_ID."
            )

        from langchain_aws import ChatBedrockConverse

        kwargs: dict[str, Any] = {
            "model_id": model_id,
            "region_name": self.settings.AWS_DEFAULT_REGION,
            "temperature": self.settings.IA_MODEL_TEMPERATURE,
            "max_tokens": self.settings.IA_MODEL_MAX_TOKENS,
            "timeout": self.settings.IA_MODEL_TIMEOUT,
        }
        if self.settings.AWS_ENDPOINT_URL:
            kwargs["endpoint_url"] = self.settings.AWS_ENDPOINT_URL
        if self.settings.AWS_ACCESS_KEY_ID:
            kwargs["aws_access_key_id"] = self.settings.AWS_ACCESS_KEY_ID
        secret = self.settings.AWS_SECRET_ACCESS_KEY
        if secret and secret.get_secret_value():
            kwargs["aws_secret_access_key"] = secret.get_secret_value()

        logger.info(
            "Usando Bedrock Runtime con el modelo '%s' en '%s'.",
            model_id,
            self.settings.AWS_ENDPOINT_URL or "AWS real",
        )
        return ChatBedrockConverse(**kwargs)

    def _build_fallback(self) -> Any:
        logger.warning(
            "Bedrock devolvió el stub de Floci; se usa Ollama para dar una "
            "respuesta real en local."
        )
        return LocalLLMProvider(self.settings).build()

    def build(self) -> Any:
        """Construye el cliente Bedrock, con fallback local si está activo."""
        self._bedrock = self._bedrock or self._bedrock_factory()
        if not self.settings.BEDROCK_STUB_FALLBACK:
            return self._bedrock
        return _StubFallbackChatModel(self)

    def fallback_model(self) -> Any:
        """Devuelve (y memoriza) el modelo local de respaldo."""
        if self._fallback is None:
            self._fallback = self._fallback_factory()
        return self._fallback


class _StubFallbackChatModel:
    """
    Envoltorio mínimo sobre el chat model de Bedrock.

    Solo implementa ``invoke`` porque es lo que usa el agente. Si Bedrock
    devuelve la respuesta stub de Floci, reenvía la llamada al modelo local.
    """

    def __init__(self, provider: BedrockLLMProvider):
        self._provider = provider

    def invoke(self, input: Any, config: Any = None, **kwargs: Any) -> Any:
        try:
            response = self._provider._bedrock.invoke(
                input, config=config, **kwargs
            )
        except Exception as exc:
            if self._provider.settings.APP_ENV != Environments.FLOCI:
                raise
            logger.warning(
                "Bedrock no está disponible en Floci (%s); se usa Ollama.",
                exc,
            )
            fallback = self._provider.fallback_model()
            return fallback.invoke(input, config=config, **kwargs)

        if is_bedrock_stub_response(response):
            fallback = self._provider.fallback_model()
            return fallback.invoke(input, config=config, **kwargs)
        return response

    def __getattr__(self, name: str) -> Any:
        return getattr(self._provider._bedrock, name)
