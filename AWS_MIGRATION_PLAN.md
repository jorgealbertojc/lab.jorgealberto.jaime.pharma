# Plan de migración a AWS — Pharma Agent (Floci-first)

> Documento de planificación. La implementación se hará en una rama distinta
> (`feature/aws-migration`) para no romper `master`.
>
> **Regla principal:** todo se desarrolla y valida primero contra **Floci**
> (`http://localhost:4566`). No se toca AWS real hasta que el agente funcione
> de punta a punta con Floci. Lo que Floci no pueda emular se implementa
> detrás de una bandera, apagada en local y encendida en staging, con tests
> que validen el contrato antes de la integración real.
>
> El alcance inicial es **solo staging**. Producción queda para una fase
> posterior, ya con staging validado.

---

## 0. Resumen rápido

1. **Floci primero**: S3, DynamoDB, OpenSearch, ElastiCache, IAM, KMS, Secrets
   Manager, SSM, CloudWatch, ECR/ECS y Terraform se prueban localmente.
2. **Bedrock Llama y Bedrock Knowledge Bases no se emulan de verdad** en Floci
   (`Bedrock Runtime` devuelve respuestas dummy y KB no está disponible). Se
   implementan con adaptador y bandera `LLM_PROVIDER` / `WEB_SEARCH_BACKEND`.
3. En local el agente usa **NVIDIA/Ollama** para el LLM y **DuckDuckGo** para
   búsqueda web; en staging se encienden **Bedrock Llama** y **Bedrock KB**.
4. **OpenSearch** y **ElastiCache** sí corren con Docker real dentro de Floci,
   así que la capa RAG y la caché/memoria se prueban de verdad en local.
5. **S3** pasa a ser la fuente única de documentos; **Google Docs se elimina**.
6. **DynamoDB** reemplaza Google Sheets como inventario.
7. **Terraform** es la única IaC, con módulos reutilizados por `floci` y
   `staging`, y con recursos de staging protegidos por `count`/workspace.
8. Nada se fusiona a `master` hasta completar la validación en staging.

---

## 1. Decisiones cerradas

| # | Tema | Decisión |
|---|---|---|
| 1 | Vector DB | **Amazon OpenSearch Service** |
| 2 | LLM | **Amazon Bedrock con Llama** (variante a elegir por evaluación) |
| 3 | Google Docs | **Se elimina**; **S3** es la fuente centralizada de la verdad |
| 4 | Inventario | **DynamoDB** |
| 5 | Búsqueda web | **Bedrock Knowledge Bases** (con corpus curado) |
| 6 | IaC | **Terraform** |
| 7 | Alcance inicial | **Solo staging** |

### Implicaciones

- OpenSearch se usa para el corpus interno del agente.
- Bedrock KB se usa para conocimiento externo curado. KB tiene su propio
  almacén vectorial gestionado; es independiente del dominio OpenSearch del
  agente y no se mezclan responsabilidades.
- Bedrock KB y Llama quedan detrás de flags para poder desarrollar sin AWS.
- Google Sheets, Google Docs, Webdis y Pinecone desaparecen del stack.
- Terraform tendrá dos entornos: `floci` y `staging`. `prod` se añadirá después.

---

## 2. Principios rectores

1. **Floci-first.** Todo servicio que Floci emule se integra y se prueba contra
   Floci antes de escribir código específico de AWS.
2. **Staging-only.** No se aprovisiona nada en AWS hasta cumplir el Definition
   of Done de Floci (sección 12).
3. **Flags para lo no emulable.** Bedrock Llama, Bedrock KB e IAM estricto se
   activan con variables de entorno; en local quedan apagados y se usan
   alternativas locales.
4. **Contratos antes que integración.** Cada proveedor implementa una interfaz
   (`LLMProvider`, `EmbeddingsProvider`, `VectorStore`, `InventoryRepository`,
   `DocumentRepository`, `WebSearchProvider`) y pasa una suite de tests de
   contrato. Si el proveedor real no está disponible, se prueba con un fake o
   con respuestas grabadas.
5. **`master` intacta.** Todo el trabajo vive en `feature/aws-migration` y sus
   subramas. El merge se hace solo al final.
6. **Reversibilidad.** Cada fase deja una bandera para volver al proveedor
   anterior (Chroma, Redis local, NVIDIA, DuckDuckGo).
7. **Paquetes con `uv`.** Nunca `pip` directo.

---

## 3. Mapa actual → AWS

| Componente actual | Sustituto AWS | Se elimina | Emulable en Floci |
|---|---|---|---|
| FastAPI + CLI local | **ECS Fargate + ALB + ECR** | No, se contenedoriza | ECS/ECR/ELB sí; ALB real no |
| NVIDIA Nemotron / Ollama | **Bedrock Llama** | Sí, con fallback por flag | No (Runtime dummy) |
| Embeddings `nomic-embed-text` | **Bedrock Titan Embeddings V2** | Sí, con fallback | No (Runtime dummy) |
| Chroma | **OpenSearch Service** | Sí | **Sí, Docker real** |
| Redis local | **ElastiCache for Valkey** | Sí | **Sí, Docker real** |
| Webdis | — | **Eliminado** | — |
| Google Sheets | **DynamoDB** | Sí | **Sí** |
| Google Docs | **S3** | **Sí** | **Sí** |
| DuckDuckGo | **Bedrock Knowledge Bases** | Sí, con fallback | No (KB no emulada) |
| Variables/credenciales | **Secrets Manager + SSM** | Nuevo | **Sí** |
| Logs/métricas | **CloudWatch + X-Ray/OTel** | Nuevo | Sí (parcial) |
| Docker Compose | **Terraform + ECS** | Sí | Terraform sí |
| Pinecone (servicio residual) | — | **Eliminado** | — |

---

## 4. Justificación por servicio

### 4.1. Cómputo: ECS Fargate + ALB + ECR

El agente mantiene sesiones, LangGraph, dependencias pesadas y llamadas a
modelos. Lambda añadiría cold starts, límites de ejecución y complejidad de
VPC. Fargate permite reutilizar el contenedor actual con cambios mínimos.

- **ECR**: imágenes.
- **ECS Fargate**: ejecución sin gestionar servidores.
- **ALB**: TLS, health checks y balanceo.
- **CloudWatch**: logs y métricas.

En local la app corre en el host (`COMPUTE_MODE=local`) para simplificar la
red; ECS/ALB se valida en staging.

### 4.2. LLM: Amazon Bedrock con Llama

- Elimina la `NVIDIA_API_KEY` y usa IAM.
- Permite VPC endpoints, auditoría y control de acceso.
- LangChain usa `ChatBedrockConverse`, lo que evita reescribir el agente.
- El modelo concreto se parametriza con `LLM_BEDROCK_MODEL_ID`; se elige por
  calidad/coste/latencia con una evaluación comparativa en staging.

En Floci, `Bedrock Runtime` responde con un stub identificable. Por eso el LLM
local sigue siendo NVIDIA u Ollama; con `LLM_PROVIDER=bedrock` y
`BEDROCK_LOCAL_STUB=true` se ejercita el adaptador y, si
`BEDROCK_STUB_FALLBACK=true`, la respuesta stub se sustituye por Ollama. En
staging, Bedrock devuelve inferencia real y el fallback no se activa.

### 4.3. Embeddings: Bedrock Titan Embeddings V2

- Elimina Ollama/GPU del camino de producción.
- Requiere reindexar porque cambia la dimensión.
- En local se mantiene Ollama (`nomic-embed-text`, 768 dimensiones) y en
  staging se usa Titan V2 (1024 dimensiones).

**Estrategia de índices:** el nombre del índice incluye modelo y dimensión, por
ejemplo `pharma_docs_nomic_768` y `pharma_docs_titan_1024`, con un alias
`pharma_docs` que apunta al activo. Así se puede indexar en paralelo y cambiar
el alias sin downtime.

### 4.4. Vector DB: OpenSearch Service

- Búsqueda k-NN madura y escalable.
- Filtros por metadatos (categoría, fuente, fecha, dominio).
- Búsqueda híbrida (texto + vector) si se necesita.
- Cliente oficial `opensearch-py` para controlar mapping, alias, filtros y
  relevancia 0-1 (`cosinesimil`).

En Floci, OpenSearch corre como contenedor real (`opensearchproject/opensearch`)
expuesto en el rango `9400–9499`. Es la pieza clave para probar el RAG local
sin Chroma.

### 4.5. Caché y memoria: ElastiCache for Valkey

La app ya usa `redis-py` para:

- caché de inventario (`InventoryCache`),
- memoria conversacional (`PersistentMemory`).

ElastiCache mantiene compatibilidad y elimina Webdis. En Floci, ElastiCache
levanta un Valkey real y expone un proxy TCP en el rango `6379–6399` (se
recomienda moverlo a `6479–6499` para no chocar con el Redis local durante la
transición).

### 4.6. Inventario: DynamoDB

- Fuente de verdad del inventario.
- PK por código de producto y GSIs por nombre/categoría.
- Ingesta desde CSV/Excel en S3.
- Consultas rápidas y bajo mantenimiento.
- En Floci, DynamoDB es in-process y soporta GSI, Query, Scan, TTL y batch.

### 4.7. Documentos: S3 como fuente única

Google Docs se elimina: permisos frágiles, cambios fuera de control y
dependencia de Workspace. S3 aporta versionado, cifrado, auditoría y lifecycle.

Pipeline propuesto:

```
S3 → SQS → worker de ingesta (ECS) → extracción → chunking
   → embeddings → OpenSearch
```

En local, el worker corre como proceso/contenedor normal contra Floci. S3
notifications y SQS se emulan, así que el pipeline completo se puede probar.

### 4.8. Búsqueda web: Bedrock Knowledge Bases

- Sustituye DuckDuckGo por un corpus curado y gobernado.
- Fuentes: dominios médicos de confianza (FDA, EMA, AEMPS, WHO, MedlinePlus,
  NIH, etc.) y documentos internos autorizados.
- KB gestiona ingesta, chunking, embeddings y recuperación.
- Las respuestas deben seguir citando la fuente.

En local, KB no existe. Se usa DuckDuckGo con el filtro de dominios actual y el
adaptador KB se prueba con contrato/fake. En staging se enciende
`WEB_SEARCH_BACKEND=bedrock_kb`.

### 4.9. Seguridad y operación

- **Secrets Manager** para credenciales.
- **SSM Parameter Store** para configuración no secreta.
- **IAM** de mínimo privilegio.
- **CloudWatch** para logs, métricas y alarmas.
- **WAF** en el ALB (staging).
- **AWS Budgets** con alarmas de coste.

---

## 5. Floci: cobertura real y límites

| Servicio | Soporte local | Cómo se usa | Impacto |
|---|---|---|---|
| S3 | Completo (in-process) | Documentos, CSV, artefactos | Se prueba de verdad |
| DynamoDB | Completo (in-process) | Inventario | Se prueba de verdad |
| OpenSearch | **Docker real** | Corpus RAG | Se prueba de verdad |
| ElastiCache | **Docker real** | Caché y memoria | Se prueba de verdad |
| IAM / STS | In-process, enforcement opcional | Roles y políticas | Parcial; validar en staging |
| KMS | In-process | Cifrado local | Se prueba |
| Secrets Manager / SSM | In-process | Configuración | Se prueba |
| CloudWatch Logs/Metrics | In-process | Observabilidad | Se prueba; alarmas básicas |
| SQS / SNS / EventBridge | In-process | Pipeline de ingesta | Se prueba |
| ECR | Registro real | Imágenes | Se prueba |
| ECS | **Docker real** | Contenedores | Parcial; red distinta a AWS |
| ELB v2 | In-process | ALB | Solo forma de API, no tráfico real |
| Terraform | Compatible | IaC | `validate`/`plan`/`apply` local |
| Bedrock (control plane) | Catálogo simulado | Modelos/guardrails | Solo metadata |
| **Bedrock Runtime** | **Stub dummy** | Llama/embeddings | No sirve para calidad real |
| **Bedrock Knowledge Bases** | **No emulado** | Búsqueda web | Requiere flag/fake |
| Lambda | Docker real | Alternativa de ingesta | Se puede probar |
| Step Functions | In-process | Orquestación | Se puede probar |

### Reglas derivadas

- El agente **nunca** debe depender de que Bedrock Runtime devuelva texto real
  en local. Si `LLM_PROVIDER=bedrock` y el endpoint es Floci, se debe detectar
  y avisar (o caer a NVIDIA/Ollama).
- Los tests de integración usan **modo real** de OpenSearch y ElastiCache, no
  el modo mock, porque el modo mock no sirve datos.
- Los tests de CI que no necesiten datos reales pueden usar
  `FLOCI_SERVICES_OPENSEARCH_MOCK=true` para ser rápidos, pero el pipeline de
  RAG debe tener al menos un test con OpenSearch real.
- La app se ejecuta en el host durante el desarrollo local para que los
  endpoints dinámicos de OpenSearch (`localhost:94xx`) y ElastiCache
  (`localhost:64xx`) resuelvan sin líos de red entre contenedores.
- Si la app se containeriza, usar `FLOCI_HOSTNAME` y la red de Compose, o el
  alias `localhost.floci.io`, y exponer los rangos de puertos.

---

## 6. Feature flags

| Variable | Floci / dev | AWS staging | Default seguro | Controla |
|---|---|---|---|---|
| `APP_ENV` | `floci` | `staging` | `floci` | Validaciones y logs |
| `AWS_ENDPOINT_URL` | `http://localhost:4566` | vacío | vacío | Endpoint de los SDK |
| `COMPUTE_MODE` | `local` | `ecs` | `local` | Dónde corre la app |
| `LLM_PROVIDER` | `nvidia` u `ollama` | `bedrock` | `nvidia` | Proveedor del LLM |
| `LLM_BEDROCK_MODEL_ID` | — | ID de Llama | vacío | Modelo Bedrock |
| `BEDROCK_LOCAL_STUB` | `true` para probar Bedrock | `false` | `false` | Permite Bedrock contra el stub de Floci |
| `BEDROCK_STUB_FALLBACK` | `true` | `false` | `true` | Sustituye el stub de Floci por Ollama |
| `EMBEDDINGS_PROVIDER` | `ollama` | `bedrock` | `ollama` | Embeddings |
| `EMBEDDINGS_BEDROCK_MODEL_ID` | — | Titan V2 | vacío | Modelo de embeddings |
| `VECTOR_BACKEND` | `opensearch` | `opensearch` | `opensearch` | Vector store (`chroma` para rollback) |
| `OPENSEARCH_INDEX` | `pharma_docs_nomic_768` | `pharma_docs_titan_1024` | derivado | Índice activo |
| `INVENTORY_BACKEND` | `dynamodb` | `dynamodb` | `dynamodb` | Inventario |
| `DOCS_BACKEND` | `s3` | `s3` | `s3` | Documentos |
| `WEB_SEARCH_BACKEND` | `duckduckgo` | `bedrock_kb` | `duckduckgo` | Búsqueda externa |
| `BEDROCK_KB_ID` | — | ID de KB | vacío | Knowledge Base |
| `IAM_ENFORCEMENT` | `false` | `true` | `false` | Políticas locales vs reales |
| `OBSERVABILITY_BACKEND` | `cloudwatch` | `cloudwatch` | `cloudwatch` | Logs/métricas |

### Reglas de validación al arranque

La app debe imprimir un resumen de backends activos y **fallar rápido** si:

- `APP_ENV=staging` y falta un recurso obligatorio (`BEDROCK_KB_ID`,
  `LLM_BEDROCK_MODEL_ID`, endpoint de OpenSearch, etc.).
- `APP_ENV=floci` y `LLM_PROVIDER=bedrock` sin un fake/stub explícito.
- `VECTOR_BACKEND=opensearch` y no hay endpoint/índice.
- `WEB_SEARCH_BACKEND=bedrock_kb` y no hay `BEDROCK_KB_ID`.
- `EMBEDDINGS_PROVIDER` no coincide con la dimensión del índice activo.

---

## 7. Configuración de Floci (primera fase real)

### 7.1. Servicio `aws_floci` en Docker Compose

Se añade al `docker-compose.yml` existente, sin reemplazar ni renombrar los
servicios actuales. Todos los servicios nuevos de la migración usan el prefijo
`aws_`.

```yaml
services:
  aws_floci:
    image: floci/floci:latest
    container_name: lab-aws-floci
    ports:
      - "4566:4566"              # API AWS
      - "6479-6499:6479-6499"    # proxies de ElastiCache (puerto fijo)
      # OpenSearch se publica dinámicamente en 9400-9499.
    volumes:
      - /var/run/docker.sock:/var/run/docker.sock
      - aws_floci_data:/app/data
    environment:
      FLOCI_STORAGE_MODE: persistent
      FLOCI_DEFAULT_REGION: us-east-1
      FLOCI_SERVICES_ELASTICACHE_PROXY_BASE_PORT: "6479"
      FLOCI_SERVICES_ELASTICACHE_PROXY_MAX_PORT: "6499"
      FLOCI_SERVICES_IAM_ENFORCEMENT_ENABLED: "false"
    healthcheck:
      test: ["CMD", "bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/4566; printf 'GET /_floci/health HTTP/1.0\\r\\nHost: localhost\\r\\n\\r\\n' >&3; read -r status <&3; [[ \"$$status\" == *200* ]]"]
      interval: 5s
      timeout: 3s
      retries: 20
      start_period: 10s
    networks:
      - pharma-net
```

> El socket de Docker es obligatorio para OpenSearch, ElastiCache, ECS y
> Lambda. Sin él, esos servicios no levantan contenedores reales.

> ElastiCache usa un proxy con puerto fijo (`6479-6499`), por eso sí se mapea.
> **No publicar `9400-9499`:** Floci comprueba los puertos del host antes de
> asignar uno; si el rango completo está mapeado por Compose, no encuentra
> ninguno libre y devuelve `No free port available in range ...`. Floci publica
> el puerto elegido en el contenedor de OpenSearch que crea.

> La app se ejecuta en el host durante esta fase, así que no se define
> `FLOCI_HOSTNAME`. Si más adelante se containeriza, habrá que apuntarlo al
> nombre del servicio (`aws_floci`) y exponer los rangos de puertos.

### 7.2. Variables de entorno locales

Archivo `.env.floci.example`:

```dotenv
APP_ENV=floci
AWS_ENDPOINT_URL=http://localhost:4566
AWS_DEFAULT_REGION=us-east-1
AWS_ACCESS_KEY_ID=test
AWS_SECRET_ACCESS_KEY=test

LLM_PROVIDER=nvidia
EMBEDDINGS_PROVIDER=ollama
VECTOR_BACKEND=opensearch
OPENSEARCH_INDEX=pharma_docs_nomic_768
INVENTORY_BACKEND=dynamodb
DOCS_BACKEND=s3
WEB_SEARCH_BACKEND=duckduckgo
COMPUTE_MODE=local
```

### 7.3. Scripts de arranque y bootstrap

```
scripts/floci/
  up.sh          # docker compose up -d aws_floci + healthcheck
  down.sh        # down sin borrar datos
  reset.sh       # borra el volumen aws_floci_data y recrea (solo dev)
  bootstrap.sh   # crea bucket S3, cola SQS + DLQ y notificación, tabla
                 # DynamoDB, dominio OpenSearch, replication group ElastiCache,
                 # secretos y parámetros SSM
  smoke.sh       # valida S3, SQS, DynamoDB, OpenSearch, ElastiCache y la app
  status.sh      # muestra recursos y endpoints

# Documentos e ingesta
scripts/upload_documents.py   # sube documents/ a S3 con checksums SHA-256
scripts/ingest_worker.py      # consume S3 -> SQS y reindexa
scripts/reindex_documents.py  # reindexa todo el corpus desde S3
```

`bootstrap.sh` debe ser **idempotente**: se puede ejecutar varias veces sin
romper recursos existentes. `upload_documents.py` también lo es: omite los
archivos cuyo SHA-256 ya coincide con el metadato de S3.

### 7.4. Terraform apuntando a Floci

Estructura actual:

```text
terraform/envs/floci/
  provider.tf                 # provider AWS con endpoints de Floci
  variables.tf                # entorno, bucket, colas, tabla de inventario
  documents.tf                # S3 + SQS + DLQ + política + notificación
  inventory.tf                # DynamoDB: tabla y GSIs
  outputs.tf                  # bucket, colas y tabla
  terraform.tfvars.example
  README.md                   # uso e importación de recursos existentes
```

`provider.tf` configura el provider de la siguiente forma (resumen):

```hcl
provider "aws" {
  region     = var.aws_region
  access_key = "test"
  secret_key = "test"

  skip_credentials_validation = true
  skip_metadata_api_check     = true
  skip_requesting_account_id  = true
  s3_use_path_style           = true

  endpoints {
    s3             = var.aws_endpoint
    dynamodb       = var.aws_endpoint
    opensearch     = var.aws_endpoint
    elasticache    = var.aws_endpoint
    ecr            = var.aws_endpoint
    ecs            = var.aws_endpoint
    elbv2          = var.aws_endpoint
    iam            = var.aws_endpoint
    sts            = var.aws_endpoint
    kms            = var.aws_endpoint
    secretsmanager = var.aws_endpoint
    ssm            = var.aws_endpoint
    logs           = var.aws_endpoint
    sqs            = var.aws_endpoint
  }
}
```

- En `floci` se usa **estado local** (`*.tfstate` está gitignoreado).
- En `staging` se usará backend S3 + bloqueo DynamoDB.
- Los recursos que solo existen en AWS real (WAF, Bedrock KB, presupuestos,
  alarms avanzadas) se crearán con `count = var.environment == "staging" ? 1 : 0`.
- Validado contra Floci: `terraform fmt -check`, `validate` y `plan` pasan y
  `plan` converge sin cambios tras `apply`.

### 7.5. Criterio de salida de esta fase

- `floci` arranca y responde `/_floci/health`.
- `bootstrap.sh` crea todos los recursos sin errores y de forma repetible.
- `smoke.sh` pasa.
- `terraform validate` y `terraform plan` pasan contra Floci.
- La app arranca con `.env.floci` y responde una consulta simple.

---

## 8. Plan por fases

### Fase 0 — Preparación

1. Crear `feature/aws-migration` desde `master`.
2. Crear `feature/floci-bootstrap` desde la anterior para esta fase.
3. Etiquetar el estado actual de `master` (baseline) y confirmar que los tests
   actuales pasan.
4. No crear nada en AWS todavía.

**Tests:** suite actual completa en verde.

### Fase 1 — Floci base

1. Añadir el servicio `aws_floci` a `docker-compose.yml`, el archivo
   `.env.floci.example` y el volumen persistente. No renombrar ni sustituir
   servicios existentes.
2. Implementar scripts `up/down/reset/bootstrap/smoke/status`.
3. Crear el esqueleto de Terraform para `floci`.
4. Añadir un job de CI que levante Floci con Testcontainers y ejecute un smoke
   test de S3 + DynamoDB.
5. Documentar en `README.md` cómo arrancar Floci.

**Tests:** smoke local, `terraform validate/plan`, CI con Floci.

**Estado parcial:** Floci, scripts y smoke implementados. Terraform existe y
valida contra Floci para los recursos de la Fase 3 (S3 y SQS); ver sección 7.4.

### Fase 2 — Abstracciones y feature flags

1. Crear `app/providers/` con interfaces:
   - `LLMProvider`
   - `EmbeddingsProvider`
   - `VectorStore`
   - `InventoryRepository`
   - `DocumentRepository`
   - `WebSearchProvider`
   - `SecretsProvider`
   - `ObservabilityProvider`
2. Adaptar los módulos actuales a esas interfaces sin cambiar comportamiento.
3. Implementar la validación de flags al arranque.
4. Añadir la suite de **tests de contrato** parametrizada por proveedor.

**Tests:** unitarios actuales siguen pasando; contratos pasan con los
proveedores locales.

**Estado:** interfaces, adaptadores locales, S3, DynamoDB y OpenSearch
implementados (`app/providers/`, `app/core/config.py`). Bedrock embeddings existe
con adaptador Titan y solo se activa en staging. LLM Bedrock y KB lanzan
`ConfigurationError` hasta sus fases.

> `VECTOR_BACKEND` tiene como valor por defecto `opensearch` desde que el
> adaptador quedó validado contra Floci. `chroma` se mantiene como rollback
> temporal con `VECTOR_BACKEND=chroma`.

### Fase 3 — Documentos en S3 (fuente única)

1. Terraform: bucket versionado, cifrado y lifecycle.
2. Implementar `S3DocumentRepository`.
3. Migrar `documents/` a S3 con script de carga y checksums.
4. Implementar pipeline `S3 → SQS → worker de ingesta`.
5. Eliminar el adaptador de Google Docs y sus credenciales.
6. Validar actualización/borrado de documentos y reindexación.

**Tests:** subir documento → evento → indexado → recuperación; actualización y
borrado; idempotencia del worker.

**Estado:** completo contra Floci, incluida IaC. Terraform crea y gestiona el
bucket versionado/cifrado con lifecycle, la cola SQS con DLQ, la política y la
notificación `S3 → SQS` (`terraform/envs/floci/`); `terraform fmt/validate/plan`
pasan y `plan` converge sin cambios. `S3DocumentRepository`, el worker y los
scripts de carga y reindexación están implementados. Validado el ciclo completo:
subir documento → evento SQS → reindexar en Chroma → recuperar; borrar
documento → eliminar fragmentos. Google Docs fue eliminado y la cascada usa S3.

> `bootstrap.sh` se mantiene para el resto de servicios (DynamoDB, OpenSearch,
> ElastiCache, SSM y secretos) y crea S3/SQS solo si no existen. Para un entorno
> limpio, ejecutar `terraform apply` antes o después del bootstrap e importar
> los recursos existentes si hace falta (ver `terraform/envs/floci/README.md`).

### Fase 4 — Inventario en DynamoDB

Decisiones cerradas:

- Clave primaria compuesta **`codigo` + `lote`** para conservar varios lotes del
  mismo producto. Si falta el lote se usa `SIN-LOTE`.
- GSIs `producto-index` y `categoria-index`.
- Datos de prueba **sintéticos** hasta disponer de un export real.

Pasos:

1. Terraform: tabla `pharma-inventory` con PK `codigo`, SK `lote` y GSIs por
   `producto`/`categoria`.
2. Script de carga desde CSV local o en S3 (`scripts/load_inventory.py`).
3. Implementar `DynamoDBInventoryRepository`.
4. Cargar datos de inventario (sintéticos hasta tener el export real).
5. Eliminar el cliente de Google Sheets y sus credenciales.
6. Caché en proceso con TTL como transición; ElastiCache llega en la Fase 6.

**Tests:** CRUD, Query por GSI, Scan paginado, carga idempotente, inventario
vacío manejado sin romper al agente.

**Estado:** completo contra Floci, incluida IaC. Terraform gestiona la tabla
`pharma-inventory`, `DynamoDBInventoryRepository` implementa lectura, CRUD y
consultas por GSI, `scripts/load_inventory.py` carga CSV idempotente y el
inventario sintético de `data/inventory_sample_synthetic.csv` está cargado.
Google Sheets y sus credenciales fueron eliminados; `INVENTORY_BACKEND=dynamodb`
es el valor por defecto. Validado: 12 registros, dos lotes del mismo código,
consulta por categoría/producto y borrado.

### Fase 5 — Vector DB OpenSearch

Decisiones cerradas:

- Índice `pharma_docs_nomic_768` con alias `pharma_docs`; el nombre incluye
  modelo y dimensión para no mezclar embeddings.
- Mapping k-NN con engine `lucene` y `space_type=cosinesimil`, de modo que la
  puntuación ya está en el rango 0-1 que usa la cascada.
- Adaptador implementado con `opensearch-py` directo (no con
  `OpenSearchVectorSearch`) para controlar mapping, alias, filtros y borrado
  masivo por `key`.
- `Chroma` se mantiene como rollback con `VECTOR_BACKEND=chroma`.
- Bedrock Titan solo se activa en staging; en local se usa Ollama.

Pasos:

1. Terraform: dominio OpenSearch en Floci (`OpenSearch_2.11` o superior).
2. Crear mapping k-NN y metadatos; alias `pharma_docs`.
3. Implementar `OpenSearchVectorStore`.
4. Implementar `EmbeddingsProvider` con Ollama local y Bedrock Titan en staging.
5. Script de reindexación desde S3.
6. Dejar `VECTOR_BACKEND=chroma` como rollback temporal.

**Tests:** indexar/buscar/filtrar; detección de dimensión incorrecta; cambio de
alias; paridad funcional con Chroma en un set de consultas.

**Estado:** completo contra Floci, incluida IaC. Terraform gestiona el dominio
`pharma-docs`; `OpenSearchVectorStore` y `OpenSearchDocumentIndexer` cubren
indexación, recuperación con relevancia 0-1, filtros por metadatos, borrado y
cambio de alias. `scripts/reindex_documents.py` usa el backend configurado y el
worker de ingesta selecciona el indexador por `VECTOR_BACKEND`. Validado con el
corpus real: **94 fragmentos** en `pharma_docs_nomic_768`, consultas con
relevancia > 0.75 y paridad de primer resultado con Chroma. `terraform
fmt/validate/plan` converge sin cambios. `VECTOR_BACKEND=opensearch` es el
valor por defecto.

### Fase 6 — Caché y memoria en ElastiCache

1. Terraform: replication group Valkey en Floci.
2. Resolver el endpoint dinámico desde la API de ElastiCache.
3. Migrar `InventoryCache` y `PersistentMemory`.
4. Eliminar el contenedor Redis local (Webdis ya se retiró en la limpieza
   posterior a la Fase 5).
5. Pinecone ya se eliminó del compose, las dependencias y los tests.
6. Probar TTL, reconexión y reinicio de Floci (la keyspace se pierde; la
   topología se restaura).

**Tests:** GET/SET, TTL, memoria por sesión, reconexión tras reinicio.

**Estado:** completo contra Floci, incluida IaC. Terraform gestiona el
replication group `pharma-cache` (Valkey) y `bootstrap.sh` sigue creándolo de
forma idempotente. `app/providers/elasticache.py` resuelve el endpoint primario
desde la API de ElastiCache y expone `RedisCacheProvider` con re-resolución y
reintento; `CACHE_BACKEND=elasticache` es el valor por defecto y `redis` queda
como fallback local. `InventoryCache` se conecta a
`DynamoDBInventoryRepository` y `PersistentMemory` a la API por `session_id`.
El servicio Redis de `docker-compose.yml` se retiró. Validado: round-trip de
inventario, TTL, aislamiento por sesión y reconexión tras `reset()`.

### Fase 7 — LLM Bedrock Llama

1. Implementar `BedrockLLMProvider` con `ChatBedrockConverse`.
2. Parametrizar `LLM_BEDROCK_MODEL_ID`.
3. En local mantener NVIDIA/Ollama; en staging encender Bedrock.
4. Mantener timeouts y presupuesto de tokens.
5. Añadir guardrails si están disponibles (opcional).
6. Evaluar calidad/latencia/coste de la variante Llama elegida.

**Tests:** contrato con cliente fake; e2e local con LLM real (NVIDIA/Ollama);
detección del stub de Floci y fallback local; smoke en staging con Bedrock;
validación de citas y formato de respuesta.

**Estado:** completo contra Floci. `BedrockLLMProvider` usa
`ChatBedrockConverse` con endpoint, región y credenciales de la configuración.
Con `LLM_PROVIDER=bedrock`, `BEDROCK_LOCAL_STUB=true` y
`BEDROCK_STUB_FALLBACK=true`, el adaptador detecta el stub de Floci y responde
con Ollama; si Bedrock no está disponible en Floci, también cae a Ollama. En
staging usa Bedrock real. Validado con `converse` real contra
Floci y con tests unitarios, de contrato e integración. Floci no emula Bedrock
Agents clásico (`bedrock-agent` no está soportado); AgentCore es otra API y no
se usa como LLM.

### Fase 8 — Búsqueda web con Bedrock KB

1. Crear Knowledge Base en Terraform (solo staging).
2. Configurar data source S3 con corpus curado de dominios médicos.
3. Implementar `BedrockKnowledgeBaseSearch`.
4. En local usar DuckDuckGo con el filtro actual.
5. Mantener la exigencia de citar fuentes y rechazar dominios no confiables.
6. Validar la sincronización de la KB y la recuperación de fragmentos.

**Tests:** contrato con respuesta grabada; unitarios de filtrado y citas;
smoke en staging con KB real.

**Estado:** adaptador listo. `BedrockKnowledgeBaseSearch` usa
`bedrock-agent-runtime.retrieve`, normaliza título/URL/texto, filtra fuentes
web no médicas y aplica umbral de score. Floci no emula la API de KB
(`UnknownOperationException`), así que local sigue con
`WEB_SEARCH_BACKEND=duckduckgo`; la integración contra Floci verifica
degradación sin error. La creación de la KB real y su smoke quedan para
staging (Fase 12).

### Fase 9 — Cómputo e IaC

1. Terraform: ECR, ECS Fargate, ALB, task definition, roles IAM, SGs,
   autoscaling y health checks.
2. Dockerfile de producción.
3. CI/CD: tests → build → push ECR → deploy ECS.
4. Mover secretos a Secrets Manager y configuración a SSM.
5. En local `COMPUTE_MODE=local`; `COMPUTE_MODE=ecs` solo staging.

**Tests:** `terraform validate/plan`, `tflint`, `checkov`; smoke local; deploy y
smoke en staging.

### Fase 10 — Observabilidad y seguridad

1. CloudWatch Logs/Metrics y alarmas básicas.
2. X-Ray/OpenTelemetry.
3. IAM de mínimo privilegio y validación de políticas.
4. WAF, rate limiting y CORS restringido (staging).
5. AWS Budgets y alarmas de coste.
6. Rotación de secretos.

**Tests:** tests de políticas (snapshot), arranque sin secretos falla rápido,
redacción de datos sensibles en logs.

### Fase 11 — Definition of Done de Floci

Checklist obligatorio antes de tocar AWS:

- [ ] S3, DynamoDB, OpenSearch y ElastiCache funcionan contra Floci.
- [ ] Documentos migrados a S3 y pipeline de ingesta funcionando.
- [ ] Inventario servido desde DynamoDB.
- [ ] RAG completo con OpenSearch (sin Chroma).
- [ ] Caché y memoria en ElastiCache (sin Redis local ni Webdis).
- [ ] LLM local funcionando (NVIDIA/Ollama) y adaptador Bedrock con detección
      de stub y fallback listo.
- [ ] Búsqueda web local funcionando y adaptador KB listo (KB real solo en staging).
- [ ] Suite unitaria + contratos + integración en verde.
- [ ] `bootstrap.sh` reproducible desde cero.
- [ ] `smoke.sh` pasa desde un entorno limpio.
- [ ] `master` sigue intacta.

### Fase 12 — Staging en AWS

1. Crear cuenta/rol de staging y región.
2. Configurar backend Terraform S3 + DynamoDB.
3. `terraform apply` de red, datos y app.
4. Habilitar modelos Llama y embeddings en Bedrock.
5. Crear Bedrock KB y su data source.
6. Encender flags de staging:
   - `APP_ENV=staging`
   - `LLM_PROVIDER=bedrock`
   - `EMBEDDINGS_PROVIDER=bedrock`
   - `WEB_SEARCH_BACKEND=bedrock_kb`
   - `IAM_ENFORCEMENT=true`
7. Cargar documentos e inventario reales.
8. Reindexar con Titan.
9. Ejecutar smoke y pruebas e2e.
10. Medir latencia, tokens y coste.

**Rollback:** volver a la task definition anterior y/o a `LLM_PROVIDER=nvidia`
y `WEB_SEARCH_BACKEND=duckduckgo` si algo falla.

### Fase 13 — Cutover y merge (posterior)

1. Congelar cambios en staging.
2. Validar con usuarios internos.
3. Documentar runbooks.
4. Solo entonces fusionar `feature/aws-migration` a `master`.
5. Producción se planifica en una fase separada.

---

## 9. Estrategia de pruebas

### 9.1. Unitarios

- Sin red, sin Docker.
- Mocks/fakes de clientes AWS.
- Rápidos; se ejecutan en cada PR.

### 9.2. Contratos

- Una suite por interfaz (`LLMProvider`, `VectorStore`, etc.).
- Cada implementación debe pasarla: Ollama, NVIDIA, Bedrock fake, OpenSearch,
  DynamoDB, S3, DuckDuckGo, KB fake.
- Garantizan que el adaptador real cumple lo mismo que el local antes de
  integrar staging.

### 9.3. Integración con Floci

- Pytest + `testcontainers-floci` para levantar un Floci aislado.
- S3, DynamoDB, OpenSearch y ElastiCache en modo real.
- Marcados como `@pytest.mark.integration` por coste/tiempo.
- Job nocturno en CI.

### 9.4. Terraform

- `terraform fmt -check`
- `terraform validate`
- `terraform plan` contra Floci
- `tflint` + `checkov`
- `terraform plan` de staging sin `apply` en cada PR.

### 9.5. Smoke de staging

- Solo tras desplegar.
- Verifica Bedrock (Llama y embeddings), KB, OpenSearch, DynamoDB, S3,
  ElastiCache y una consulta e2e con citas.
- Se ejecuta antes de promover cualquier cambio.

### 9.6. Matriz de cobertura

| Capa | Local (Floci) | Staging |
|---|---|---|
| S3 | Integración real | Smoke |
| DynamoDB | Integración real | Smoke |
| OpenSearch | Integración real | Smoke |
| ElastiCache | Integración real | Smoke |
| Llama | Contrato + fake | Smoke real |
| Embeddings | Contrato + local real | Smoke real |
| Bedrock KB | Contrato + fake | Smoke real |
| IAM | Validación estática | Smoke real |
| ECS/ALB | `terraform plan` | Smoke real |

---

## 10. Estructura propuesta

```
AWS_MIGRATION_PLAN.md
docker-compose.yml      # incluye el servicio aws_floci
.env.floci.example
scripts/floci/
  up.sh
  down.sh
  reset.sh
  bootstrap.sh
  smoke.sh
  status.sh

terraform/
  modules/
    storage/        # S3
    inventory/      # DynamoDB
    search/         # OpenSearch
    cache/          # ElastiCache
    documents/      # bucket + SQS + worker
    llm/            # Bedrock (staging)
    websearch/      # Bedrock KB (staging)
    compute/        # ECR + ECS + ALB
    observability/  # CloudWatch + alarmas
  envs/
    floci/
    staging/

app/providers/
  llm.py
  embeddings.py
  vector.py
  inventory.py
  documents.py
  websearch.py
  secrets.py
  observability.py

tests/
  unit/
  contract/
  integration/
  staging/
```

---

## 11. Riesgos y mitigaciones

| Riesgo | Impacto | Mitigación |
|---|---|---|
| Bedrock Runtime dummy en Floci | No se valida calidad de Llama local | Contrato + fake; evaluar en staging |
| KB no emulada | Búsqueda web real solo en staging | Fallback DuckDuckGo + contrato |
| Dimensión de embeddings distinta | Índice inválido al cambiar de entorno | Índices versionados + alias + reindexación |
| IAM parcial en Floci | Permisos reales podrían fallar | Validación estática + smoke staging |
| OpenSearch/ElastiCache pesados en Docker | CI lento | Modo mock para unit/CI rápido; real en nightly |
| Endpoints dinámicos y red | App no conecta desde contenedor | App en host en dev; `FLOCI_HOSTNAME` si se containeriza |
| ElastiCache pierde keyspace al reiniciar | Memoria/caché efímera | Aceptado; reconexión y recarga |
| ECS/ALB local distinto de AWS | Red no validada localmente | Validar solo en staging |
| Coste de Bedrock/KB/OpenSearch | Sobrecoste en staging | Solo staging, presupuestos y alarmas, apagar cuando no se use |

---

## 12. Definition of Done de Floci

Se considera que "el agente funciona con Floci" cuando:

1. Todos los servicios de datos (S3, DynamoDB, OpenSearch, ElastiCache) corren
   en Floci y la app los usa por sus SDK/endpoints reales.
2. El pipeline de documentos va de S3 a OpenSearch sin intervención manual.
3. El inventario se lee de DynamoDB.
4. El RAG responde con citas usando OpenSearch.
5. El LLM local responde y el adaptador Bedrock pasa contratos.
6. La búsqueda web local responde y el adaptador KB pasa contratos.
7. La suite completa (unitaria + contratos + integración) está en verde.
8. `bootstrap.sh` y `smoke.sh` funcionan desde cero.
9. `master` no tiene cambios de esta migración.

Solo entonces se abre la Fase 12 (staging).

---

## 13. Decisiones menores pendientes

1. **Variante de Llama**: elegir por evaluación entre las disponibles en
   Bedrock (8B vs 70B, versión 3.x/4.x). Se parametriza igualmente.
2. **Región de staging**: definir por disponibilidad de Llama, Bedrock KB y
   OpenSearch.
3. **Modelo de embeddings**: Titan V2 vs Cohere Embed. Recomendado Titan V2
   salvo que la evaluación diga lo contrario.
4. **Tamaño de OpenSearch en staging**: 1 nodo para staging; definir réplicas
   antes de producción.
5. **Fuentes exactas de la KB**: lista blanca inicial de dominios y documentos
   internos que se cargarán.
6. **Ejecución local de la app**: host (recomendado) o contenedor con
   `FLOCI_HOSTNAME`. Confirmar antes de la Fase 1.

---

## 14. Orden recomendado

```
Rama → Floci base → Abstracciones/flags → S3 → DynamoDB
→ OpenSearch → ElastiCache → LLM → KB → Cómputo/IaC
→ Observabilidad → DoD Floci → Staging → Cutover
```

Cada fase es reversible y se valida antes de pasar a la siguiente. `master`
permanece intacta hasta el cutover final.
