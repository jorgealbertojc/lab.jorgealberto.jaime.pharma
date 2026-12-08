# src/agent/nodes.py
"""
Nodos del grafo del agente.

Cada nodo implementa una funcionalidad específica:
- retrieve_docs: Consulta documentos externos (RAG).
- search_inventory: Busca medicamentos en el inventario.
- suggest_upsell: Sugiere productos complementarios.
- generate_response: Genera la respuesta final con el LLM.
- should_continue: Función de enrutamiento para decidir si continuar o finalizar.

Las dependencias se inyectan a través de la clase AgentNodes para facilitar
el testing y el desacoplamiento.
"""

import logging
import re
import unicodedata
from typing import Dict, Any, Literal, List

import requests
from langchain_core.messages import HumanMessage, AIMessage, BaseMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_ollama import ChatOllama
from langchain_nvidia_ai_endpoints import ChatNVIDIA

from app.core.config import settings
from app.inventory.schema import Inventario, Medicamento
from app.rag.retriever import Retriever
from app.rag.google_docs import GoogleDocsRetriever
from app.tools import SearchDocs, SearchInventory, SuggestUpsell, ResponseFormatter
from app.tools.web_search import WebSearch

from .state import AgentState

logger = logging.getLogger(__name__)


class AgentNodes:
    """
    Encapsula los nodos del agente, inyectando las dependencias necesarias.

    Args:
        retriever: Instancia del retriever de RAG.
        inventory: Objeto Inventario con todos los medicamentos.
        google_docs: Recuperador de Google Docs (opcional).
        web_search: Buscador de Internet (opcional).
    """

    def __init__(
        self,
        retriever: Retriever,
        inventory: Inventario,
        google_docs: GoogleDocsRetriever | None = None,
        web_search: WebSearch | None = None,
    ):
        self.retriever = retriever
        self.inventory = inventory

        # Cascada de conocimiento: Vector DB -> Google Docs -> Internet
        self.google_docs = google_docs or GoogleDocsRetriever()
        self.web_search = web_search or WebSearch()

        # Inicializar herramientas
        self.search_docs = SearchDocs(retriever)
        self.search_inventory = SearchInventory(inventory)
        self.suggest_upsell = SuggestUpsell(
            inventory,
            search_docs=self.search_docs,
        )
        self.formatter = ResponseFormatter()

        # Inicializar modelo de lenguaje (ChatOllama)
        self.llm = self._build_llm()

        # Prompt template para la generación de respuestas
        self.prompt_template = ChatPromptTemplate.from_messages([
            ("system", """Eres un asistente farmacéutico profesional y útil.
Responde la pregunta del usuario siguiendo esta prioridad de fuentes:
1. Vector DB (documentos internos indexados).
2. Google Docs (documentos corporativos).
3. Internet (resultados de búsqueda web).

Reglas:
- Usa primero el contexto proporcionado. Si no alcanza, usa las demás fuentes disponibles.
- Si el contexto está vacío pero hay acceso a Internet, responde con tu conocimiento general e indica que la respuesta no proviene de las fuentes internas.
- No inventes datos, dosis, precios ni números de lote.
- Formatea la respuesta en Markdown (títulos, negritas, listas, etc.).

**Fuente usada:** {source}

{source_instruction}

**Historial de la conversación:**
{history}

**Contexto recuperado (Vector DB / Google Docs / Internet):**
{context}

**Resultados del inventario:**
{inventory_results}

**Sugerencias de venta adicional:**
{suggestions}
"""),
            ("human", "{question}")
        ])

    # ------------------------------------------------------------
    # Construcción del LLM
    # ------------------------------------------------------------

    def _available_models(self) -> List[str]:
        """Devuelve los modelos instalados en el servidor Ollama."""
        try:
            response = requests.get(
                f"{settings.IA_MODEL_HOST.rstrip('/')}/api/tags", timeout=5
            )
            response.raise_for_status()
            return [m.get("name", "") for m in response.json().get("models", [])]
        except Exception as e:
            logger.warning(f"No se pudo consultar los modelos de Ollama: {e}")
            return []

    def _build_llm(self) -> Any:
        """
        Crea el cliente del LLM.

        - Si el proveedor es "nvidia" y hay NVIDIA_API_KEY, usa la API de
          NVIDIA NIM (Nemotron).
        - Si no hay API key, cae a un modelo local de Ollama para no romper
          el agente.
        """
        provider = settings.IA_MODEL_PROVIDER.strip().lower()

        if provider == "nvidia":
            if settings.NVIDIA_API_KEY:
                kwargs: Dict[str, Any] = {
                    "model": settings.IA_MODEL_AGENT_NAME,
                    "api_key": settings.NVIDIA_API_KEY,
                    "temperature": settings.IA_MODEL_TEMPERATURE,
                    "timeout": settings.IA_MODEL_TIMEOUT,
                    "max_tokens": settings.IA_MODEL_MAX_TOKENS,
                }
                if settings.IA_MODEL_BASE_URL:
                    kwargs["base_url"] = settings.IA_MODEL_BASE_URL

                logger.info(
                    f"Usando NVIDIA NIM con el modelo "
                    f"'{settings.IA_MODEL_AGENT_NAME}'."
                )
                return ChatNVIDIA(**kwargs)

            logger.warning(
                "IA_MODEL_PROVIDER='nvidia' pero NVIDIA_API_KEY está vacía. "
                "Configúrala en .env para usar Nemotron. Mientras tanto se "
                "usará un modelo local de Ollama."
            )

        return self._build_ollama()

    def _build_ollama(self, model: str | None = None) -> ChatOllama:
        """Crea un cliente ChatOllama, con fallback a un modelo instalado."""
        model = model or settings.IA_MODEL_AGENT_NAME
        available = self._available_models()

        if available and model not in available:
            fallback = settings.IA_MODEL_FALLBACK_NAME
            if fallback not in available:
                candidates = [m for m in available if "embed" not in m.lower()]
                fallback = candidates[0] if candidates else available[0]
            logger.warning(
                f"El modelo '{model}' no está disponible en Ollama. "
                f"Se usará el modelo local '{fallback}'."
            )
            model = fallback

        return ChatOllama(
            model=model,
            base_url=settings.IA_MODEL_HOST,
            temperature=settings.IA_MODEL_TEMPERATURE,
            client_kwargs={"timeout": settings.IA_MODEL_TIMEOUT},
        )

    # ------------------------------------------------------------
    # Nodos del grafo
    # ------------------------------------------------------------

    _STOPWORDS = {
        "que", "qué", "como", "cómo", "cual", "cuál", "cuales", "cuáles",
        "quien", "quién", "quienes", "quiénes", "donde", "dónde", "cuando",
        "cuándo", "porque", "para", "por", "con", "sin", "del", "las", "los",
        "una", "unos", "unas", "este", "esta", "estos", "estas", "ese", "esa",
        "esos", "esas", "es", "son", "ser", "está", "estan", "están", "hay",
        "tiene", "tienen", "puede", "pueden", "sobre", "entre", "más", "mas",
        "muy", "se", "su", "sus", "al", "lo", "la", "el", "de", "en", "y",
        "o", "a", "un", "mi", "tu", "nos", "les", "le", "ya", "si", "sí",
        "no", "me", "te", "han", "ha", "fue", "era", "cual", "cuanto",
        "cuánto", "cuanta", "cuánta",
    }

    @staticmethod
    def _normalize(text: str) -> str:
        text = text.lower()
        text = unicodedata.normalize("NFKD", text)
        return "".join(c for c in text if not unicodedata.combining(c))

    def _has_lexical_support(self, question: str, documents: List[str]) -> bool:
        """
        Comprueba que al menos un término significativo de la pregunta
        aparezca en los documentos recuperados.

        Evita que la Vector DB responda preguntas sin relación solo porque
        los embeddings devuelven una similitud media.
        """
        terms = [
            self._normalize(t)
            for t in re.findall(r"\w+", question)
            if len(t) > 2
        ]
        terms = [t for t in terms if t not in self._STOPWORDS and not t.isdigit()]
        if not terms:
            return True

        corpus = self._normalize("\n".join(documents))
        return any(term in corpus for term in terms)

    def retrieve_docs_node(self, state: AgentState) -> Dict[str, Any]:
        """
        Recupera contexto siguiendo la cascada de conocimiento:

        1. Vector DB (Chroma).
        2. Google Docs.
        3. Internet.

        Solo se devuelve ``source="none"`` cuando ninguna capa pudo aportar
        contexto y no hay acceso a Internet.
        """
        question = state.get("question", "")
        if not question:
            return {
                "context": None,
                "source": None,
                "error": "No se proporcionó pregunta.",
            }

        # --------------------------------------------------------
        # 1. Vector DB
        # --------------------------------------------------------
        try:
            scored_docs = self.retriever.retrieve_with_relevance(question)
            relevant = [
                (doc, score)
                for doc, score in scored_docs
                if score >= settings.RAG_RELEVANCE_THRESHOLD
            ]
            has_support = relevant and self._has_lexical_support(
                question, [doc.page_content for doc, _ in relevant]
            )
            if relevant and has_support:
                context = "\n\n".join(doc.page_content for doc, _ in relevant)
                logger.info(
                    f"Respuesta desde Vector DB "
                    f"(mejor relevancia={max(s for _, s in relevant):.3f})."
                )
                return {"context": context, "source": "vector_db", "error": None}
            logger.info(
                "La Vector DB no supera el umbral de relevancia o no hay "
                "coincidencia léxica; se continúa con Google Docs."
            )
        except Exception as e:
            logger.warning(f"Vector DB no disponible: {e}")

        # --------------------------------------------------------
        # 2. Google Docs
        # --------------------------------------------------------
        try:
            context = self.google_docs.search_as_context(question)
            if context:
                logger.info("Respuesta desde Google Docs.")
                return {"context": context, "source": "google_docs", "error": None}
            logger.info(
                "Google Docs no devolvió resultados (no configurado o sin coincidencias); "
                "se continúa con Internet."
            )
        except Exception as e:
            logger.warning(f"Google Docs no disponible: {e}")

        # --------------------------------------------------------
        # 3. Internet
        # --------------------------------------------------------
        if self.web_search.is_available():
            try:
                context = self.web_search.search_as_context(question)
                if context:
                    logger.info("Respuesta desde Internet.")
                    return {"context": context, "source": "internet", "error": None}
                logger.info(
                    "Internet disponible pero sin resultados de búsqueda; "
                    "el LLM responderá con conocimiento general."
                )
                return {
                    "context": None,
                    "source": "internet",
                    "error": None,
                }
            except Exception as e:
                logger.warning(f"Búsqueda en Internet falló: {e}")
                # Hay Internet: se permite responder con conocimiento general.
                return {"context": None, "source": "internet", "error": None}

        # --------------------------------------------------------
        # Sin ninguna fuente y sin Internet
        # --------------------------------------------------------
        logger.warning(
            "No hay información en Vector DB ni Google Docs y no hay acceso a Internet."
        )
        return {"context": None, "source": "none", "error": None}

    def search_inventory_node(self, state: AgentState) -> Dict[str, Any]:
        """
        Nodo para buscar en el inventario.

        Args:
            state: Estado actual del agente.

        Returns:
            Diccionario con los resultados de la búsqueda (lista de dicts) o error.
        """
        question = state.get("question", "")
        if not question:
            return {"inventory_results": []}

        try:
            results = self.search_inventory.search(question)
            # Convertir a dict para serialización segura en el estado
            results_dicts = [med.model_dump() for med in results]
            return {"inventory_results": results_dicts}
        except Exception as e:
            logger.error(f"Error en search_inventory: {e}")
            return {"inventory_results": [], "error": str(e)}

    def suggest_upsell_node(self, state: AgentState) -> Dict[str, Any]:
        """
        Nodo para generar sugerencias de venta adicional.

        Args:
            state: Estado actual del agente.

        Returns:
            Diccionario con las sugerencias formateadas o error.
        """
        question = state.get("question", "")
        if not question:
            return {"suggestions": None}

        try:
            # Si hay resultados de inventario, pasamos el primero como referencia
            suggestion_text = self.suggest_upsell.suggest(question)
            return {"suggestions": suggestion_text}
        except Exception as e:
            logger.error(f"Error en suggest_upsell: {e}")
            return {"suggestions": None, "error": str(e)}

    def generate_response_node(self, state: AgentState) -> Dict[str, Any]:
        """
        Nodo para generar la respuesta final con el LLM.

        Args:
            state: Estado actual del agente.

        Returns:
            Diccionario con la respuesta final o error.
        """
        question = state.get("question", "")
        if not question:
            return {"final_answer": "No se proporcionó pregunta.", "error": "Pregunta vacía"}

        source = state.get("source")

        # Solo se responde que no hay información cuando no hay ninguna fuente
        # y además no existe acceso a Internet.
        if source == "none":
            return {
                "final_answer": (
                    "No hay información disponible para responder esta pregunta. "
                    "No se encontró en la base de conocimiento ni en Google Docs, "
                    "y no hay acceso a Internet para buscarla."
                ),
                "error": None,
            }

        # Preparar los datos del estado para el prompt
        history = state.get("messages", [])
        history_str = self._format_history(history)

        context = state.get("context") or "No hay contexto de las fuentes internas."

        inventory_results = state.get("inventory_results", [])
        inventory_str = self._format_inventory_results(inventory_results)

        suggestions = state.get("suggestions", "No hay sugerencias.")

        source_labels = {
            "vector_db": "Vector DB (documentos internos)",
            "google_docs": "Google Docs",
            "internet": "Internet",
        }
        source_str = source_labels.get(source or "", "Sin fuente interna")

        source_instruction = self._source_instruction(source)

        # Construir y ejecutar el prompt
        try:
            prompt = self.prompt_template.format(
                history=history_str,
                source=source_str,
                source_instruction=source_instruction,
                context=context,
                inventory_results=inventory_str,
                suggestions=suggestions,
                question=question
            )

            response = self.llm.invoke(prompt)
            content = response.content
            if not content:
                logger.warning(
                    "El LLM devolvió una respuesta vacía. "
                    f"finish_reason={getattr(response, 'response_metadata', {}).get('finish_reason')}"
                )
                return {
                    "final_answer": (
                        "No se pudo generar una respuesta con las fuentes disponibles. "
                        "Intenta reformular la pregunta."
                    ),
                    "error": None,
                }
            return {"final_answer": content}
        except Exception as e:
            logger.error(f"Error en generate_response: {e}")
            return {
                "final_answer": f"Lo siento, ocurrió un error al generar la respuesta: {e}",
                "error": str(e)
            }

    # ------------------------------------------------------------
    # Funciones auxiliares
    # ------------------------------------------------------------

    @staticmethod
    def _source_instruction(source: str | None) -> str:
        """Devuelve instrucciones específicas según la fuente usada."""
        if source == "internet":
            return """INSTRUCCIONES OBLIGATORIAS PARA RESPUESTAS DESDE INTERNET:
- Consulta y usa únicamente fuentes médicas, farmacéuticas o sanitarias confiables
  (organismos reguladores, agencias de salud, sociedades médicas, revistas
  científicas, hospitales y enciclopedias médicas reconocidas).
- Descarta por completo blogs, foros, redes sociales, páginas personales,
  contenido comercial sin respaldo sanitario y cualquier fuente no estrictamente
  médica o de medicamentos.
- Si el contexto incluye fuentes que no cumplan lo anterior, ignóralas.
- Cita siempre las fuentes consultadas al final de la respuesta en una sección
  llamada "**Fuentes consultadas**", incluyendo el título y la URL exacta de
  cada fuente usada.
- Cita únicamente URLs que aparezcan en el contexto. No inventes, completes ni
  supongas URLs.
- Si el contexto no contiene fuentes verificables, indícalo expresamente y no
  inventes citas; responde solo con conocimiento general claramente señalado.
"""
        if source in ("vector_db", "google_docs"):
            return """INSTRUCCIONES: usa como base el contexto recuperado de las fuentes
internas. No cites fuentes de Internet que no estén en el contexto."""
        return """INSTRUCCIONES: responde con la información disponible en el contexto,
sin inventar datos ni citar fuentes que no aparezcan en él."""

    def _format_history(self, messages: List[BaseMessage]) -> str:
        """Formatea el historial de mensajes para el prompt."""
        if not messages:
            return "No hay historial previo."
        lines = []
        for msg in messages:
            role = "Usuario" if isinstance(msg, HumanMessage) else "Asistente"
            lines.append(f"{role}: {msg.content}")
        return "\n".join(lines)

    def _format_inventory_results(self, results: List[Dict[str, Any]]) -> str:
        """Formatea los resultados del inventario para el prompt."""
        if not results:
            return "No hay resultados en inventario."
        # Reconstruir objetos Medicamento desde dicts
        medicamentos = [Medicamento(**med) for med in results]
        return self.formatter.format_medicamentos(
            medicamentos,
            format_type="table",
            max_items=5
        )

    # ------------------------------------------------------------
    # Función de enrutamiento
    # ------------------------------------------------------------

    def should_continue(self, state: AgentState) -> Literal["finish", "continue"]:
        """
        Decide si el grafo debe continuar o finalizar.

        Args:
            state: Estado actual del agente.

        Returns:
            "finish" si hay respuesta o error, "continue" en caso contrario.
        """
        if state.get("error") or state.get("final_answer"):
            return "finish"
        return "continue"
