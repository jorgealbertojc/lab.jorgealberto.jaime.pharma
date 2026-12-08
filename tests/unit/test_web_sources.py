"""
Tests de confiabilidad de fuentes para la búsqueda en Internet.
"""

from app.agent.nodes import AgentNodes
from app.tools.web_search import WebSearch


def test_trusted_medical_domains_are_accepted():
    assert WebSearch.is_trusted_source("https://medlineplus.gov/paracetamol.html")
    assert WebSearch.is_trusted_source("https://www.who.int/news-room/fact-sheets")
    assert WebSearch.is_trusted_source("https://cima.aemps.es/cima/publico/home.html")
    assert WebSearch.is_trusted_source("https://pubmed.ncbi.nlm.nih.gov/123456/")


def test_non_medical_sources_are_rejected():
    assert not WebSearch.is_trusted_source("https://mi-blog-personal.blogspot.com/paracetamol")
    assert not WebSearch.is_trusted_source("https://foro-salud.example.com/tema/123")
    assert not WebSearch.is_trusted_source("https://www.facebook.com/groups/farmacia")
    assert not WebSearch.is_trusted_source("")


def test_internet_instruction_requires_citations_and_trusted_sources():
    instruction = AgentNodes._source_instruction("internet")

    assert "Fuentes consultadas" in instruction
    assert "URL" in instruction
    assert "blogs" in instruction.lower()
    assert "páginas personales" in instruction.lower()
    assert "No inventes" in instruction


def test_non_internet_sources_do_not_require_web_citations():
    assert "Fuentes consultadas" not in AgentNodes._source_instruction("vector_db")
    assert "Fuentes consultadas" not in AgentNodes._source_instruction("google_docs")
