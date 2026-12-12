"""
Indexación incremental de documentos S3 en la base vectorial.

Chroma se mantiene como backend de rollback. El backend por defecto es
OpenSearch (`app/providers/opensearch_vector.py`). El worker depende de este
contrato, no de un backend concreto.
"""

import logging
from typing import List, Optional, Protocol, runtime_checkable

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.core.config import settings as default_settings
from app.rag.embeddings import get_embeddings

logger = logging.getLogger(__name__)


@runtime_checkable
class DocumentIndexer(Protocol):
    """Contrato que debe cumplir el indexador usado por el worker."""

    def reindex(self, key: str, text: str, sha256: str | None = None) -> int:
        """Reemplaza los fragmentos del documento y devuelve cuántos indexó."""
        ...

    def delete(self, key: str) -> None:
        """Elimina todos los fragmentos del documento."""
        ...


class ChromaDocumentIndexer:
    """Indexador incremental sobre Chroma con metadatos de origen S3."""

    def __init__(
        self,
        settings=None,
        embeddings=None,
        vectorstore=None,
        chunk_size: Optional[int] = None,
        chunk_overlap: Optional[int] = None,
    ):
        self.settings = settings or default_settings
        self._embeddings = embeddings
        self._vectorstore = vectorstore
        self._owns_store = vectorstore is None
        self.chunk_size = chunk_size or self.settings.INGESTION_CHUNK_SIZE
        self.chunk_overlap = (
            chunk_overlap
            if chunk_overlap is not None
            else self.settings.INGESTION_CHUNK_OVERLAP
        )

    def _store(self):
        if self._vectorstore is None:
            from langchain_chroma import Chroma

            embeddings = self._embeddings or get_embeddings()
            self._vectorstore = Chroma(
                collection_name=self.settings.CHROMA_COLLECTION_NAME,
                embedding_function=embeddings,
                host=self.settings.CHROMA_HOST,
                port=self.settings.CHROMA_PORT,
            )
        return self._vectorstore

    def _split(self, key: str, text: str, sha256: str | None) -> List[Document]:
        metadata = {"source": "s3", "key": key}
        if sha256:
            metadata["sha256"] = sha256

        splitter = RecursiveCharacterTextSplitter(
            chunk_size=self.chunk_size,
            chunk_overlap=self.chunk_overlap,
        )
        return splitter.split_documents(
            [Document(page_content=text, metadata=metadata)]
        )

    def reindex(self, key: str, text: str, sha256: str | None = None) -> int:
        chunks = self._split(key, text, sha256)
        store = self._store()

        # Reemplazo completo del documento: evita fragmentos obsoletos si el
        # nuevo contenido es más corto que el anterior.
        self.delete(key)
        if not chunks:
            return 0

        store.add_documents(
            chunks,
            ids=[f"{_doc_id(key)}:{index}" for index in range(len(chunks))],
        )
        logger.info(f"Reindexado s3://{key}: {len(chunks)} fragmentos.")
        return len(chunks)

    def delete(self, key: str) -> None:
        self._store().delete(where={"key": key})
        logger.info(f"Eliminados fragmentos de s3://{key}.")

    def clear(self) -> None:
        """Elimina toda la colección para una reindexación completa."""
        self._store().delete_collection()
        if self._owns_store:
            # El cliente de Chroma queda inutilizado tras borrar la colección;
            # se recrea de forma perezosa en el siguiente acceso.
            self._vectorstore = None
        logger.info("Colección vectorial eliminada para reindexar desde cero.")


def _doc_id(key: str) -> str:
    """ID estable y apto para Chroma a partir de la clave S3."""
    return key.replace("/", "__")
