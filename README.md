# Pharma Agent

🤖 **Agente farmacéutico inteligente** con capacidades de RAG, búsqueda en inventario, sugerencias de venta adicional y memoria conversacional.

---

## 📦 Módulos completados

| Módulo | Descripción |
|--------|-------------|
| **Core** | Configuración centralizada (`pydantic-settings`), modelos de datos y jerarquía de excepciones personalizadas. |
| **RAG** | Indexación y recuperación en `Chroma` con embeddings de `Ollama` (similitud, MMR y umbral de relevancia). |
| **Inventory** | Cliente para Google Sheets, caché en Redis, modelos Pydantic y orquestador de actualizaciones. |
| **Memory** | Memoria conversacional en RAM y persistente (Redis) con límites de mensajes y tokens. |
| **Tools** | Herramientas de formateo, inventario, búsqueda documental y búsqueda en Internet. |
| **Ingesta** | Pipeline `S3 → SQS → worker` con reindexación y borrado idempotente. |
| **Agent** | Agente LangGraph con cascada de conocimiento: Vector DB → Documentos S3 → Internet. |
| **Entrypoints** | API REST con FastAPI y CLI interactivo. |

---

## 🚀 Instalación

```bash
# Clonar el repositorio
git clone https://gitlab.com/jorgealberto.jaime/pharma-agent.git
cd pharma-agent

# Crear entorno virtual e instalar dependencias
uv sync
```

---

## ⚙️ Configuración

Crea un archivo `.env` en la raíz del proyecto con las siguientes variables:

```env
# Modelo (NVIDIA NIM / Nemotron)
IA_MODEL_PROVIDER=nvidia
IA_MODEL_AGENT_NAME=nvidia/nemotron-3.5-lightning-30b-a3b
NVIDIA_API_KEY=tu_api_key_de_build.nvidia.com
IA_MODEL_TEMPERATURE=0.0
IA_MODEL_TIMEOUT=60
IA_MODEL_MAX_TOKENS=8192

# Embeddings (Ollama local)
IA_MODEL_HOST=http://localhost:11434
IA_MODEL_EMBEDDED_NAME=nomic-embed-text

# Chroma
CHROMA_HOST=localhost
CHROMA_PORT=8000
CHROMA_COLLECTION_NAME=pharma_docs

# Redis
REDIS_HOST=localhost
REDIS_PORT=6379
REDIS_DB_INDEX=0
REDIS_TTL_SECONDS=3600

# Google Sheets
GOOGLE_APPLICATION_CREDENTIALS=./credentials/google-sheets-key.json
SPREADSHEET_ID=1YdwowSe3lofJOV7mx1M6grMJEmWTAJ0kW1GfS239NBM
```

---

## 🐳 Servicios con Docker Compose

```bash
# Levantar todos los servicios
docker-compose up -d

# Verificar estado
docker-compose ps
```

Servicios incluidos:
- Ollama (servidor de modelos LLM y embeddings)
- Chroma (vector store local con persistencia)
- Redis (persistencia y caché)
- Webdis (API HTTP para Redis)
- `aws_floci` (emulador local de AWS para la migración)

### Floci (migración AWS)

El servicio `aws_floci` emula S3, DynamoDB, OpenSearch, ElastiCache, IAM,
Secrets Manager, SSM y otros servicios en `http://localhost:4566`.

```bash
# Levantar Floci y esperar healthcheck
./scripts/floci/up.sh

# Ver estado y recursos
./scripts/floci/status.sh

# Crear recursos base (bucket, tabla, dominio, caché, SSM)
./scripts/floci/bootstrap.sh

# Alternativa IaC para S3 + SQS (Fase 3)
cd terraform/envs/floci
terraform init
terraform validate
terraform plan
terraform apply
cd -

# Smoke test de S3 + SQS + DynamoDB
./scripts/floci/smoke.sh

# Subir los documentos locales a S3 (idempotente)
uv run python scripts/upload_documents.py

# Worker de ingesta: consume S3 -> SQS y reindexa
uv run python scripts/ingest_worker.py --once

# Reindexación completa desde S3
uv run python scripts/reindex_documents.py --clear

# Detener sin borrar datos
./scripts/floci/down.sh
```

La configuración local de la migración está en `.env.floci.example`. Terraform
gestiona el bucket S3 y la cola SQS con su notificación; `bootstrap.sh` crea el
resto de recursos (DynamoDB, OpenSearch, ElastiCache, SSM y secretos). Ver
`terraform/envs/floci/README.md` para importar recursos creados por el bootstrap.
Los documentos usan S3 por defecto; Chroma sigue siendo la base vectorial hasta
la Fase 5 y Google Sheets sigue activo hasta la Fase 4.

---

## 🔎 Cascada de conocimiento

El agente intenta responder cada pregunta en este orden:

1. **Vector DB (Chroma)**: busca en los documentos internos indexados y exige
   un umbral mínimo de relevancia y coincidencia léxica.
2. **Documentos S3**: busca por términos en los documentos del bucket
   configurado. Si el bucket no está disponible o no hay coincidencias,
   continúa.
3. **Internet**: busca en la web con DuckDuckGo, aceptando únicamente fuentes
   médicas y sanitarias confiables (agencias reguladoras, organismos de salud,
   revistas científicas, hospitales y enciclopedias médicas). Se descartan blogs,
   foros, redes sociales y páginas personales. Si hay conexión pero no resultados
   verificables, el LLM responde con conocimiento general y sin inventar citas.

Cuando la respuesta proviene de Internet, el prompt obliga a incluir una sección
**"Fuentes consultadas"** con el título y la URL exacta de cada fuente usada.
Solo se responde que **no hay información** cuando ninguna capa aporta contexto
**y además no hay acceso a Internet**.

Variables relevantes en `.env`:

```env
RAG_RELEVANCE_THRESHOLD=0.3
DOCS_BACKEND=s3
S3_DOCUMENTS_BUCKET=pharma-docs
S3_DOCUMENTS_PREFIX=
WEB_SEARCH_MAX_RESULTS=5
WEB_SEARCH_TIMEOUT=8
WEB_SEARCH_MEDICAL_ONLY=true
```

---

## 🧠 Uso del agente

### CLI interactivo

```bash
uv run python -m app.entrypoints.cli
```

### CLI con pregunta única

```bash
uv run python -m app.entrypoints.cli --question "¿Qué es el ibuprofeno?"
```

### API REST

```bash
# Iniciar el servidor FastAPI
uv run uvicorn app.entrypoints.api:app --host 0.0.0.0 --port 8000 --reload
```

**Endpoints disponibles:**
- `GET /health` → estado del servicio
- `POST /query` → consultar al agente

**Ejemplo de petición:**
```bash
curl -X POST http://localhost:8000/query \
  -H "Content-Type: application/json" \
  -d '{"question": "¿Cuál es la dosis de paracetamol?"}'
```

---

## 🧪 Tests

```bash
# Ejecutar todos los tests
uv run python -m pytest tests/ -v

# Tests unitarios
uv run python -m pytest tests/unit/ -v

# Tests de contrato de proveedores
uv run python -m pytest tests/contract/ -v

# Tests de integración
uv run python -m pytest tests/integration/ -v
```

---

## 📂 Estructura del proyecto

```
app/
├── agent/          # Agente conversacional con LangGraph
├── core/           # Configuración, feature flags y excepciones
├── entrypoints/    # API REST y CLI
├── inventory/      # Cliente Google Sheets, caché, modelos
├── memory/         # Memoria conversacional (RAM/Redis)
├── providers/      # Interfaces y adaptadores locales/AWS
├── rag/            # RAG: indexación, recuperación, embeddings
└── tools/          # Herramientas: formateo, búsquedas, upsell

scripts/floci/      # up, down, status, smoke, reset, bootstrap
scripts/upload_documents.py  # carga idempotente de documents/ a S3
```

---

## 🛠️ Tecnologías principales

- **LangChain**, **LangGraph** – Orquestación de agentes y RAG
- **Pydantic v2** – Validación y configuración
- **FastAPI** – API REST
- **Pinecone** – Índice vectorial local
- **Redis** – Caché y memoria persistente
- **Ollama** – Modelos LLM locales
- **Google Sheets API** – Inventario en tiempo real
- **pytest** – Tests unitarios e integración

---

## 📄 Licencia

Este proyecto es un laboratorio educativo. Todos los derechos reservados.

---

**Hecho con ❤️ para aprender y construir un agente farmacéutico útil.**
