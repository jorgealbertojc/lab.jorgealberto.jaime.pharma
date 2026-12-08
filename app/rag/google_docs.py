"""
Recuperación de documentos desde Google Drive / Google Docs.

Es la segunda capa de la cascada de conocimiento. Si no hay credenciales,
carpeta configurada o permisos, devuelve una lista vacía para que el agente
continúe con la siguiente capa (Internet).
"""

import logging
import re
from typing import List, Optional

import requests
from google.auth.transport.requests import Request as GoogleAuthRequest
from google.oauth2.service_account import Credentials
from langchain_core.documents import Document

from app.core.config import settings as default_settings

logger = logging.getLogger(__name__)

_DRIVE_API = "https://www.googleapis.com/drive/v3"
_SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
_GOOGLE_DOC_MIME = "application/vnd.google-apps.document"


class GoogleDocsRetriever:
    """
    Busca texto dentro de documentos de Google Drive.

    Args:
        max_results: Número máximo de documentos a devolver.
        settings: Instancia de Settings (opcional).
    """

    def __init__(self, max_results: Optional[int] = None, settings=None):
        self.settings = settings or default_settings
        self.max_results = max_results or self.settings.GOOGLE_DOCS_MAX_RESULTS
        self._token: Optional[str] = None

    def is_configured(self) -> bool:
        return bool(self.settings.GOOGLE_APPLICATION_CREDENTIALS)

    def _get_token(self) -> Optional[str]:
        if self._token:
            return self._token
        if not self.is_configured():
            return None

        try:
            credentials = Credentials.from_service_account_file(
                self.settings.GOOGLE_APPLICATION_CREDENTIALS,
                scopes=_SCOPES,
            )
            credentials.refresh(GoogleAuthRequest())
            self._token = credentials.token
            return self._token
        except Exception as e:
            logger.warning(f"No se pudo autenticar con Google Drive: {e}")
            return None

    def _list_documents(self, token: str) -> List[dict]:
        query = "mimeType='application/vnd.google-apps.document' and trashed=false"
        folder_id = getattr(self.settings, "GOOGLE_DRIVE_FOLDER_ID", "")
        if folder_id:
            query = f"'{folder_id}' in parents and {query}"

        try:
            response = requests.get(
                f"{_DRIVE_API}/files",
                headers={"Authorization": f"Bearer {token}"},
                params={
                    "q": query,
                    "fields": "files(id,name,modifiedTime)",
                    "orderBy": "modifiedTime desc",
                    "pageSize": max(self.max_results * 5, 20),
                },
                timeout=10,
            )
            response.raise_for_status()
            return response.json().get("files", [])
        except Exception as e:
            logger.warning(f"No se pudieron listar documentos de Google Drive: {e}")
            return []

    def _export_document(self, token: str, file_id: str) -> str:
        try:
            response = requests.get(
                f"{_DRIVE_API}/files/{file_id}/export",
                headers={"Authorization": f"Bearer {token}"},
                params={"mimeType": "text/plain"},
                timeout=15,
            )
            response.raise_for_status()
            return response.text
        except Exception as e:
            logger.warning(f"No se pudo exportar el documento {file_id}: {e}")
            return ""

    @staticmethod
    def _score(text: str, terms: List[str]) -> int:
        lowered = text.lower()
        return sum(lowered.count(term) for term in terms if term)

    def search(self, query: str) -> List[Document]:
        """Busca documentos relevantes por coincidencia de términos."""
        query = (query or "").strip()
        if not query or not self.is_configured():
            return []

        token = self._get_token()
        if not token:
            return []

        terms = [t for t in re.findall(r"\w+", query.lower()) if len(t) > 2]
        if not terms:
            return []

        files = self._list_documents(token)
        scored: List[tuple[int, dict, str]] = []

        for file in files:
            text = self._export_document(token, file["id"])
            if not text:
                continue
            score = self._score(text, terms)
            if score > 0:
                scored.append((score, file, text))

        scored.sort(key=lambda item: item[0], reverse=True)

        documents: List[Document] = []
        for score, file, text in scored[: self.max_results]:
            documents.append(
                Document(
                    page_content=text,
                    metadata={
                        "source": "google_docs",
                        "document_id": file["id"],
                        "title": file.get("name", ""),
                        "score": score,
                    },
                )
            )
        return documents

    def search_as_context(self, query: str) -> str:
        """Devuelve los documentos encontrados como contexto para el LLM."""
        documents = self.search(query)
        if not documents:
            return ""
        return "\n\n".join(
            f"[Google Docs: {doc.metadata.get('title', 'sin título')}]\n{doc.page_content}"
            for doc in documents
        )
