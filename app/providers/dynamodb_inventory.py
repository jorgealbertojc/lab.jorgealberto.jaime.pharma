"""
Repositorio de inventario sobre Amazon DynamoDB.

La tabla usa clave compuesta:

- ``codigo`` (partition key): código de barras o identificador del producto.
- ``lote`` (sort key): número de lote. Si falta, se usa ``SIN-LOTE``.

Así se conservan varios lotes del mismo producto. Hay dos GSIs para búsquedas
por nombre (``producto-index``) y por categoría (``categoria-index``).

En local se ejecuta contra Floci con ``AWS_ENDPOINT_URL`` apuntando a
``http://localhost:4566``. En staging usa DynamoDB real.
"""

import logging
import time
from datetime import datetime
from decimal import Decimal
from typing import List, Optional

from app.core.config import settings as default_settings
from app.core.exceptions import ConfigurationError
from app.inventory.schema import Inventario, Medicamento

logger = logging.getLogger(__name__)

NO_LOTE = "SIN-LOTE"
NO_CATEGORIA = "SIN-CATEGORIA"

_INT_FIELDS = ("stock", "stock_real", "vendidos_piezas")
_FLOAT_FIELDS = (
    "precio_compra",
    "precio_publico",
    "precio_didi",
    "costo_real_por_vender",
)


class DynamoDBInventoryRepository:
    """Adaptador de inventario respaldado por DynamoDB."""

    def __init__(
        self,
        settings=None,
        client=None,
        table_name: Optional[str] = None,
        cache_ttl: Optional[int] = None,
        cache_provider=None,
    ):
        self.settings = settings or default_settings
        self._client = client
        self.table_name = table_name or self.settings.DYNAMODB_INVENTORY_TABLE
        if not self.table_name:
            raise ConfigurationError(
                "DYNAMODB_INVENTORY_TABLE no está definido en la configuración."
            )

        ttl = (
            self.settings.INVENTORY_CACHE_TTL_SECONDS
            if cache_ttl is None
            else cache_ttl
        )
        self.cache_ttl = ttl or 0
        self._cache_provider = cache_provider
        self._shared_cache = None
        self._cached_inventory: Optional[Inventario] = None
        self._cached_at = 0.0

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
        return boto3.resource("dynamodb", **kwargs)

    def client(self):
        if self._client is None:
            self._client = self._build_client()
        return self._client

    def table(self):
        return self.client().Table(self.table_name)

    def _get_shared_cache(self):
        """
        Crea la caché distribuida de forma perezosa.

        Si ElastiCache no está disponible, se degrada a la caché en proceso
        sin bloquear la lectura de DynamoDB.
        """
        if self.cache_ttl <= 0 or self._cache_provider is None:
            return None
        if self._shared_cache is None:
            try:
                from app.inventory.cache import InventoryCache

                self._shared_cache = InventoryCache(
                    redis_client=self._cache_provider.client(),
                    key=f"inventory:{self.table_name}",
                    ttl=self.cache_ttl,
                )
            except Exception as exc:
                logger.warning(
                    "Caché distribuida no disponible, se usa caché en proceso: %s",
                    exc,
                )
                self._cache_provider = None
                return None
        return self._shared_cache

    def invalidate_cache(self) -> None:
        """Descarta el inventario en memoria y en caché compartida."""
        self._cached_inventory = None
        self._cached_at = 0.0
        if self._shared_cache is not None:
            try:
                self._shared_cache.clear()
            except Exception as exc:
                logger.warning("No se pudo limpiar la caché compartida: %s", exc)

    # ------------------------------------------------------------
    # Conversión entre modelo y DynamoDB
    # ------------------------------------------------------------
    @staticmethod
    def _to_item(medicamento: Medicamento) -> dict:
        item = medicamento.model_dump()
        item["lote"] = item.get("lote") or NO_LOTE
        item["categoria"] = item.get("categoria") or NO_CATEGORIA

        # DynamoDB no acepta None.
        item = {key: value for key, value in item.items() if value is not None}

        for field in _INT_FIELDS:
            if field in item:
                item[field] = Decimal(str(int(item[field])))
        for field in _FLOAT_FIELDS:
            if field in item:
                item[field] = Decimal(str(float(item[field])))

        item["updated_at"] = datetime.now().isoformat()
        return item

    @staticmethod
    def _from_item(item: dict) -> Optional[Medicamento]:
        data = dict(item)
        updated_at = data.pop("updated_at", None)
        for field in _INT_FIELDS:
            if field in data:
                data[field] = int(data[field])
        for field in _FLOAT_FIELDS:
            if field in data:
                data[field] = float(data[field])
        try:
            return Medicamento(**data)
        except Exception as e:
            logger.error(f"Registro de inventario inválido: {e}")
            return None

    def _scan_all(self) -> List[dict]:
        items: List[dict] = []
        kwargs = {}
        while True:
            response = self.table().scan(**kwargs)
            items.extend(response.get("Items", []))
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                break
            kwargs["ExclusiveStartKey"] = last_key
        return items

    def _query_all(self, index: str, key_name: str, value: str) -> List[dict]:
        from boto3.dynamodb.conditions import Key

        items: List[dict] = []
        kwargs = {
            "IndexName": index,
            "KeyConditionExpression": Key(key_name).eq(value),
        }
        while True:
            response = self.table().query(**kwargs)
            items.extend(response.get("Items", []))
            last_key = response.get("LastEvaluatedKey")
            if not last_key:
                break
            kwargs["ExclusiveStartKey"] = last_key
        return items

    # ------------------------------------------------------------
    # Lectura
    # ------------------------------------------------------------
    def fetch_inventory(self, force: bool = False) -> Inventario:
        """Devuelve el inventario completo, con caché distribuida y en proceso."""
        shared_cache = self._get_shared_cache()
        if not force and shared_cache is not None:
            cached = shared_cache.get()
            if cached is not None:
                self._cached_inventory = cached
                self._cached_at = time.monotonic()
                return cached

        now = time.monotonic()
        if (
            not force
            and self.cache_ttl > 0
            and self._cached_inventory is not None
            and now - self._cached_at < self.cache_ttl
        ):
            return self._cached_inventory

        medicamentos: List[Medicamento] = []
        latest = None
        for item in self._scan_all():
            medicamento = self._from_item(item)
            if medicamento is None:
                continue
            medicamentos.append(medicamento)
            updated = item.get("updated_at")
            if updated and (latest is None or updated > latest):
                latest = updated

        inventario = Inventario(
            medicamentos=medicamentos,
            ultima_actualizacion=latest,
        )
        self._cached_inventory = inventario
        self._cached_at = now
        if shared_cache is not None:
            shared_cache.set(inventario)
        return inventario

    def get_medicamento(
        self, codigo: str, lote: Optional[str] = None
    ) -> Optional[Medicamento]:
        response = self.table().get_item(
            Key={"codigo": str(codigo), "lote": lote or NO_LOTE}
        )
        item = response.get("Item")
        return self._from_item(item) if item else None

    def list_by_categoria(self, categoria: str) -> List[Medicamento]:
        items = self._query_all("categoria-index", "categoria", categoria)
        return [m for m in (self._from_item(i) for i in items) if m is not None]

    def list_by_producto(self, producto: str) -> List[Medicamento]:
        items = self._query_all("producto-index", "producto", producto)
        return [m for m in (self._from_item(i) for i in items) if m is not None]

    # ------------------------------------------------------------
    # Escritura
    # ------------------------------------------------------------
    def put_medicamento(self, medicamento: Medicamento) -> dict:
        item = self._to_item(medicamento)
        self.table().put_item(Item=item)
        self.invalidate_cache()
        return item

    def put_many(self, medicamentos: List[Medicamento]) -> int:
        """Escribe una lista de medicamentos y devuelve cuántos se guardaron."""
        for medicamento in medicamentos:
            self.put_medicamento(medicamento)
        return len(medicamentos)

    def delete_medicamento(self, codigo: str, lote: Optional[str] = None) -> None:
        self.table().delete_item(
            Key={"codigo": str(codigo), "lote": lote or NO_LOTE}
        )
        self.invalidate_cache()

    def clear(self) -> int:
        """Elimina todos los registros de la tabla y devuelve cuántos borró."""
        items = self._scan_all()
        for item in items:
            self.table().delete_item(
                Key={"codigo": item["codigo"], "lote": item["lote"]}
            )
        self.invalidate_cache()
        return len(items)
