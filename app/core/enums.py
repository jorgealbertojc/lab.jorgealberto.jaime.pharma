from enum import StrEnum

class Environments(StrEnum):
    DEVELOPMENT: str = "development"
    FLOCI: str = "floci"
    STAGING: str = "staging"
    PRODUCTION: str = "production"

class LogLevels(StrEnum):
    DEBUG: str = "DEBUG"
    INFO: str = "INFO"
    WARNING: str = "WARNING"
    ERROR: str = "ERROR"
    CRITICAL: str = "CRITICAL"

class IndexMetric(StrEnum):
    COSINE: str = "cosine"
    EUCLIDEAN: str = "euclidean"
    DOTPRODUCT: str = "dotproduct"

class LLMProviders(StrEnum):
    NVIDIA: str = "nvidia"
    OLLAMA: str = "ollama"
    BEDROCK: str = "bedrock"

class EmbeddingsProviders(StrEnum):
    OLLAMA: str = "ollama"
    BEDROCK: str = "bedrock"

class VectorBackends(StrEnum):
    CHROMA: str = "chroma"
    OPENSEARCH: str = "opensearch"

class InventoryBackends(StrEnum):
    GOOGLE_SHEETS: str = "google_sheets"
    DYNAMODB: str = "dynamodb"
    NONE: str = "none"

class DocumentsBackends(StrEnum):
    GOOGLE_DOCS: str = "google_docs"
    S3: str = "s3"
    NONE: str = "none"

class WebSearchBackends(StrEnum):
    DUCKDUCKGO: str = "duckduckgo"
    BEDROCK_KB: str = "bedrock_kb"
    NONE: str = "none"

class ComputeModes(StrEnum):
    LOCAL: str = "local"
    ECS: str = "ecs"

class ObservabilityBackends(StrEnum):
    LOCAL: str = "local"
    CLOUDWATCH: str = "cloudwatch"
