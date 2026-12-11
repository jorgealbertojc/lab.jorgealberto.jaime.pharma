"""Fixtures compartidas para los tests de herramientas de inventario."""

import csv
from pathlib import Path

import pytest

from app.inventory.schema import Inventario, Medicamento

CSV_PATH = (
    Path(__file__).resolve().parents[3]
    / "data"
    / "inventory_sample_synthetic.csv"
)


@pytest.fixture(scope="module")
def inventario_real() -> Inventario:
    """Inventario sintético estable para probar las herramientas."""
    with CSV_PATH.open(encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.DictReader(handle))
    medicamentos = [Medicamento(**row) for row in rows]
    return Inventario(
        medicamentos=medicamentos,
        ultima_actualizacion="2026-01-01T00:00:00",
    )
