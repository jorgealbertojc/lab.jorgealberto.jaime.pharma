"""
Tests de la cascada de conocimiento: Vector DB -> Documentos S3 -> Internet.
"""

from langchain_core.documents import Document

from app.agent.nodes import AgentNodes
from app.agent.state import create_initial_state


class FakeRetriever:
    k = 3

    def __init__(self, documents=None, relevance=0.9):
        self.documents = documents or []
        self.relevance = relevance
        self.called = False

    def retrieve_with_relevance(self, query):
        self.called = True
        return [(Document(page_content=doc), self.relevance) for doc in self.documents]


class FakeDocuments:
    def __init__(self, context=""):
        self.context = context
        self.called = False

    def search_as_context(self, query):
        self.called = True
        return self.context


class FakeWebSearch:
    def __init__(self, available=True, context=""):
        self.available = available
        self.context = context
        self.called = False

    def is_available(self):
        return self.available

    def search_as_context(self, query):
        self.called = True
        return self.context


def build_nodes(retriever, document_repository, web_search):
    """Crea AgentNodes sin inicializar LLM ni dependencias externas."""
    nodes = AgentNodes.__new__(AgentNodes)
    nodes.retriever = retriever
    nodes.document_repository = document_repository
    nodes.web_search = web_search
    return nodes


def test_vector_db_has_priority():
    retriever = FakeRetriever(["La farmacocinética estudia el recorrido del fármaco."])
    documents = FakeDocuments("contenido de S3")
    web = FakeWebSearch(context="contenido de internet")

    nodes = build_nodes(retriever, documents, web)
    result = nodes.retrieve_docs_node(create_initial_state("¿Qué es la farmacocinética?"))

    assert result["source"] == "vector_db"
    assert "farmacocinética" in result["context"]
    assert documents.called is False
    assert web.called is False


def test_falls_back_to_document_repository_when_vector_db_has_no_support():
    retriever = FakeRetriever(["texto sin relación con la pregunta"])
    documents = FakeDocuments("Información corporativa sobre ibuprofeno.")
    web = FakeWebSearch(context="contenido de internet")

    nodes = build_nodes(retriever, documents, web)
    result = nodes.retrieve_docs_node(create_initial_state("¿Qué es el ibuprofeno?"))

    assert result["source"] == "documents"
    assert "ibuprofeno" in result["context"]
    assert web.called is False


def test_falls_back_to_internet_when_previous_layers_fail():
    retriever = FakeRetriever(["texto sin relación"])
    documents = FakeDocuments("")
    web = FakeWebSearch(available=True, context="Resultado web relevante.")

    nodes = build_nodes(retriever, documents, web)
    result = nodes.retrieve_docs_node(create_initial_state("¿Quién ganó el mundial 2022?"))

    assert result["source"] == "internet"
    assert web.called is True
    assert result["context"] == "Resultado web relevante."


def test_internet_available_without_results_still_allows_answer():
    retriever = FakeRetriever(["texto sin relación"])
    documents = FakeDocuments("")
    web = FakeWebSearch(available=True, context="")

    nodes = build_nodes(retriever, documents, web)
    result = nodes.retrieve_docs_node(create_initial_state("Pregunta cualquiera"))

    assert result["source"] == "internet"
    assert result["context"] is None


def test_only_returns_no_info_when_internet_is_unavailable():
    retriever = FakeRetriever(["texto sin relación"])
    documents = FakeDocuments("")
    web = FakeWebSearch(available=False)

    nodes = build_nodes(retriever, documents, web)
    state = create_initial_state("Pregunta sin fuentes")
    result = nodes.retrieve_docs_node(state)
    assert result["source"] == "none"

    state.update(result)
    answer = nodes.generate_response_node(state)["final_answer"]
    assert "No hay información disponible" in answer
    assert "no hay acceso a Internet" in answer
