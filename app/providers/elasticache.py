"""
Adaptador de caché y memoria sobre ElastiCache for Valkey.

ElastiCache es compatible con el protocolo de Redis, por lo que la app sigue
usando ``redis-py``. La diferencia respecto al Redis local es que el endpoint
se resuelve de forma dinámica desde la API de ElastiCache (Floci o AWS real).

En local:

- ``ELASTICACHE_ENDPOINT`` vacío: se pregunta a Floci por el replication group
  ``ELASTICACHE_REPLICATION_GROUP``.
- ``ELASTICACHE_ENDPOINT`` definido: se usa tal cual (acepta ``host`` o
  ``host:puerto``).

En staging, Terraform publica el endpoint primario en ``ELASTICACHE_ENDPOINT``.
"""

import logging
from dataclasses import dataclass
from typing import Any, Callable, Optional

import redis

from app.core.config import settings as default_settings
from app.core.exceptions import CacheError

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class CacheEndpoint:
    """Host y puerto del nodo primario de caché."""

    host: str
    port: int


def parse_cache_endpoint(value: str, default_port: int) -> CacheEndpoint:
    """Normaliza un endpoint ``host``, ``host:puerto`` o URL de Redis."""
    raw = (value or "").strip()
    if not raw:
        raise CacheError("El endpoint de caché está vacío.")

    if "://" in raw:
        raw = raw.split("://", 1)[1]
    raw = raw.split("/", 1)[0]

    host = raw
    port = default_port

    if raw.startswith("["):
        # IPv6: [::1]:6379
        closing = raw.find("]")
        if closing == -1:
            raise CacheError(f"Endpoint IPv6 inválido: {value}")
        host = raw[1:closing]
        remainder = raw[closing + 1:]
        if remainder.startswith(":") and remainder[1:].isdigit():
            port = int(remainder[1:])
    else:
        candidate_host, separator, candidate_port = raw.rpartition(":")
        if separator and candidate_port.isdigit():
            host = candidate_host
            port = int(candidate_port)
        elif separator and not candidate_port.isdigit():
            raise CacheError(f"Puerto inválido en el endpoint de caché: {value}")

    if not host:
        raise CacheError(f"Host inválido en el endpoint de caché: {value}")
    return CacheEndpoint(host=host, port=port)


class ElastiCacheEndpointResolver:
    """Resuelve el endpoint primario desde ElastiCache o desde la config."""

    def __init__(self, settings=None, client=None):
        self.settings = settings or default_settings
        self._client = client
        self._endpoint: Optional[CacheEndpoint] = None

    def invalidate(self) -> None:
        """Fuerza a resolver el endpoint de nuevo en el siguiente acceso."""
        self._endpoint = None

    def resolve(self, refresh: bool = False) -> CacheEndpoint:
        if self._endpoint is not None and not refresh:
            return self._endpoint

        if self.settings.ELASTICACHE_ENDPOINT:
            endpoint = parse_cache_endpoint(
                self.settings.ELASTICACHE_ENDPOINT,
                self.settings.ELASTICACHE_PORT,
            )
        else:
            endpoint = self._resolve_from_api()

        self._endpoint = endpoint
        return endpoint

    def _resolve_from_api(self) -> CacheEndpoint:
        group = self.settings.ELASTICACHE_REPLICATION_GROUP
        if not group:
            raise CacheError(
                "ELASTICACHE_REPLICATION_GROUP no está definido y "
                "ELASTICACHE_ENDPOINT está vacío."
            )

        try:
            response = self._build_client().describe_replication_groups(
                ReplicationGroupId=group
            )
        except Exception as exc:
            raise CacheError(
                f"No se pudo consultar ElastiCache para '{group}'.",
                details=str(exc),
            ) from exc

        groups = response.get("ReplicationGroups") or []
        if not groups:
            raise CacheError(f"ElastiCache no devolvió el grupo '{group}'.")

        node_groups = groups[0].get("NodeGroups") or []
        endpoint = None
        if node_groups:
            endpoint = node_groups[0].get("PrimaryEndpoint") or node_groups[0].get(
                "ReaderEndpoint"
            )
        endpoint = endpoint or groups[0].get("PrimaryEndpoint")
        if not endpoint or not endpoint.get("Address"):
            raise CacheError(
                f"ElastiCache no expuso un endpoint primario para '{group}'."
            )

        address = str(endpoint["Address"])
        port = int(endpoint.get("Port") or self.settings.ELASTICACHE_PORT)
        return CacheEndpoint(host=address, port=port)

    def _build_client(self):
        if self._client is not None:
            return self._client

        import boto3

        kwargs: dict[str, Any] = {}
        if self.settings.AWS_ENDPOINT_URL:
            kwargs["endpoint_url"] = self.settings.AWS_ENDPOINT_URL
        if self.settings.AWS_DEFAULT_REGION:
            kwargs["region_name"] = self.settings.AWS_DEFAULT_REGION
        if self.settings.AWS_ACCESS_KEY_ID:
            kwargs["aws_access_key_id"] = self.settings.AWS_ACCESS_KEY_ID
        secret = self.settings.AWS_SECRET_ACCESS_KEY
        if secret and secret.get_secret_value():
            kwargs["aws_secret_access_key"] = secret.get_secret_value()

        self._client = boto3.client("elasticache", **kwargs)
        return self._client


class LocalRedisEndpointResolver:
    """Endpoint fijo de Redis local (solo fallback de desarrollo/tests)."""

    def __init__(self, settings=None):
        self.settings = settings or default_settings

    def invalidate(self) -> None:
        return None

    def resolve(self, refresh: bool = False) -> CacheEndpoint:
        if not self.settings.REDIS_HOST:
            raise CacheError("REDIS_HOST no está definido.")
        return CacheEndpoint(
            host=self.settings.REDIS_HOST,
            port=int(self.settings.REDIS_PORT),
        )


class RedisCacheProvider:
    """Proveedor de cliente Redis/Valkey con reintento y re-resolución."""

    def __init__(
        self,
        settings=None,
        resolver=None,
        client_factory: Optional[Callable[[CacheEndpoint], redis.Redis]] = None,
    ):
        self.settings = settings or default_settings
        self._resolver = resolver or ElastiCacheEndpointResolver(self.settings)
        self._client_factory = client_factory or self._build_redis_client
        self._client: Optional[redis.Redis] = None

    def _build_redis_client(self, endpoint: CacheEndpoint) -> redis.Redis:
        timeout = self.settings.CACHE_SOCKET_TIMEOUT_SECONDS
        return redis.Redis(
            host=endpoint.host,
            port=endpoint.port,
            db=self.settings.REDIS_DB_INDEX,
            decode_responses=True,
            socket_connect_timeout=timeout,
            socket_timeout=timeout,
            health_check_interval=self.settings.CACHE_HEALTH_CHECK_INTERVAL_SECONDS,
        )

    def client(self) -> redis.Redis:
        """Devuelve el cliente, resolviendo el endpoint de forma perezosa."""
        if self._client is None:
            endpoint = self._resolver.resolve()
            logger.info(
                "Conectando a caché en %s:%s", endpoint.host, endpoint.port
            )
            self._client = self._client_factory(endpoint)
        return self._client

    def reset(self, refresh_endpoint: bool = True) -> None:
        """Cierra el cliente actual y permite re-resolver el endpoint."""
        client, self._client = self._client, None
        if client is not None:
            try:
                client.close()
            except Exception:  # pragma: no cover - cierre best-effort
                logger.debug("No se pudo cerrar el cliente de caché.", exc_info=True)
        if refresh_endpoint and hasattr(self._resolver, "invalidate"):
            self._resolver.invalidate()

    def ping(self) -> bool:
        """
        Comprueba la conexión.

        Si el endpoint cambió tras un reinicio de Floci, el primer intento
        falla y se re-resuelve una sola vez.
        """
        try:
            return bool(self.client().ping())
        except Exception as exc:
            logger.warning("Ping de caché falló; se reintenta: %s", exc)
            self.reset()
            try:
                return bool(self.client().ping())
            except Exception as retry_exc:
                raise CacheError(
                    "No se pudo conectar al backend de caché.",
                    details=str(retry_exc),
                ) from retry_exc

    def close(self) -> None:
        self.reset(refresh_endpoint=False)
