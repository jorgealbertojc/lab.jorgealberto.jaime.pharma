"""
Configuración del modelo de embeddings para RAG.

El proveedor se selecciona con la bandera `EMBEDDINGS_PROVIDER` a través de
la fábrica de proveedores. En local se usa Ollama; en staging, Bedrock.
"""

from langchain_core.embeddings import Embeddings

from app.core.config import settings
from app.providers.factory import get_embeddings_provider


def get_embeddings() -> Embeddings:
    """
    Retorna el modelo de embeddings configurado.

    Returns:
        Embeddings: Objeto listo para generar embeddings.

    Raises:
        ValueError: Si el modelo de embeddings no está configurado en .env.
        ConfigurationError: Si el proveedor seleccionado aún no está listo.
    """
    return get_embeddings_provider(settings).get_embeddings()
