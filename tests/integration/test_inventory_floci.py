"""Test de integración del inventario DynamoDB contra Floci."""

import os
import uuid

import pytest

from app.core.config import Settings
from app.inventory.schema import Medicamento
from app.providers.dynamodb_inventory import DynamoDBInventoryRepository

pytestmark = pytest.mark.integration

TABLE = os.environ.get("DYNAMODB_INVENTORY_TABLE", "pharma-inventory")


def _settings() -> Settings:
    endpoint = os.environ.get("AWS_ENDPOINT_URL", "")
    if not endpoint:
        pytest.skip("AWS_ENDPOINT_URL no está definido; se omite Floci.")

    config = Settings(
        _env_file=None,
        AWS_ENDPOINT_URL=endpoint,
        AWS_DEFAULT_REGION=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"),
        AWS_ACCESS_KEY_ID=os.environ.get("AWS_ACCESS_KEY_ID", "test"),
        AWS_SECRET_ACCESS_KEY=os.environ.get("AWS_SECRET_ACCESS_KEY", "test"),
        INVENTORY_BACKEND="dynamodb",
        DYNAMODB_INVENTORY_TABLE=TABLE,
        INVENTORY_CACHE_TTL_SECONDS=0,
    )

    try:
        repository = DynamoDBInventoryRepository(settings=config)
        repository.client().meta.client.describe_table(TableName=TABLE)
    except Exception as e:
        pytest.skip(f"Floci o la tabla {TABLE} no están disponibles: {e}")

    return config


def _medicamento(codigo, lote, **overrides):
    data = {
        "codigo": codigo,
        "lote": lote,
        "producto": "PRODUCTO DE PRUEBA",
        "tipo_venta": "LIBRE VENTA",
        "marca": "TEST",
        "stock": 5,
        "stock_real": 4,
        "precio_compra": 1.25,
        "precio_publico": 2.5,
        "categoria": "PRUEBAS",
    }
    data.update(overrides)
    return Medicamento(**data)


def test_dynamodb_inventory_round_trip():
    settings = _settings()
    repository = DynamoDBInventoryRepository(settings=settings)
    codigo = f"test-{uuid.uuid4().hex[:12]}"
    lote = "L-TEST"

    try:
        repository.put_medicamento(_medicamento(codigo, lote))

        stored = repository.get_medicamento(codigo, lote)
        assert stored is not None
        assert stored.codigo == codigo
        assert stored.stock == 5
        assert stored.precio_publico == 2.5

        inventory = repository.fetch_inventory(force=True)
        assert any(m.codigo == codigo for m in inventory.medicamentos)

        by_category = repository.list_by_categoria("PRUEBAS")
        assert any(m.codigo == codigo for m in by_category)
    finally:
        repository.delete_medicamento(codigo, lote)

    assert repository.get_medicamento(codigo, lote) is None


def test_dynamodb_keeps_multiple_lotes_of_same_codigo():
    settings = _settings()
    repository = DynamoDBInventoryRepository(settings=settings)
    codigo = f"test-{uuid.uuid4().hex[:12]}"

    try:
        repository.put_medicamento(_medicamento(codigo, "L-A", stock=1))
        repository.put_medicamento(_medicamento(codigo, "L-B", stock=2))

        lotes = {
            m.lote: m.stock
            for m in repository.fetch_inventory(force=True).medicamentos
            if m.codigo == codigo
        }
        assert lotes == {"L-A": 1, "L-B": 2}
    finally:
        repository.delete_medicamento(codigo, "L-A")
        repository.delete_medicamento(codigo, "L-B")
