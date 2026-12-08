from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict
from app.core.enums import Environments, IndexMetric, LogLevels


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Ruta absoluta al .env en la raíz del proyecto (dos niveles arriba de src/core)
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        frozen=True,
    )

    # ------------------------------------------------------------
    # Entorno y logs
    # ------------------------------------------------------------
    AGENT_ENVIRONMENT: Environments = Environments.DEVELOPMENT
    AGENT_LOG_LEVEL: LogLevels = LogLevels.INFO
    AGENT_NAME: str = "pharma-assistant"

    # ------------------------------------------------------------
    # Ollama / Modelos
    # ------------------------------------------------------------
    IA_MODEL_HOST: str = "localhost"
    IA_MODEL_EMBEDDED_NAME: str = "nomic-embed-text"
    IA_MODEL_PROVIDER: str = "nvidia"       # "nvidia" (API) | "ollama" (local)
    IA_MODEL_AGENT_NAME: str = "nvidia/nemotron-3.5-lightning-30b-a3b"
    IA_MODEL_BASE_URL: str = ""             # vacío = endpoint oficial de NVIDIA
    NVIDIA_API_KEY: str = ""                # API key de build.nvidia.com
    IA_MODEL_API_KEY: str = ""              # Ollama no requiere, pero se deja por compatibilidad
    IA_MODEL_TEMPERATURE: float = 0.0
    IA_MODEL_TIMEOUT: int = 60              # segundos máximos por llamada al LLM
    IA_MODEL_MAX_TOKENS: int = 8192         # límite de tokens (incluye razonamiento del modelo)
    IA_MODEL_FALLBACK_NAME: str = ""        # Modelo local a usar si el configurado no está disponible

    # ------------------------------------------------------------
    # Pinecone
    # ------------------------------------------------------------
    PINECONE_HOST: str = "localhost"
    PINECONE_INDEX_NAME: str = "lab"
    PINECONE_INDEX_DIMENSIONS: int = 768
    PINECONE_INDEX_METRIC: IndexMetric = IndexMetric.COSINE
    PINECONE_API_KEY: str = "pclocal"

    # ------------------------------------------------------------
    # Redis
    # ------------------------------------------------------------
    REDIS_HOST: str = "localhost"
    REDIS_PORT: int = 6379
    REDIS_DB_INDEX: int = 0
    REDIS_TTL_SECONDS: int | None = None    # None = sin expiración

    # Chroma vector store
    CHROMA_HOST: str = "localhost"
    CHROMA_PORT: int = 8000
    CHROMA_PERSIST_DIR: str = "chroma_data"
    CHROMA_COLLECTION_NAME: str = "default"

    # ------------------------------------------------------------
    # Cascada de conocimiento: Vector DB -> Google Docs -> Internet
    # ------------------------------------------------------------
    RAG_RELEVANCE_THRESHOLD: float = 0.3
    GOOGLE_DRIVE_FOLDER_ID: str = ""
    GOOGLE_DOCS_MAX_RESULTS: int = 5
    WEB_SEARCH_MAX_RESULTS: int = 5
    WEB_SEARCH_TIMEOUT: int = 8
    WEB_SEARCH_MEDICAL_ONLY: bool = True

    # ------------------------------------------------------------
    # Google Sheets (Inventario)
    # ------------------------------------------------------------
    GOOGLE_APPLICATION_CREDENTIALS: str = ""  # Ruta al archivo JSON de la cuenta de servicio
    SPREADSHEET_ID: str = ""                  # ID del documento de Google Sheets

    @classmethod
    def from_env_file(cls, env_file: Path | None = None) -> "Settings":
        """
        Crea una instancia de Settings cargando variables desde un archivo .env específico.

        Args:
            env_file: Ruta al archivo .env. Si es None, se usa la ruta por defecto (raíz del proyecto).

        Returns:
            Instancia de Settings con las variables del archivo indicado.

        Uso:
            # Para tests con archivo vacío o temporal
            settings = Settings.from_env_file(Path("/dev/null"))

            # Para usar un .env alternativo
            settings = Settings.from_env_file(Path("config/test.env"))
        """
        if env_file is None:
            env_file = Path(__file__).parent.parent.parent / ".env"
        return cls(_env_file=env_file)


# Instancia global por defecto (carga el .env de la raíz del proyecto)
settings = Settings()
