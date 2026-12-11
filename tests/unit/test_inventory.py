"""Tests unitarios del repositorio de inventario en DynamoDB."""

from decimal import Decimal

import pytest

from app.core.config import Settings
from app.core.exceptions import ConfigurationError
from app.inventory.schema import Medicamento
from app.providers.dynamodb_inventory import (
    DynamoDBInventoryRepository,
    NO_CATEGORIA,
    NO_LOTE,
)


class FakeTable:
    """Tabla DynamoDB en memoria con paginación y consultas por GSI."""

    def __init__(self, items=None, page_size=None):
        self.items = [dict(item) for item in (items or [])]
        self.page_size = page_size
        self.put_calls = []
        self.delete_calls = []
        self.scan_calls = 0
        self.query_calls = 0

    def _page(self, items, start):
        if not self.page_size:
            return items[start:], None
        page = items[start : start + self.page_size]
        last = None
        if start + self.page_size < len(items):
            last = {"offset": start + self.page_size}
        return page, last

    def scan(self, ExclusiveStartKey=None, **kwargs):
        self.scan_calls += 1
        start = (ExclusiveStartKey or {}).get("offset", 0)
        page, last = self._page(self.items, start)
        response = {"Items": page}
        if last:
            response["LastEvaluatedKey"] = last
        return response

    def query(self, IndexName=None, KeyConditionExpression=None, ExclusiveStartKey=None, **kwargs):
        self.query_calls += 1
        value = KeyConditionExpression.get_expression()["values"][-1]
        field = "producto" if IndexName == "producto-index" else "categoria"
        matched = [item for item in self.items if item.get(field) == value]
        start = (ExclusiveStartKey or {}).get("offset", 0)
        page, last = self._page(matched, start)
        response = {"Items": page}
        if last:
            response["LastEvaluatedKey"] = last
        return response

    def put_item(self, Item):
        self.put_calls.append(dict(Item))
        key = (Item["codigo"], Item["lote"])
        for index, current in enumerate(self.items):
            if (current["codigo"], current["lote"]) == key:
                self.items[index] = dict(Item)
                return
        self.items.append(dict(Item))

    def get_item(self, Key):
        for item in self.items:
            if (item["codigo"], item["lote"]) == (Key["codigo"], Key["lote"]):
                return {"Item": item}
        return {}

    def delete_item(self, Key):
        self.delete_calls.append(dict(Key))
        self.items = [
            item
            for item in self.items
            if (item["codigo"], item["lote"])
            != (Key["codigo"], Key["lote"])
        ]


class FakeResource:
    def __init__(self, table):
        self._table = table

    def Table(self, name):
        return self._table


def _settings(**overrides):
    return Settings(_env_file=None, **overrides)


def _repo(table, cache_ttl=0, **overrides):
    return DynamoDBInventoryRepository(
        settings=_settings(**overrides),
        client=FakeResource(table),
        cache_ttl=cache_ttl,
    )


def _item(**overrides):
    data = {
        "codigo": "7501000000001",
        "lote": "L-001",
        "producto": "Ibuprofeno 400 mg",
        "tipo_venta": "LIBRE VENTA",
        "marca": "Genérico",
        "stock": 10,
        "stock_real": 12,
        "precio_compra": 1.5,
        "precio_publico": 2.5,
        "vendidos_piezas": 3,
        "categoria": "ANALGÉSICO",
        "updated_at": "2026-01-01T10:00:00",
    }
    data.update(overrides)
    return data


def _medicamento(**overrides):
    data = {
        "codigo": "7501000000001",
        "lote": "L-001",
        "producto": "Ibuprofeno 400 mg",
        "tipo_venta": "LIBRE VENTA",
        "marca": "Genérico",
        "stock": 10,
        "stock_real": 12,
        "precio_compra": 1.5,
        "precio_publico": 2.5,
        "vendidos_piezas": 3,
        "categoria": "ANALGÉSICO",
    }
    data.update(overrides)
    return Medicamento(**data)


def test_requires_table_name():
    with pytest.raises(ConfigurationError):
        DynamoDBInventoryRepository(
            settings=_settings(DYNAMODB_INVENTORY_TABLE=""),
            client=FakeResource(FakeTable()),
        )


def test_fetch_inventory_maps_decimals_and_latest_timestamp():
    table = FakeTable(
        [
            _item(
                stock=Decimal("10"),
                stock_real=Decimal("12"),
                precio_compra=Decimal("1.50"),
                vendidos_piezas=Decimal("3"),
            ),
            _item(
                codigo="7501000000002",
                lote="L-002",
                producto="Paracetamol 500 mg",
                updated_at="2026-02-01T09:00:00",
            ),
        ]
    )
    repo = _repo(table)

    inventario = repo.fetch_inventory()

    assert len(inventario.medicamentos) == 2
    first = inventario.medicamentos[0]
    assert first.stock == 10
    assert first.stock_real == 12
    assert first.precio_compra == 1.5
    assert first.vendidos_piezas == 3
    assert inventario.ultima_actualizacion == "2026-02-01T09:00:00"


def test_fetch_inventory_empty_table_returns_empty_inventory():
    repo = _repo(FakeTable())

    inventario = repo.fetch_inventory()

    assert inventario.medicamentos == []
    assert inventario.ultima_actualizacion is None


def test_fetch_inventory_skips_invalid_records():
    table = FakeTable([_item(producto=None), _item(codigo="2", lote="L2")])
    repo = _repo(table)

    inventario = repo.fetch_inventory()

    assert [m.codigo for m in inventario.medicamentos] == ["2"]


def test_scan_paginates_until_last_key_is_empty():
    table = FakeTable([_item(codigo=str(i), lote="L1") for i in range(5)], page_size=2)
    repo = _repo(table)

    inventario = repo.fetch_inventory()

    assert len(inventario.medicamentos) == 5
    assert table.scan_calls == 3


def test_put_medicamento_converts_numbers_and_defaults():
    table = FakeTable()
    repo = _repo(table)

    item = repo.put_medicamento(
        _medicamento(lote=None, categoria=None, precio_publico=3)
    )

    assert item["lote"] == NO_LOTE
    assert item["categoria"] == NO_CATEGORIA
    assert item["precio_publico"] == Decimal("3.0")
    assert item["stock"] == Decimal("10")
    assert "updated_at" in item
    assert table.put_calls == [item]


def test_put_medicamento_replaces_same_codigo_and_lote():
    table = FakeTable([_item(stock=Decimal("1"))])
    repo = _repo(table)

    repo.put_medicamento(_medicamento(stock=7))

    assert len(table.items) == 1
    assert table.items[0]["stock"] == Decimal("7")


def test_get_medicamento_returns_none_when_missing():
    repo = _repo(FakeTable([_item()]))

    assert repo.get_medicamento("7501000000001", "L-001").producto
    assert repo.get_medicamento("inexistente") is None


def test_delete_medicamento_uses_default_lote():
    table = FakeTable([_item(lote=NO_LOTE)])
    repo = _repo(table)

    repo.delete_medicamento("7501000000001")

    assert table.delete_calls == [
        {"codigo": "7501000000001", "lote": NO_LOTE}
    ]
    assert table.items == []


def test_list_by_categoria_uses_gsi():
    table = FakeTable(
        [
            _item(codigo="1", categoria="ANALGÉSICO"),
            _item(codigo="2", categoria="ANTIBIÓTICO"),
            _item(codigo="3", categoria="ANALGÉSICO"),
        ]
    )
    repo = _repo(table)

    result = repo.list_by_categoria("ANALGÉSICO")

    assert sorted(m.codigo for m in result) == ["1", "3"]
    assert table.query_calls == 1


def test_list_by_producto_uses_gsi():
    table = FakeTable(
        [
            _item(codigo="1", producto="Ibuprofeno"),
            _item(codigo="2", producto="Paracetamol"),
        ]
    )
    repo = _repo(table)

    result = repo.list_by_producto("Ibuprofeno")

    assert [m.codigo for m in result] == ["1"]


def test_cache_reuses_inventory_until_invalidated():
    table = FakeTable([_item()])
    repo = DynamoDBInventoryRepository(
        settings=_settings(),
        client=FakeResource(table),
        cache_ttl=60,
    )

    repo.fetch_inventory()
    repo.fetch_inventory()
    assert table.scan_calls == 1

    repo.fetch_inventory(force=True)
    assert table.scan_calls == 2

    repo.put_medicamento(_medicamento(codigo="2", lote="L2"))
    repo.fetch_inventory()
    assert table.scan_calls == 3
