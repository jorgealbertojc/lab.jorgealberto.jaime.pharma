# tests/integration/tools/test_search_inventory.py
"""
Tests de integración para SearchInventory.

Usan el inventario sintético de `data/inventory_sample_synthetic.csv`.
Estos tests verifican que la herramienta de búsqueda funcione correctamente
con datos representativos del inventario.
"""

import pytest

from app.inventory.schema import Inventario
from app.tools.search_inventory import SearchInventory


class TestSearchInventory:
    """Suite de tests de integración para SearchInventory."""

    def test_search_by_name(self, inventario_real: Inventario) -> None:
        """
        Given: Un inventario real con datos.
        When: Se busca por nombre parcial "ibuprofeno".
        Then: Se obtienen medicamentos que contienen "ibuprofeno" en el nombre.
        """
        # Given
        searcher = SearchInventory(inventario_real)

        # When
        results = searcher.search("ibuprofeno")

        # Then
        assert len(results) > 0, "Debería haber al menos un medicamento con ibuprofeno"
        for med in results:
            assert "ibuprofeno" in med.producto.lower(), f"Producto: {med.producto}"

    def test_search_by_code(self, inventario_real: Inventario) -> None:
        """
        Given: Un inventario real.
        When: Se busca por un código conocido.
        Then: Se obtiene el medicamento con ese código exacto.
        """
        # Given
        searcher = SearchInventory(inventario_real)
        # Código conocido del archivo CSV de ejemplo
        codigo_conocido = "7501000000028"  # PARACETAMOL 500 MG

        # When
        results = searcher.search(codigo_conocido)

        # Then
        assert len(results) == 1, f"Debería encontrar exactamente 1 medicamento con código {codigo_conocido}"
        assert results[0].codigo == codigo_conocido

    def test_search_by_marca(self, inventario_real: Inventario) -> None:
        """
        Given: Un inventario real.
        When: Se busca por nombre de marca (ej. "GENÉRICO").
        Then: Se obtienen medicamentos de esa marca.
        """
        # Given
        searcher = SearchInventory(inventario_real)
        marca = "GENÉRICO"

        # When
        results = searcher.search(marca)

        # Then
        assert len(results) > 0, f"Debería haber al menos un medicamento de la marca {marca}"
        for med in results:
            assert marca in med.marca.upper() or marca in med.marca, f"Marca: {med.marca}"

    def test_search_by_category(self, inventario_real: Inventario) -> None:
        """
        Given: Un inventario real.
        When: Se busca por categoría "ANALGÉSICO".
        Then: Se obtienen medicamentos de esa categoría.
        """
        # Given
        searcher = SearchInventory(inventario_real)

        # When
        results = searcher.search_by_category("ANALGÉSICO")

        # Then
        assert len(results) > 0, "Debería haber al menos un medicamento en la categoría ANALGÉSICO"
        for med in results:
            assert med.categoria == "ANALGÉSICO", f"Categoría: {med.categoria}"

    def test_search_no_results(self, inventario_real: Inventario) -> None:
        """
        Given: Un inventario real.
        When: Se busca un texto que no existe.
        Then: Se obtiene lista vacía.
        """
        # Given
        searcher = SearchInventory(inventario_real)

        # When
        results = searcher.search("xyzxyzxyz")

        # Then
        assert len(results) == 0

    def test_search_and_format_table(self, inventario_real: Inventario) -> None:
        """
        Given: Un inventario real.
        When: Se busca "paracetamol" y se formatea como tabla.
        Then: El resultado es un string con formato tabla Markdown.
        """
        # Given
        searcher = SearchInventory(inventario_real)

        # When
        result = searcher.search_and_format("paracetamol", format_type="table")

        # Then
        assert "|" in result, "El resultado debería contener una tabla Markdown"
        assert "paracetamol" in result.lower(), "El resultado debería contener el término de búsqueda"

    def test_search_and_format_list(self, inventario_real: Inventario) -> None:
        """
        Given: Un inventario real.
        When: Se busca "paracetamol" y se formatea como lista.
        Then: El resultado es un string con viñetas.
        """
        # Given
        searcher = SearchInventory(inventario_real)

        # When
        result = searcher.search_and_format("paracetamol", format_type="list")

        # Then
        assert "- **" in result, "El resultado debería contener viñetas con negritas"
        assert "paracetamol" in result.lower(), "El resultado debería contener el término de búsqueda"

    def test_search_by_category_and_format(self, inventario_real: Inventario) -> None:
        """
        Given: Un inventario real.
        When: Se busca categoría "ANALGÉSICO" y se formatea como tabla.
        Then: El resultado es un string con tabla Markdown.
        """
        # Given
        searcher = SearchInventory(inventario_real)

        # When
        result = searcher.search_by_category_and_format("ANALGÉSICO", format_type="table")

        # Then
        assert "|" in result, "El resultado debería contener una tabla Markdown"
        assert "No se encontraron" not in result, "El resultado no debería ser un mensaje de error"

    def test_search_empty_query(self, inventario_real: Inventario) -> None:
        """
        Given: Un inventario real.
        When: Se busca con una cadena vacía.
        Then: Se obtiene lista vacía.
        """
        # Given
        searcher = SearchInventory(inventario_real)

        # When
        results = searcher.search("")
        results2 = searcher.search("   ")

        # Then
        assert len(results) == 0
        assert len(results2) == 0
