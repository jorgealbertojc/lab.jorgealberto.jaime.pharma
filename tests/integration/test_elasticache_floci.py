"""Tests de integración de ElastiCache for Valkey contra Floci."""

import os
import time
import uuid

import pytest

from app.core.config import Settings
from app.core.exceptions import CacheError
from app.inventory.cache import InventoryCache
from app.inventory.schema import Inventario, Medicamento
from app.memory.persistent import PersistentMemory
from app.providers.elasticache import (
    ElastiCacheEndpointResolver,
    RedisCacheProvider,
)

pytestmark = pytest.mark.integration

GROUP = os.environ.get("ELASTICACHE_REPLICATION_GROUP", "pharma-cache")


def _settings(**overrides) -> Settings:
    endpoint = os.environ.get("AWS_ENDPOINT_URL")
    if not endpoint:
        pytest.skip("AWS_ENDPOINT_URL no está definido; se omite Floci.")

    values = dict(
        _env_file=None,
        AWS_ENDPOINT_URL=endpoint,
        AWS_DEFAULT_REGION=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
        AWS_ACCESS_KEY_ID=os.environ.get("AWS_ACCESS_KEY_ID", "test"),
        AWS_SECRET_ACCESS_KEY=os.environ.get("AWS_SECRET_ACCESS_KEY", "test"),
        CACHE_BACKEND="elasticache",
        ELASTICACHE_ENDPOINT="",
        ELASTICACHE_PORT=int(os.environ.get("ELASTICACHE_PORT", "6479")),
        ELASTICACHE_REPLICATION_GROUP=GROUP,
    )
    values.update(overrides)
    return Settings(**values)


@pytest.fixture(scope="module")
def provider() -> RedisCacheProvider:
    config = _settings()
    cache_provider = RedisCacheProvider(
        config,
        resolver=ElastiCacheEndpointResolver(config),
    )
    try:
        cache_provider.ping()
    except CacheError as exc:
        pytest.skip(f"ElastiCache no está disponible en Floci: {exc}")
    yield cache_provider
    cache_provider.close()


def test_endpoint_is_resolved_from_floci(provider: RedisCacheProvider):
    endpoint = ElastiCacheEndpointResolver(provider.settings).resolve()

    assert endpoint.host
    assert endpoint.port > 0
    assert provider.ping() is True


def test_inventory_cache_round_trip_and_ttl(provider: RedisCacheProvider):
    client = provider.client()
    key = f"test:inventory:{uuid.uuid4().hex[:8]}"
    cache = InventoryCache(redis_client=client, key=key, ttl=60)
    inventario = Inventario(
        medicamentos=[
            Medicamento(
                codigo="7500000000001",
                lote="L-FLOCI",
                producto="IBUPROFENO 400 MG",
                tipo_venta="LIBRE VENTA",
                marca="GENÉRICO",
                stock=3,
                stock_real=3,
                precio_compra=10.0,
                precio_publico=20.0,
                categoria="ANALGÉSICO",
            )
        ],
        ultima_actualizacion="2026-01-01T00:00:00",
    )

    try:
        assert cache.set(inventario) is True
        recovered = cache.get()
        assert recovered is not None
        assert recovered.ultima_actualizacion == inventario.ultima_actualizacion
        assert [m.codigo for m in recovered.medicamentos] == ["7500000000001"]
        assert recovered.medicamentos[0].stock == 3
        ttl = client.ttl(key)
        assert 1 <= ttl <= 60
    finally:
        cache.clear()


def test_persistent_memory_per_session(provider: RedisCacheProvider):
    client = provider.client()
    session_a = f"test-a-{uuid.uuid4().hex[:8]}"
    session_b = f"test-b-{uuid.uuid4().hex[:8]}"
    memory_a = PersistentMemory(session_id=session_a, redis_client=client)
    memory_b = PersistentMemory(session_id=session_b, redis_client=client)

    try:
        memory_a.add_message("user", "Hola")
        memory_a.add_message("assistant", "Hola, ¿en qué puedo ayudarte?")

        assert [m["content"] for m in memory_a.get_messages()] == [
            "Hola",
            "Hola, ¿en qué puedo ayudarte?",
        ]
        assert memory_b.get_messages() == []
    finally:
        memory_a.clear()
        memory_b.clear()


def test_provider_reconnects_after_reset(provider: RedisCacheProvider):
    assert provider.ping() is True

    provider.reset()
    time.sleep(0.1)

    assert provider.ping() is True
