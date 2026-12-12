import re
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.enums import (
    CacheBackends,
    ComputeModes,
    DocumentsBackends,
    EmbeddingsProviders,
    Environments,
    InventoryBackends,
    LLMProviders,
    LogLevels,
    ObservabilityBackends,
    VectorBackends,
    WebSearchBackends,
)
from app.core.exceptions import ConfigurationError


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
    # Cascada de conocimiento: Vector DB -> Documentos S3 -> Internet
    # ------------------------------------------------------------
    RAG_RELEVANCE_THRESHOLD: float = 0.3
    WEB_SEARCH_MAX_RESULTS: int = 5
    WEB_SEARCH_TIMEOUT: int = 8
    WEB_SEARCH_MEDICAL_ONLY: bool = True

    # ------------------------------------------------------------
    # Migración AWS: entorno y feature flags
    #
    # Los valores por defecto apuntan a Floci y a los adaptadores ya
    # validados (Chroma, S3, DynamoDB, DuckDuckGo). Los backends AWS
    # restantes se activan por bandera en su fase.
    # ------------------------------------------------------------
    APP_ENV: Environments = Environments.FLOCI
    AWS_ENDPOINT_URL: str = "http://localhost:4566"  # vacío = AWS real (staging)
    AWS_DEFAULT_REGION: str = "us-east-1"
    AWS_ACCESS_KEY_ID: str = ""             # credenciales dummy en Floci
    AWS_SECRET_ACCESS_KEY: SecretStr = SecretStr("")
    COMPUTE_MODE: ComputeModes = ComputeModes.LOCAL

    LLM_PROVIDER: LLMProviders | None = None  # si es None se usa IA_MODEL_PROVIDER
    LLM_BEDROCK_MODEL_ID: str = ""
    EMBEDDINGS_PROVIDER: EmbeddingsProviders = EmbeddingsProviders.OLLAMA
    EMBEDDINGS_BEDROCK_MODEL_ID: str = ""
    BEDROCK_LOCAL_STUB: bool = False         # permite Bedrock contra el stub de Floci
    BEDROCK_STUB_FALLBACK: bool = True       # si el stub se detecta, usa Ollama

    VECTOR_BACKEND: VectorBackends = VectorBackends.OPENSEARCH
    OPENSEARCH_ENDPOINT: str = ""             # vacío: se resuelve desde Floci
    OPENSEARCH_INDEX: str = "pharma_docs_nomic_768"
    OPENSEARCH_ALIAS: str = "pharma_docs"
    OPENSEARCH_DOMAIN: str = "pharma-docs"
    OPENSEARCH_USERNAME: str = ""
    OPENSEARCH_PASSWORD: SecretStr = SecretStr("")
    OPENSEARCH_USE_SSL: bool = False
    OPENSEARCH_VERIFY_CERTS: bool = False
    OPENSEARCH_TIMEOUT_SECONDS: int = 10

    INVENTORY_BACKEND: InventoryBackends = InventoryBackends.DYNAMODB
    DYNAMODB_INVENTORY_TABLE: str = "pharma-inventory"
    INVENTORY_CACHE_TTL_SECONDS: int = 30

    DOCS_BACKEND: DocumentsBackends = DocumentsBackends.S3
    S3_DOCUMENTS_BUCKET: str = "pharma-docs"
    S3_DOCUMENTS_PREFIX: str = ""
    S3_DOCS_MAX_RESULTS: int = 5
    S3_DOCS_MAX_BYTES: int = 2_000_000

    # Pipeline de ingesta S3 -> SQS -> worker
    SQS_DOCUMENTS_QUEUE: str = "pharma-docs-events"
    SQS_DOCUMENTS_QUEUE_URL: str = ""
    SQS_DOCUMENTS_DLQ: str = "pharma-docs-events-dlq"
    SQS_WAIT_TIME_SECONDS: int = 10
    SQS_MAX_MESSAGES: int = 10
    INGESTION_CHUNK_SIZE: int = 500
    INGESTION_CHUNK_OVERLAP: int = 50

    WEB_SEARCH_BACKEND: WebSearchBackends = WebSearchBackends.DUCKDUCKGO
    BEDROCK_KB_ID: str = ""
    BEDROCK_KB_SCORE_THRESHOLD: float = 0.3

    IAM_ENFORCEMENT: bool = False
    OBSERVABILITY_BACKEND: ObservabilityBackends = ObservabilityBackends.LOCAL

    # ------------------------------------------------------------
    # Caché y memoria conversacional (ElastiCache / Redis)
    # ------------------------------------------------------------
    CACHE_BACKEND: CacheBackends = CacheBackends.ELASTICACHE
    # Vacío: el endpoint se resuelve desde la API de ElastiCache.
    ELASTICACHE_ENDPOINT: str = ""
    ELASTICACHE_PORT: int = 6479
    ELASTICACHE_REPLICATION_GROUP: str = "pharma-cache"
    CACHE_SOCKET_TIMEOUT_SECONDS: int = 5
    CACHE_HEALTH_CHECK_INTERVAL_SECONDS: int = 30

    # ------------------------------------------------------------
    # Resolución de flags
    # ------------------------------------------------------------
    @property
    def effective_llm_provider(self) -> str:
        """Proveedor de LLM activo, con compatibilidad hacia IA_MODEL_PROVIDER."""
        if self.LLM_PROVIDER is not None:
            return self.LLM_PROVIDER.value
        return (self.IA_MODEL_PROVIDER or "nvidia").strip().lower()

    def embeddings_dimension(self) -> int | None:
        """Dimensión esperada según el proveedor/modelo de embeddings."""
        if self.EMBEDDINGS_PROVIDER == EmbeddingsProviders.OLLAMA:
            # nomic-embed-text es el modelo local por defecto.
            return 768
        if self.EMBEDDINGS_PROVIDER == EmbeddingsProviders.BEDROCK:
            model = (self.EMBEDDINGS_BEDROCK_MODEL_ID or "").lower()
            if "cohere" in model:
                return 1024
            if "titan" in model or "v2" in model:
                return 1024
        return None

    def index_dimension(self) -> int | None:
        """Dimensión codificada en el nombre del índice (p. ej. *_768)."""
        match = re.search(r"_(\d+)$", self.OPENSEARCH_INDEX or "")
        return int(match.group(1)) if match else None

    def backend_summary(self) -> dict[str, str]:
        """Resumen de los backends activos, útil para logs de arranque."""
        return {
            "app_env": self.APP_ENV.value,
            "compute_mode": self.COMPUTE_MODE.value,
            "llm": self.effective_llm_provider,
            "embeddings": self.EMBEDDINGS_PROVIDER.value,
            "vector": self.VECTOR_BACKEND.value,
            "inventory": self.INVENTORY_BACKEND.value,
            "cache": self.CACHE_BACKEND.value,
            "docs": self.DOCS_BACKEND.value,
            "web_search": self.WEB_SEARCH_BACKEND.value,
            "observability": self.OBSERVABILITY_BACKEND.value,
            "aws_endpoint": self.AWS_ENDPOINT_URL or "AWS real",
            "iam_enforcement": str(self.IAM_ENFORCEMENT).lower(),
        }

    def summary_line(self) -> str:
        """Resumen legible de una sola línea para el arranque."""
        values = self.backend_summary()
        return " | ".join(f"{key}={value}" for key, value in values.items())

    def validate_backends(self) -> list[str]:
        """
        Valida la combinación de feature flags.

        Devuelve una lista de errores; una lista vacía indica configuración
        válida. No lanza excepción para poder testearla de forma aislada.
        """
        errors: list[str] = []
        llm = self.effective_llm_provider

        if self.APP_ENV == Environments.FLOCI and llm == "bedrock" and not self.BEDROCK_LOCAL_STUB:
            errors.append(
                "APP_ENV=floci con LLM_PROVIDER=bedrock requiere "
                "BEDROCK_LOCAL_STUB=true (Floci solo emula Bedrock Runtime)."
            )

        if llm == "bedrock" and not self.LLM_BEDROCK_MODEL_ID:
            errors.append(
                "LLM_PROVIDER=bedrock requiere LLM_BEDROCK_MODEL_ID."
            )

        if self.VECTOR_BACKEND == VectorBackends.OPENSEARCH:
            if not self.OPENSEARCH_ENDPOINT and (
                self.APP_ENV == Environments.STAGING
                or not self.AWS_ENDPOINT_URL
            ):
                errors.append(
                    "VECTOR_BACKEND=opensearch requiere OPENSEARCH_ENDPOINT "
                    "o AWS_ENDPOINT_URL para resolverlo desde Floci."
                )
            if not self.OPENSEARCH_INDEX:
                errors.append(
                    "VECTOR_BACKEND=opensearch requiere OPENSEARCH_INDEX."
                )

        if self.WEB_SEARCH_BACKEND == WebSearchBackends.BEDROCK_KB and not self.BEDROCK_KB_ID:
            errors.append(
                "WEB_SEARCH_BACKEND=bedrock_kb requiere BEDROCK_KB_ID."
            )

        if self.CACHE_BACKEND == CacheBackends.ELASTICACHE:
            if (
                not self.ELASTICACHE_ENDPOINT
                and not self.ELASTICACHE_REPLICATION_GROUP
            ):
                errors.append(
                    "CACHE_BACKEND=elasticache requiere ELASTICACHE_ENDPOINT "
                    "o ELASTICACHE_REPLICATION_GROUP para resolverlo."
                )
        elif self.CACHE_BACKEND == CacheBackends.REDIS:
            if not self.REDIS_HOST:
                errors.append(
                    "CACHE_BACKEND=redis requiere REDIS_HOST."
                )

        if self.INVENTORY_BACKEND == InventoryBackends.DYNAMODB and not self.DYNAMODB_INVENTORY_TABLE:
            errors.append(
                "INVENTORY_BACKEND=dynamodb requiere DYNAMODB_INVENTORY_TABLE."
            )

        if self.DOCS_BACKEND == DocumentsBackends.S3 and not self.S3_DOCUMENTS_BUCKET:
            errors.append(
                "DOCS_BACKEND=s3 requiere S3_DOCUMENTS_BUCKET."
            )

        index_dim = self.index_dimension()
        embeddings_dim = self.embeddings_dimension()
        if (
            self.VECTOR_BACKEND == VectorBackends.OPENSEARCH
            and index_dim is not None
            and embeddings_dim is not None
            and index_dim != embeddings_dim
        ):
            errors.append(
                f"La dimensión del índice ({index_dim}) no coincide con la de "
                f"los embeddings ({embeddings_dim}). "
                f"Índice: {self.OPENSEARCH_INDEX}."
            )

        if self.APP_ENV == Environments.STAGING:
            if (
                self.EMBEDDINGS_PROVIDER == EmbeddingsProviders.BEDROCK
                and not self.EMBEDDINGS_BEDROCK_MODEL_ID
            ):
                errors.append(
                    "APP_ENV=staging con EMBEDDINGS_PROVIDER=bedrock requiere "
                    "EMBEDDINGS_BEDROCK_MODEL_ID."
                )
            if self.INVENTORY_BACKEND == InventoryBackends.DYNAMODB and not self.DYNAMODB_INVENTORY_TABLE:
                errors.append(
                    "APP_ENV=staging con INVENTORY_BACKEND=dynamodb requiere "
                    "DYNAMODB_INVENTORY_TABLE."
                )
            if self.DOCS_BACKEND == DocumentsBackends.S3 and not self.S3_DOCUMENTS_BUCKET:
                errors.append(
                    "APP_ENV=staging con DOCS_BACKEND=s3 requiere "
                    "S3_DOCUMENTS_BUCKET."
                )

        return errors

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


def validate_settings(config: Settings | None = None) -> Settings:
    """
    Valida la configuración de backends al arrancar.

    Raises:
        ConfigurationError: si la combinación de flags es inválida.

    Returns:
        La instancia validada, para encadenar en los entrypoints.
    """
    config = config or settings
    errors = config.validate_backends()
    if errors:
        raise ConfigurationError(
            "Configuración de backends inválida",
            details=" | ".join(errors),
        )
    return config
