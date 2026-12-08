"""
Indexador de documentos en Chroma.
Este módulo proporciona la clase Indexer que encapsula la lógica de indexación
de documentos de texto en el índice Chroma configurado.
"""

import argparse
from pathlib import Path

from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from langchain_chroma import Chroma

from app.core.config import settings as default_settings
from app.rag.embeddings import get_embeddings


class Indexer:
    """
    Indexa documentos de texto en Chroma.

    Args:
        file_path: Ruta al archivo de texto (.txt).
        chunk_size: Tamaño de cada fragmento (en caracteres). Default 500.
        chunk_overlap: Solapamiento entre fragmentos. Default 50.
        clear_first: Si es True, elimina la colección del índice antes de indexar.
    """

    def __init__(
        self,
        file_path: Path,
        chunk_size: int = 500,
        chunk_overlap: int = 50,
        clear_first: bool = False,
        settings=None,
    ):
        self.file_path = file_path
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.clear_first = clear_first
        self.settings = settings or default_settings

    def _new_store(self, embeddings) -> Chroma:
        return Chroma(
            collection_name=self.settings.CHROMA_COLLECTION_NAME,
            embedding_function=embeddings,
            host=self.settings.CHROMA_HOST,
            port=self.settings.CHROMA_PORT,
        )

    def index(self) -> int:
        """
        Ejecuta el proceso de indexación.

        Returns:
            int: Número de fragmentos indexados.

        Raises:
            FileNotFoundError: Si el archivo no existe.
            ValueError: Si la configuración de Chroma está incompleta.
            Exception: Cualquier error durante la conexión a Chroma o indexación.
        """
        # Validaciones
        if not self.file_path.exists():
            raise FileNotFoundError(f"El archivo {self.file_path} no existe.")

        if not self.settings.CHROMA_HOST:
            raise ValueError("CHROMA_HOST no está definido en la configuración.")
        if not self.settings.CHROMA_PORT:
            raise ValueError("CHROMA_PORT no está definido en la configuración.")

        # 1. Cargar documento
        with open(self.file_path, "r", encoding="utf-8") as f:
            text = f.read()
        docs = [Document(page_content=text)]

        # 2. Dividir en fragmentos
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=self.chunk_size,
            chunk_overlap=self.chunk_overlap,
        )
        chunks = splitter.split_documents(docs)

        if not chunks:
            raise ValueError("El documento no generó ningún fragmento.")

        # 3. Obtener embeddings
        embeddings = get_embeddings()

        # 4. Conectar con Chroma
        vectorstore = self._new_store(embeddings)

        # (Opcional) Limpiar la colección si se solicita
        if self.clear_first:
            vectorstore.delete_collection()
            # Recrear el store tras eliminar la colección
            vectorstore = self._new_store(embeddings)

        # 5. Añadir documentos
        vectorstore.add_documents(chunks)

        print(
            f"✅ Indexados {len(chunks)} fragmentos en la colección "
            f"'{self.settings.CHROMA_COLLECTION_NAME}'."
        )
        return len(chunks)


def main() -> None:
    parser = argparse.ArgumentParser(description="Indexa un documento de texto en Chroma.")
    parser.add_argument("file_path", type=Path, help="Ruta al archivo .txt a indexar.")
    parser.add_argument("--chunk-size", type=int, default=500)
    parser.add_argument("--chunk-overlap", type=int, default=50)
    parser.add_argument(
        "--clear-first",
        action="store_true",
        help="Elimina la colección antes de indexar.",
    )
    args = parser.parse_args()

    Indexer(
        file_path=args.file_path,
        chunk_size=args.chunk_size,
        chunk_overlap=args.chunk_overlap,
        clear_first=args.clear_first,
    ).index()


if __name__ == "__main__":
    main()
