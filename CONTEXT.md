# CONTEXT.md

> Memoria compartida del proyecto: estado actual, decisiones tomadas y
> arquitectura objetivo. Para reglas operativas de agentes y colaboradores,
> ver `AGENTS.md`. Para el plan detallado de migración, ver
> `AWS_MIGRATION_PLAN.md`.
>
> Última actualización: 2026-12-10.

---

## 1. Qué es este proyecto

`pharma-agent` es un asistente farmacéutico con IA que combina:

- **RAG** sobre documentos internos de farmacia.
- **Inventario** de productos.
- **Sugerencias de venta adicional** (upsell).
- **Memoria conversacional**.
- **Cascada de conocimiento** para responder aunque falte una fuente.
- **CLI** y **API REST**.

El objetivo de la migración es llevar la infraestructura a AWS con estándares de
producción, manteniendo los costes controlados y validando todo primero en
local con **Floci**.

---

## 2. Estado actual del repositorio

- Rama actual de trabajo: `feature/aws-migration`.
- Existe un commit local de `master` `5ad45ef feat(agent): migrate RAG to Chroma
  and add knowledge cascade`, **no pusheado** al remoto.
- `master` debe considerarse estable; la migración AWS se hace en
  `feature/aws-migration`.
- Floci (`aws_floci`), Ollama y Chroma están levantados y sanos.
- Última ejecución conocida de tests: **159 passed** (`tests/unit` +
  `tests/contract`), **80 passed, 1 skipped** de integración (Chroma/Ollama y
  Floci) y **8 passed** de integración de la Fase 5 contra Floci.
- `documents/libro_farmacia_utf8.txt` está en `s3://pharma-docs/corpus/` y
  reindexado en OpenSearch (`pharma_docs_nomic_768`, alias `pharma_docs`),
  **94 fragmentos**.
- `.env` existe en local con la `NVIDIA_API_KEY` real y está gitignoreado.
- Pinecone y Webdis se retiraron del compose, las dependencias y el código.
  Las dependencias reales están en `pyproject.toml` y `uv.lock`.
- `docker-compose.yml` incluye el servicio **`aws_floci`** con healthcheck,
  volumen persistente `aws_floci_data` y el puerto `4566`. OpenSearch y
  ElastiCache se publican dinámicamente: no se mapean los rangos completos
  porque Floci no encontraría puertos libres. Verificado con un smoke de S3 y
  DynamoDB.
- `scripts/floci/` contiene `up`, `down`, `status`, `smoke`, `reset` y
  `bootstrap`; el smoke crea y elimina recursos temporales de S3, SQS,
  DynamoDB y comprueba ElastiCache. `bootstrap.sh` crea de forma idempotente
  bucket S3 versionado, cola SQS con DLQ y notificación S3, tabla DynamoDB,
  dominio OpenSearch, replication group ElastiCache, parámetros SSM y un
  secreto placeholder.
- `terraform/envs/floci/` gestiona con IaC el bucket S3 (versionado, cifrado y
  lifecycle), la cola SQS con DLQ, la política, la notificación `S3 → SQS`, la
  tabla DynamoDB de inventario con sus GSIs, el dominio OpenSearch y el
  replication group de ElastiCache. `terraform fmt/validate/plan` pasan y el
  plan converge sin cambios.
- `DynamoDBInventoryRepository` usa PK `codigo` + SK `lote` y GSIs
  `producto-index`/`categoria-index`. `scripts/load_inventory.py` carga CSV
  idempotente; `data/inventory_sample_synthetic.csv` tiene 12 productos y dos
  lotes del mismo código.
- `app/providers/opensearch_vector.py` implementa `OpenSearchVectorStore`,
  `OpenSearchDocumentIndexer` y el mapping k-NN con alias `pharma_docs`. El
  endpoint se resuelve desde Floci si `OPENSEARCH_ENDPOINT` está vacío. El
  corpus real está reindexado con 94 fragmentos y `VECTOR_BACKEND=opensearch`
  es el valor por defecto.
- Recursos Floci verificados: bucket `pharma-docs`, colas
  `pharma-docs-events` y `pharma-docs-events-dlq`, tabla `pharma-inventory`,
  dominio OpenSearch `pharma-docs` y replication group `pharma-cache`.
- `app/providers/s3_documents.py` implementa `S3DocumentRepository` (listar,
  leer, subir con SHA-256, borrar y buscar por términos). `DOCS_BACKEND=s3`
  es ahora el valor por defecto.
- `app/ingestion/` implementa `S3 → SQS → worker`: parsea eventos S3,
  reindexa altas y elimina fragmentos en bajas. La DLQ recibe los mensajes que
  fallan 5 veces.
- `app/rag/google_docs.py` y su adaptador se eliminaron. La cascada usa el
  repositorio S3 como segunda capa.
- `scripts/upload_documents.py` migra `documents/` a S3 de forma idempotente,
  comparando el SHA-256 de los metadatos.
- `scripts/ingest_worker.py` procesa la cola y `scripts/reindex_documents.py`
  reconstruye el índice desde S3.
- `documents/libro_farmacia_utf8.txt` está subido a
  `s3://pharma-docs/corpus/` en Floci.
- `.env.floci.example` documenta los flags locales. `.env.floci` está
  gitignoreado.
- `app/core/config.py` incorpora las feature flags. Los valores por defecto
  apuntan a Floci y usan OpenSearch, S3, DynamoDB y DuckDuckGo.
  `validate_settings()` falla rápido si la combinación es inválida.
- `app/providers/` define las interfaces (`interfaces.py`), los adaptadores
  locales (`local.py`), el adaptador S3 (`s3_documents.py`) y la fábrica por
  flags (`factory.py`). El resto de backends AWS lanzan `ConfigurationError`
  hasta que se implementen en su fase.
- `AWS_MIGRATION_PLAN.md` creado con el plan y las decisiones cerradas.

---

## 3. Stack actual

| Componente | Tecnología actual | Estado |
|---|---|---|
| Lenguaje | Python 3.12 | Activo |
| Paquetes | `uv` + `pyproject.toml` + `uv.lock` | Activo |
| Agente | LangGraph | Activo |
| LLM principal | NVIDIA Nemotron vía `langchain-nvidia-ai-endpoints` | Activo |
| LLM fallback | Ollama local | Activo |
| LLM Bedrock | `ChatBedrockConverse` (staging y stub de Floci) | Activo |
| Embeddings | Ollama `nomic-embed-text` (768 dims) | Activo |
| Vector DB | OpenSearch (`opensearch-py`, k-NN) | Activo; Chroma como rollback |
| Caché inventario | ElastiCache for Valkey (`redis-py`) | Activo en Floci |
| Memoria persistente | ElastiCache for Valkey | Activo en Floci |
| Puente HTTP Redis | Webdis | Eliminado |
| Inventario | DynamoDB (`boto3`) | Activo |
| Documentos | S3 (`boto3`) con pipeline SQS | Activo |
| Búsqueda web | DuckDuckGo (`ddgs`) + filtro de dominios | Activo (KB en staging) |
| API | FastAPI + Uvicorn | Activo |
| CLI | Python + Rich | Activo |
| Contenedores | Docker Compose | Activo |
| Tests | pytest | Activo |

### Configuración relevante del LLM

- Modelo: `nvidia/nemotron-3.5-lightning-30b-a3b`.
- `IA_MODEL_TIMEOUT=60`.
- `IA_MODEL_MAX_TOKENS=8192`.
- Nemotron es un modelo de razonamiento: un límite bajo de tokens produce
  respuestas vacías con `finish_reason=length`.
- Si `NVIDIA_API_KEY` falta, se usa Ollama como fallback.
- Con `LLM_PROVIDER=bedrock` se usa `ChatBedrockConverse`. En Floci el runtime
  devuelve un stub; `BEDROCK_STUB_FALLBACK=true` detecta ese texto y responde
  con Ollama. En staging el fallback no se activa porque la respuesta es real.

---

## 4. Comportamiento del agente

### 4.1. Cascada de conocimiento

```
Vector DB (OpenSearch) → Documentos S3 → Internet
```

1. **Vector DB**: busca documentos internos y exige un umbral mínimo de
   relevancia y coincidencia léxica.
2. **Documentos S3**: busca por términos en el bucket configurado. Si no hay
   conexión o coincidencias, se omite sin romper.
3. **Internet**: en local busca con DuckDuckGo y filtra dominios médicos
   confiables; en staging usa Bedrock Knowledge Bases (`Retrieve`) con el
   mismo contrato de contexto y citas. Si la KB falla, la capa degrada.

### 4.2. Reglas de respuesta

- El agente **nunca se queda bloqueado** por una fuente caída: degrada y sigue.
- Solo responde "no hay información" cuando ninguna capa aporta contexto **y**
  no hay acceso a Internet.
- Las respuestas de Internet deben incluir **"Fuentes consultadas"** con título
  y URL exacta.
- Se rechazan blogs, foros, redes sociales y páginas personales.
- El grafo se ejecuta **una sola vez** (sin bucle condicional) para evitar
  reintentos infinitos.
- El CLI imprime la respuesta **una sola vez**.

---

## 5. Decisiones tomadas

### 5.1. Migración de RAG (completada)

- Pinecone se reemplazó por **Chroma** local con volumen persistente y se
  eliminaron su servicio, sus dependencias y sus tests residuales.
- Se añadió `langchain-chroma`.
- Se añadió un servicio Chroma en `docker-compose.yml`.
- Se indexó el libro de farmacia en la colección `pharma_docs`.
- En la Fase 5 el backend por defecto pasó a **OpenSearch** (`pharma_docs_nomic_768`,
  alias `pharma_docs`) con embeddings de Ollama. Chroma se mantiene como
  rollback temporal con `VECTOR_BACKEND=chroma`.

### 5.2. Migración a AWS (planificada)

| Tema | Decisión |
|---|---|
| Vector DB | **OpenSearch Service** |
| LLM | **Amazon Bedrock con Llama** |
| Documentos | **S3** como fuente única; **Google Docs se elimina** |
| Inventario | **DynamoDB** |
| Búsqueda web | **Bedrock Knowledge Bases** |
| IaC | **Terraform** |
| Alcance inicial | **Solo staging** |
| Emulador local | **Floci** |

### 5.3. Estrategia Floci-first

- Todo el desarrollo se hace contra Floci (`http://localhost:4566`).
- No se va a AWS real hasta que el agente funcione completo en local.
- Lo que Floci no emula (Bedrock Llama real, embeddings Bedrock reales, Bedrock
  KB, Bedrock Agents, IAM estricto) se implementa detrás de banderas y con tests
  de contrato.
- Floci sí emula `bedrock-runtime`, pero devuelve un stub; el adaptador lo
  detecta y cae a Ollama para no usar texto dummy como respuesta.
- En local se usan NVIDIA/Ollama y DuckDuckGo como equivalentes funcionales.
- En staging se encienden los proveedores reales.

### 5.4. Estrategia de embeddings e índices

- Local: Ollama `nomic-embed-text`, 768 dimensiones.
- Staging: Bedrock Titan Embeddings V2, 1024 dimensiones.
- El nombre del índice incluye modelo y dimensión:
  - `pharma_docs_nomic_768`
  - `pharma_docs_titan_1024`
- Se usa el alias `pharma_docs` para cambiar de índice sin downtime.
- Cambiar de embeddings obliga a reindexar; nunca mezclar dimensiones.

### 5.5. Estrategia del LLM y Bedrock

- Local: NVIDIA NIM con Ollama como fallback.
- `LLM_PROVIDER=bedrock` usa `ChatBedrockConverse` y `LLM_BEDROCK_MODEL_ID`.
- Floci emula `bedrock-runtime` con una respuesta fija. Con
  `BEDROCK_LOCAL_STUB=true` se permite el adaptador y con
  `BEDROCK_STUB_FALLBACK=true` (por defecto) se detecta el stub y se delega en
  Ollama. Si Bedrock no responde en Floci, también se degrada a Ollama.
- Floci **no** emula Bedrock Agents clásico (`bedrock-agent` devuelve
  `UnknownOperationException`); AgentCore es otra API y no se usa como LLM.
- Staging: Bedrock Llama real con IAM; el fallback no se activa.

### 5.6. Estrategia de búsqueda web y KB

- Local: DuckDuckGo con filtro de dominios médicos confiables.
- Staging: `BedrockKnowledgeBaseSearch` sobre `bedrock-agent-runtime Retrieve`.
- Floci no emula KB (`UnknownOperationException`): el adaptador devuelve vacío
  y la cascada degrada; por eso en local se mantiene `WEB_SEARCH_BACKEND=duckduckgo`.
- Se exige citar solo fuentes presentes en el contexto recuperado.

### 5.7. Estrategia de ramas

- `master`: estable, sin cambios de migración.
- `feature/aws-migration`: rama principal de la migración.
- Subramas por fase:
  - `feature/floci-bootstrap`
  - `feature/aws-storage`
  - `feature/aws-inventory`
  - `feature/aws-search`
  - `feature/aws-cache`
  - `feature/aws-llm`
  - `feature/aws-websearch`
  - `feature/aws-compute`
- El merge a `master` se hace solo después del cutover.

### 5.7. Estrategia de pruebas

- **Unitarios**: sin red ni Docker.
- **Contrato**: cada adaptador cumple su interfaz.
- **Integración**: S3, DynamoDB, OpenSearch y ElastiCache reales en Floci.
- **Terraform**: `fmt`, `validate`, `plan`, `tflint`, `checkov`.
- **Staging**: smoke de Bedrock, KB y e2e.

---

## 6. Arquitectura objetivo en AWS

### 6.1. Flujo

```
Usuario → CLI / API
          ↓
   ECS Fargate + ALB
          ↓
   Agente LangGraph
     ├── S3 (documentos, fuente única)
     ├── DynamoDB (inventario)
     ├── OpenSearch (corpus interno, k-NN)
     ├── ElastiCache Valkey (caché + memoria)
     ├── Bedrock Llama (LLM)
     └── Bedrock KB (conocimiento externo curado)
```

### 6.2. Responsabilidades

- **S3**: documentos canónicos, CSV de inventario y artefactos de ingesta.
- **DynamoDB**: inventario; PK `codigo` + SK `lote` y GSIs por
  `producto`/`categoria`.
- **OpenSearch**: corpus interno del agente. Búsqueda vectorial con metadatos.
- **ElastiCache**: caché de inventario y memoria conversacional.
- **Bedrock Llama**: generación de respuestas.
- **Bedrock KB**: conocimiento externo curado con citas. KB tiene su propio
  almacén vectorial gestionado; es independiente de OpenSearch.
- **Secrets Manager / SSM**: configuración y secretos.
- **CloudWatch / X-Ray**: observabilidad.
- **Terraform**: única IaC.

### 6.3. Pipeline de documentos

```
S3 → SQS → worker de ingesta (ECS) → extracción → chunking
   → embeddings → OpenSearch
```

- El worker es idempotente.
- Actualizaciones y borrados deben reindexar.
- En local el worker corre contra Floci.

### 6.4. Búsqueda externa

- Corpus curado de dominios médicos (FDA, EMA, AEMPS, WHO, MedlinePlus, NIH,
  etc.) y documentos internos autorizados.
- Bedrock KB gestiona ingesta y recuperación.
- Las respuestas deben citar fuente.
- En local se mantiene DuckDuckGo con el filtro actual.

---

## 7. Entornos

### 7.1. Local / Floci

| Variable | Valor |
|---|---|
| `APP_ENV` | `floci` |
| `AWS_ENDPOINT_URL` | `http://localhost:4566` |
| `AWS_DEFAULT_REGION` | `us-east-1` |
| Credenciales | `test` / `test` |
| `COMPUTE_MODE` | `local` |
| `LLM_PROVIDER` | `nvidia` u `ollama` (o `bedrock` con stub + fallback) |
| `BEDROCK_STUB_FALLBACK` | `true` |
| `EMBEDDINGS_PROVIDER` | `ollama` |
| `VECTOR_BACKEND` | `opensearch` |
| `INVENTORY_BACKEND` | `dynamodb` |
| `DOCS_BACKEND` | `s3` |
| `WEB_SEARCH_BACKEND` | `duckduckgo` |
| `BEDROCK_KB_SCORE_THRESHOLD` | `0.3` |
| `IAM_ENFORCEMENT` | `false` |

- La app se ejecuta preferentemente en el host para que los endpoints dinámicos
  de OpenSearch (`localhost:94xx`) y ElastiCache (`localhost:64xx`) resuelvan.
- Floci requiere el socket de Docker para OpenSearch, ElastiCache, ECS y Lambda.
- Persistencia de Floci en el volumen Docker `aws_floci_data`.
- Rangos de puertos sugeridos:
  - `4566`: API AWS.
  - `6479–6499`: proxy ElastiCache (con Redis local desactivado por defecto).
  - `9400–9499`: OpenSearch real.

### 7.2. Staging AWS

| Variable | Valor |
|---|---|
| `APP_ENV` | `staging` |
| `AWS_ENDPOINT_URL` | vacío |
| `COMPUTE_MODE` | `ecs` |
| `LLM_PROVIDER` | `bedrock` |
| `BEDROCK_STUB_FALLBACK` | `false` |
| `EMBEDDINGS_PROVIDER` | `bedrock` |
| `VECTOR_BACKEND` | `opensearch` |
| `INVENTORY_BACKEND` | `dynamodb` |
| `DOCS_BACKEND` | `s3` |
| `WEB_SEARCH_BACKEND` | `bedrock_kb` |
| `BEDROCK_KB_ID` | ID real de KB |
| `IAM_ENFORCEMENT` | `true` |

- Terraform con backend S3 + bloqueo DynamoDB.
- Recursos exclusivos de staging (WAF, Bedrock KB, presupuestos) protegidos con
  `count`/workspace.
- No se aprovisiona hasta cumplir el DoD de Floci.

### 7.3. Producción

- Fuera del alcance inicial.
- Se planifica después de validar staging.

---

## 8. Floci: capacidades y límites

### Funciona de verdad

- S3, DynamoDB.
- **OpenSearch** (contenedor real).
- **ElastiCache/Valkey** (contenedor real).
- IAM/STS, KMS, Secrets Manager, SSM.
- CloudWatch Logs/Metrics.
- SQS, SNS, EventBridge.
- ECR, ECS (contenedor real), ELB v2 (forma de API).
- Terraform.
- Lambda y Step Functions.

### Parcial o limitado

- **IAM**: enforcement opcional; no replica todos los matices de AWS.
- **CloudWatch alarms**: cobertura básica.
- **ELB v2**: API, no tráfico real de ALB.
- **ECS**: red distinta a AWS; no valida ALB/VPC reales.
- **Bedrock control plane**: catálogo simulado.
- **Bedrock Runtime**: respuestas dummy; el adaptador detecta el stub y cae a
  Ollama en local.
- **Bedrock Knowledge Bases**: no emulada.

### Reglas derivadas

- No validar calidad de Llama en local.
- No implementar KB como si existiera en Floci.
- Usar modo real de OpenSearch/ElastiCache para el pipeline RAG.
- Los tests de IAM real se hacen en staging.

---

## 9. Riesgos conocidos

| Riesgo | Mitigación |
|---|---|
| Bedrock Runtime dummy en Floci | Detección del stub + fallback a Ollama; evaluar Llama en staging |
| KB no emulada | Fallback DuckDuckGo + contrato |
| Dimensión de embeddings distinta | Índices versionados + alias + reindexación |
| IAM parcial en Floci | Validación estática + smoke staging |
| OpenSearch/ElastiCache pesados en Docker | Modo mock en CI rápido; real en nightly |
| Endpoints dinámicos y red | App en host en dev; `FLOCI_HOSTNAME` si se containeriza |
| ElastiCache pierde keyspace al reiniciar | Aceptado; reconexión y recarga |
| ECS/ALB local distinto de AWS | Validar solo en staging |
| Coste de Bedrock/KB/OpenSearch | Solo staging, presupuestos, apagar cuando no se use |

---

## 10. Archivos clave

| Archivo | Propósito |
|---|---|
| `AGENTS.md` | Reglas operativas para agentes y colaboradores |
| `CONTEXT.md` | Este documento: estado y decisiones |
| `AWS_MIGRATION_PLAN.md` | Plan detallado de migración a AWS |
| `app/agent/nodes.py` | Cascada, prompts, selección de LLM |
| `app/agent/executor.py` | Grafo y ejecución de una pasada |
| `app/agent/state.py` | Estado del agente |
| `app/rag/retriever.py` | Retriever y relevancia |
| `app/rag/indexer.py` | Indexación de documentos |
| `app/rag/embeddings.py` | Embeddings Ollama |
| `app/providers/s3_documents.py` | Repositorio documental S3 |
| `app/ingestion/` | Eventos S3, worker y reindexación incremental |
| `terraform/envs/floci/` | IaC de S3, SQS, DynamoDB, OpenSearch y ElastiCache |
| `app/tools/web_search.py` | Búsqueda web DuckDuckGo y filtro de dominios |
| `app/providers/bedrock_kb.py` | Búsqueda externa con Bedrock Knowledge Bases |
| `app/providers/dynamodb_inventory.py` | Repositorio de inventario DynamoDB |
| `app/providers/bedrock_llm.py` | LLM Bedrock con fallback al stub de Floci |
| `app/providers/elasticache.py` | Resolución de endpoint y cliente de caché |
| `app/inventory/cache.py` | Caché de inventario (ElastiCache) |
| `app/memory/persistent.py` | Memoria conversacional (ElastiCache) |
| `app/core/config.py` | Configuración |
| `app/entrypoints/cli.py` | CLI |
| `app/entrypoints/api.py` | API |
| `docker-compose.yml` | Servicios locales actuales |
| `.env.example` | Variables de entorno de referencia |

---

## 11. Decisiones pendientes

1. **Variante de Llama**: elegir por evaluación entre las disponibles en
   Bedrock (8B vs 70B, versión 3.x/4.x).
2. **Región de staging**: definir por disponibilidad de Llama, Bedrock KB y
   OpenSearch.
3. **Modelo de embeddings**: Titan V2 vs Cohere Embed. Recomendado Titan V2.
4. **Tamaño de OpenSearch en staging**: 1 nodo para staging; réplicas antes de
   producción.
5. **Fuentes exactas de la KB**: lista blanca inicial de dominios y documentos
   internos.
6. **Ejecución local de la app**: host (recomendado) o contenedor con
   `FLOCI_HOSTNAME`.
7. **Fecha y alcance de producción**: posterior a staging.

---

## 12. Glosario

- **Floci**: emulador local de AWS en `http://localhost:4566`. Alternativa a
  LocalStack, sin token ni cuenta.
- **KB**: Bedrock Knowledge Base.
- **RAG**: Retrieval-Augmented Generation.
- **DoD Floci**: criterios que deben cumplirse antes de ir a AWS
  (`AWS_MIGRATION_PLAN.md`, sección 12).
- **Staging**: entorno AWS real de validación, único alcance inicial.
- **Feature flag**: variable de entorno que enciende/apaga un proveedor.
- **Contrato**: suite de tests que garantiza que un adaptador cumple su
  interfaz.
