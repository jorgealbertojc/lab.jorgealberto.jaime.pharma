# tests/unit/test_elasticache_provider.py
"""
Tests unitarios del adaptador de ElastiCache.

No hacen red: el cliente de la API y el cliente Redis se inyectan como fakes.
"""

import time
from pathlib import Path

import pytest

from app.core.config import Settings
from app.core.exceptions import CacheError
from app.providers.dynamodb_inventory import DynamoDBInventoryRepository
from app.providers.elasticache import (
    CacheEndpoint,
    ElastiCacheEndpointResolver,
    RedisCacheProvider,
    parse_cache_endpoint,
)


def _settings(**overrides) -> Settings:
    env_file = Path(f"/tmp/.cache-{time.time():.6f}.env")
    env_file.touch()
    try:
        return Settings(_env_file=env_file, **overrides)
    finally:
        env_file.unlink(missing_ok=True)


class FakeElastiCacheClient:
    def __init__(self, response=None, error=None):
        self.response = response
        self.error = error
        self.calls = []

    def describe_replication_groups(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response


class FakeRedisClient:
    def __init__(self, ping_results=None):
        self.ping_results = list(ping_results or [True])
        self.closed = False
        self.pings = 0

    def ping(self):
        result = self.ping_results[min(self.pings, len(self.ping_results) - 1)]
        self.pings += 1
        if isinstance(result, Exception):
            raise result
        return result

    def close(self):
        self.closed = True


def _group_response(address="localhost", port=6479):
    return {
        "ReplicationGroups": [
            {
                "NodeGroups": [
                    {"PrimaryEndpoint": {"Address": address, "Port": port}}
                ]
            }
        ]
    }


class TestParseCacheEndpoint:
    def test_host_only_uses_default_port(self):
        endpoint = parse_cache_endpoint("localhost", 6479)
        assert endpoint == CacheEndpoint("localhost", 6479)

    def test_host_and_port(self):
        endpoint = parse_cache_endpoint("cache.local:6380", 6379)
        assert endpoint == CacheEndpoint("cache.local", 6380)

    def test_redis_url(self):
        endpoint = parse_cache_endpoint("redis://cache.local:6381/0", 6379)
        assert endpoint == CacheEndpoint("cache.local", 6381)

    def test_ipv6(self):
        endpoint = parse_cache_endpoint("[::1]:6479", 6379)
        assert endpoint == CacheEndpoint("::1", 6479)

    def test_empty_endpoint_raises(self):
        with pytest.raises(CacheError):
            parse_cache_endpoint("", 6379)

    def test_invalid_port_raises(self):
        with pytest.raises(CacheError):
            parse_cache_endpoint("cache.local:not-a-port", 6379)


class TestElastiCacheEndpointResolver:
    def test_uses_explicit_endpoint_without_api(self):
        settings = _settings(ELASTICACHE_ENDPOINT="cache.local:6380")
        client = FakeElastiCacheClient(error=AssertionError("no debe llamarse"))
        resolver = ElastiCacheEndpointResolver(settings, client=client)

        assert resolver.resolve() == CacheEndpoint("cache.local", 6380)
        assert client.calls == []

    def test_resolves_from_floci_api(self):
        settings = _settings(
            ELASTICACHE_ENDPOINT="",
            ELASTICACHE_REPLICATION_GROUP="pharma-cache",
        )
        client = FakeElastiCacheClient(_group_response("localhost", 6479))
        resolver = ElastiCacheEndpointResolver(settings, client=client)

        assert resolver.resolve() == CacheEndpoint("localhost", 6479)
        assert client.calls == [{"ReplicationGroupId": "pharma-cache"}]

    def test_caches_endpoint_until_invalidated(self):
        settings = _settings(ELASTICACHE_REPLICATION_GROUP="pharma-cache")
        client = FakeElastiCacheClient(_group_response())
        resolver = ElastiCacheEndpointResolver(settings, client=client)

        resolver.resolve()
        resolver.resolve()
        assert len(client.calls) == 1

        resolver.invalidate()
        resolver.resolve()
        assert len(client.calls) == 2

    def test_missing_group_and_endpoint_raises(self):
        settings = _settings(
            ELASTICACHE_ENDPOINT="",
            ELASTICACHE_REPLICATION_GROUP="",
        )
        resolver = ElastiCacheEndpointResolver(settings)

        with pytest.raises(CacheError, match="ELASTICACHE_REPLICATION_GROUP"):
            resolver.resolve()

    def test_api_error_becomes_cache_error(self):
        settings = _settings(ELASTICACHE_REPLICATION_GROUP="pharma-cache")
        resolver = ElastiCacheEndpointResolver(
            settings,
            client=FakeElastiCacheClient(error=RuntimeError("boom")),
        )

        with pytest.raises(CacheError, match="No se pudo consultar ElastiCache"):
            resolver.resolve()

    def test_response_without_endpoint_raises(self):
        settings = _settings(ELASTICACHE_REPLICATION_GROUP="pharma-cache")
        resolver = ElastiCacheEndpointResolver(
            settings,
            client=FakeElastiCacheClient({"ReplicationGroups": []}),
        )

        with pytest.raises(CacheError):
            resolver.resolve()


class TestRedisCacheProvider:
    def test_client_is_lazy_and_cached(self):
        settings = _settings(ELASTICACHE_ENDPOINT="cache.local:6479")
        created = []

        def factory(endpoint):
            created.append(endpoint)
            return FakeRedisClient()

        provider = RedisCacheProvider(settings, client_factory=factory)

        assert created == []
        first = provider.client()
        second = provider.client()
        assert first is second
        assert created == [CacheEndpoint("cache.local", 6479)]

    def test_ping_retries_after_failure_and_resets(self):
        settings = _settings(ELASTICACHE_ENDPOINT="cache.local:6479")
        clients = []

        def factory(endpoint):
            results = (
                [ConnectionError("caído")] if not clients else [True]
            )
            client = FakeRedisClient(ping_results=results)
            clients.append(client)
            return client

        provider = RedisCacheProvider(settings, client_factory=factory)

        assert provider.ping() is True
        assert len(clients) == 2
        assert clients[0].closed is True
        assert clients[1].pings == 1

    def test_ping_raises_cache_error_when_unreachable(self):
        settings = _settings(ELASTICACHE_ENDPOINT="cache.local:6479")

        def factory(endpoint):
            return FakeRedisClient(
                ping_results=[ConnectionError("caído"), ConnectionError("sigue caído")]
            )

        provider = RedisCacheProvider(settings, client_factory=factory)

        with pytest.raises(CacheError, match="No se pudo conectar"):
            provider.ping()

    def test_close_is_safe_without_client(self):
        provider = RedisCacheProvider(_settings())
        provider.close()
        provider.reset()


class FakeCacheStore:
    """Cliente mínimo compatible con InventoryCache."""

    def __init__(self):
        self.values = {}

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value):
        self.values[key] = value
        return True

    def delete(self, key):
        return 1 if self.values.pop(key, None) is not None else 0

    def exists(self, key):
        return 1 if key in self.values else 0

    def ttl(self, key):
        return -1 if key in self.values else -2

    def expire(self, key, ttl):
        return key in self.values


class FakeCacheProvider:
    def __init__(self, store):
        self.store = store

    def client(self):
        return self.store


class FakeDynamoTable:
    def __init__(self, items):
        self.items = items

    def scan(self, **kwargs):
        return {"Items": list(self.items)}


class FakeDynamoResource:
    def __init__(self, table):
        self._table = table

    def Table(self, name):
        return self._table


def test_inventory_repository_uses_shared_cache():
    item = {
        "codigo": "123",
        "lote": "L1",
        "producto": "Ibuprofeno",
        "tipo_venta": "LIBRE VENTA",
        "marca": "Genérico",
        "stock": 10,
        "stock_real": 8,
        "precio_compra": 1.5,
        "precio_publico": 2.5,
    }
    table = FakeDynamoTable([item])
    store = FakeCacheStore()
    repo = DynamoDBInventoryRepository(
        settings=_settings(
            DYNAMODB_INVENTORY_TABLE="pharma-inventory",
            INVENTORY_CACHE_TTL_SECONDS=30,
        ),
        client=FakeDynamoResource(table),
        cache_provider=FakeCacheProvider(store),
    )

    first = repo.fetch_inventory()
    assert [m.codigo for m in first.medicamentos] == ["123"]
    assert "inventory:pharma-inventory" in store.values

    # Cambia DynamoDB y descarta la caché en proceso; la segunda lectura debe
    # venir de la caché compartida.
    table.items = []
    repo._cached_inventory = None
    second = repo.fetch_inventory()
    assert [m.codigo for m in second.medicamentos] == ["123"]
