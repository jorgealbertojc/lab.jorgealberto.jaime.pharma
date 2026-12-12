# AGENTS.md

> Instrucciones para agentes de IA y colaboradores que trabajen en este
> repositorio. Este documento es la fuente de verdad para el **cómo**.
> El **qué** y el **por qué** están en `CONTEXT.md` y `AWS_MIGRATION_PLAN.md`.
>
> Si una decisión cambia, actualizar este archivo, `CONTEXT.md` y, si aplica,
> `AWS_MIGRATION_PLAN.md` en el mismo cambio.

---

## 1. Contexto rápido

`pharma-agent` es un asistente farmacéutico en Python 3.12 con:

- agente LangGraph,
- RAG sobre documentos,
- inventario de farmacia,
- memoria conversacional,
- CLI y API FastAPI,
- cascada de conocimiento **Vector DB → documentos → Internet**.

El proyecto está migrando su infraestructura a AWS, pero **todo el desarrollo
nuevo se hace primero contra Floci**. No se aprovisiona AWS real hasta que el
agente funcione de punta a punta en local.

---

## 2. Reglas no negociables

1. **`master` se mantiene estable.**
   - Todo el trabajo de migración vive en `feature/aws-migration` y sus
     subramas por fase.
   - No hacer commit ni push directamente a `master`.
   - No fusionar a `master` hasta completar la validación en staging.
2. **Floci-first.**
   - Todo servicio que Floci emule se integra y se prueba contra Floci antes
     de escribir código específico de AWS.
   - No crear recursos en AWS real sin autorización explícita y sin cumplir el
     Definition of Done de Floci (`AWS_MIGRATION_PLAN.md`, sección 12).
   - Los servicios de Docker Compose que pertenezcan a la migración llevan el
     prefijo `aws_` (por ejemplo, `aws_floci`). Los servicios actuales no se
     renombran ni se sustituyen en esta etapa.
3. **Lo no emulable va detrás de una bandera.**
   - Bedrock Llama, embeddings Bedrock, Bedrock Knowledge Bases e IAM estricto
     se activan con variables de entorno.
   - En local quedan apagados y se usan alternativas locales.
   - Nunca hardcodear un proveedor en la lógica de negocio.
4. **Paquetes con `uv`.**
   - Usar `uv sync`, `uv add`, `uv run`.
   - **Nunca** `pip install` ni `pip` directo.
5. **Sin secretos en el repositorio.**
   - `.env` está gitignoreado y contiene la `NVIDIA_API_KEY` real.
   - No imprimir, copiar ni commitear valores de `.env`.
   - Usar `.env.example` con placeholders.
6. **El agente nunca debe quedarse bloqueado.**
   - Si una fuente no está disponible, se degrada y se continúa con la
     siguiente capa.
   - Solo se responde "no hay información" cuando ninguna capa aporta contexto
     **y** no hay acceso a Internet.
7. **Citas obligatorias en conocimiento externo.**
   - Cuando la respuesta venga de Internet o de Bedrock KB, incluir
     "Fuentes consultadas" con título y URL exacta.
   - Solo aceptar dominios médicos/sanitarios confiables.
   - Rechazar blogs, foros, redes sociales y páginas personales.
8. **Tests obligatorios.**
   - Todo cambio debe mantener la suite existente en verde.
   - Toda funcionalidad nueva o corrección debe traer tests.
   - No debilitar ni eliminar tests para hacer pasar una implementación.
9. **No borrar trabajo ajeno sin investigar.**
   - Revisar el archivo, su historial y su uso antes de reemplazarlo.
   - Los cambios no relacionados se dejan fuera del alcance.
10. **Idioma.**
    - Documentación, comentarios de producto y respuestas al usuario en
      español.
    - Código, nombres de variables, clases y flags en inglés cuando ya sea la
      convención del proyecto.

---

## 3. Stack objetivo y decisiones cerradas

| Tema | Decisión |
|---|---|
| Vector DB | **OpenSearch Service** |
| LLM en producción | **Amazon Bedrock con Llama** |
| Documentos | **S3** como fuente única; Google Docs se elimina |
| Inventario | **DynamoDB** |
| Búsqueda web | **Bedrock Knowledge Bases** con corpus curado |
| IaC | **Terraform** |
| Alcance inicial | **Solo staging** |
| Emulador local | **Floci** en `http://localhost:4566` |

### Consecuencias para el código

- No añadir imports de AWS en la capa de dominio. Los SDK viven en adaptadores
  (`app/providers/` cuando se cree).
- Cada proveedor debe implementar una interfaz y pasar tests de contrato.
- En local:
  - LLM: NVIDIA u Ollama.
  - Embeddings: Ollama (`nomic-embed-text`).
  - Búsqueda web: DuckDuckGo con filtro de dominios.
- En staging:
  - LLM: Bedrock Llama.
  - Embeddings: Bedrock Titan V2.
  - Búsqueda web: Bedrock KB.
- El índice de OpenSearch incluye modelo y dimensión en el nombre, por ejemplo
  `pharma_docs_nomic_768` y `pharma_docs_titan_1024`, con alias `pharma_docs`.
  Nunca reutilizar un índice entre modelos de embeddings distintos.

Detalle completo en `AWS_MIGRATION_PLAN.md`.

---

## 4. Flujo de trabajo

1. Leer `CONTEXT.md`, este archivo y la sección relevante de
   `AWS_MIGRATION_PLAN.md`.
2. Verificar el estado del repositorio:
   ```bash
   git status
   git branch --show-current
   ```
3. Trabajar en la rama de la fase correspondiente. Si no existe, crearla desde
   `feature/aws-migration`, no desde `master`.
4. Implementar en pasos pequeños y reversibles.
5. Ejecutar tests y validaciones antes de reportar.
6. No hacer commit ni push salvo que se pida explícitamente.
7. Al terminar, resumir:
   - qué cambió,
   - qué se validó,
   - qué queda pendiente,
   - qué decisiones requieren confirmación.

### Orden de las fases

```
Rama → Floci base → Abstracciones/flags → S3 → DynamoDB
→ OpenSearch → ElastiCache → LLM → KB → Cómputo/IaC
→ Observabilidad → DoD Floci → Staging → Cutover
```

No adelantar fases que dependan de servicios aún no validados en local.

---

## 5. Comandos del proyecto

```bash
# Dependencias
uv sync
uv add <paquete>

# Tests
uv run python -m pytest tests/ -v
uv run python -m pytest tests/unit/ -v
uv run python -m pytest tests/integration/ -v

# CLI
uv run python -m app.entrypoints.cli
uv run python -m app.entrypoints.cli --question "¿Qué es el ibuprofeno?"

# API
uv run uvicorn app.entrypoints.api:app --host 0.0.0.0 --port 8000 --reload

# Servicios locales actuales
docker compose up -d
docker compose ps
docker compose down

# Floci (migración AWS, servicio aws_floci)
docker compose up -d aws_floci
docker compose ps aws_floci
docker compose logs -f aws_floci

# Scripts de Floci
./scripts/floci/up.sh       # levanta y espera healthcheck
./scripts/floci/status.sh   # estado y recursos
./scripts/floci/smoke.sh    # S3 + SQS + DynamoDB de ida y vuelta
./scripts/floci/down.sh     # detiene sin borrar datos
./scripts/floci/reset.sh    # borra contenedor y volumen (pide confirmación)
```

> `README.md` todavía menciona `src/entrypoints` en algunos ejemplos; el paquete
> real es `app/entrypoints`. Usar `app`.

> **No ejecutar `docker compose down -v`** salvo que se pida: borra los
> volúmenes y datos locales (Chroma, ElastiCache en Floci, etc.).

---

## 6. Arquitectura actual y convenciones

### 6.1. Mapa de módulos

| Ruta | Responsabilidad |
|---|---|
| `app/agent/nodes.py` | Cascada, selección NVIDIA/Ollama, prompts y citas |
| `app/agent/executor.py` | Construcción del grafo, reset de estado, ejecución de una pasada |
| `app/agent/state.py` | Estado del agente, incluyendo `source` |
| `app/agent/graph.py` | Constructor alternativo con checkpointer de memoria |
| `app/rag/retriever.py` | Retriever Chroma (rollback) y puntuación de relevancia |
| `app/rag/indexer.py` | Indexación de documentos en Chroma (rollback) |
| `app/rag/embeddings.py` | Embeddings según `EMBEDDINGS_PROVIDER` |
| `app/rag/prompts.py` | Prompts del RAG |
| `app/ingestion/events.py` | Parseo de eventos S3 recibidos por SQS |
| `app/ingestion/worker.py` | Worker que reindexa altas y elimina bajas |
| `app/ingestion/indexer.py` | Indexación incremental por documento en Chroma (rollback) |
| `app/providers/opensearch_vector.py` | Vector store e indexador OpenSearch k-NN |
| `app/tools/web_search.py` | DuckDuckGo y filtro de dominios médicos |
| `app/providers/dynamodb_inventory.py` | Repositorio de inventario DynamoDB |
| `app/providers/bedrock_embeddings.py` | Embeddings Titan de Bedrock (staging) |
| `app/providers/bedrock_kb.py` | Búsqueda externa con Bedrock Knowledge Bases (staging) |
| `app/providers/bedrock_llm.py` | LLM Bedrock con detección del stub y fallback local |
| `app/inventory/cache.py` | Caché de inventario Redis-compatible (ElastiCache) |
| `app/memory/persistent.py` | Memoria conversacional Redis-compatible (ElastiCache) |
| `app/providers/elasticache.py` | Resolución de endpoint ElastiCache y cliente Redis |
| `app/core/config.py` | Configuración con `pydantic-settings`, feature flags y validación de backends |
| `app/providers/interfaces.py` | Contratos de proveedores (LLM, embeddings, vector, inventario, caché, docs, web, secretos, observabilidad) |
| `app/providers/local.py` | Adaptadores locales que envuelven las implementaciones actuales |
| `app/providers/factory.py` | Selección de adaptador según feature flags |
| `app/providers/s3_documents.py` | Repositorio documental S3 |
| `app/providers/sqs.py` | Cola SQS del pipeline de ingesta |
| `scripts/load_inventory.py` | Carga idempotente de inventario a DynamoDB |
| `app/entrypoints/cli.py` | CLI de una consulta e interactivo |
| `app/entrypoints/api.py` | API FastAPI |
| `docker-compose.yml` | Servicios locales actuales y servicio `aws_floci` de la migración |
| `terraform/envs/floci/` | IaC de S3, SQS y notificación para Floci |

### 6.2. Convenciones

- Toda configuración nueva va en `app/core/config.py` con `pydantic-settings`.
  No dispersar `os.getenv` por el código.
- Los valores por defecto deben ser seguros para local: nunca apuntar a AWS
  real por defecto.
- Mantener el estilo, nombres y estructura existentes.
- Errores de fuentes externas se registran y se degradan; no deben tumbar la
  respuesta completa.
- El grafo se ejecuta **una sola vez**; no introducir bucles condicionales que
  puedan reintentar indefinidamente.
- El CLI imprime la respuesta **una sola vez**.
- Respetar los límites de tokens de Nemotron: `IA_MODEL_TIMEOUT=60` y
  `IA_MODEL_MAX_TOKENS=8192`. Un límite bajo produce respuestas vacías con
  `finish_reason=length`.
- Los embeddings y el índice deben coincidir en dimensión. Si se cambia de
  modelo, crear un índice nuevo y reindexar.

---

## 7. Reglas específicas de la migración AWS/Floci

1. **Interfaz primero.** Antes de integrar un servicio, definir su interfaz y
   su test de contrato.
2. **Adaptador local segundo.** Implementar la versión que funciona con Floci o
   con el proveedor local.
3. **Bandera tercero.** Añadir la variable que enciende/apaga el proveedor y
   validar la combinación al arranque.
4. **Staging al final.** Solo cuando el DoD de Floci esté completo.
5. **Terraform es la única IaC.** No crear recursos a mano en staging.
6. **Recursos de staging protegidos.** Usar `count`/`for_each`/workspaces para
   que `floci` no intente crear WAF, Bedrock KB, presupuestos, etc.
7. **No tests de red en unitarios.** Los tests que usan Floci o AWS se marcan
   como integración/staging.
8. **No depender de Bedrock Runtime en local.** Floci devuelve respuestas dummy.
   Si se detecta, avisar y caer al proveedor local.
9. **No implementar KB como si existiera en Floci.** Usar fake/contrato y dejar
   el adaptador real listo para staging.
10. **Google Docs y Google Sheets ya se eliminaron.**
    La cascada usa S3 y el inventario usa DynamoDB, ambos validados contra
    Floci antes de retirar los adaptadores antiguos.
11. **Prefijo `aws_` en Compose.**
    - Todo servicio nuevo de Docker Compose que se use para la migración debe
      llamarse `aws_<servicio>`.
    - No renombrar ni eliminar los servicios existentes (`ollama`, `redis`,
      `chroma`, etc.) durante las primeras fases.
    - El compose actual es la base; `aws_floci` se añade sin sustituir nada.

### Feature flags de referencia

| Variable | Local | Staging |
|---|---|---|
| `APP_ENV` | `floci` | `staging` |
| `AWS_ENDPOINT_URL` | `http://localhost:4566` | vacío |
| `COMPUTE_MODE` | `local` | `ecs` |
| `LLM_PROVIDER` | `nvidia`/`ollama` | `bedrock` |
| `LLM_BEDROCK_MODEL_ID` | modelo Llama del catálogo Floci | modelo real de staging |
| `BEDROCK_LOCAL_STUB` | `false` (o `true` para probar) | `false` |
| `BEDROCK_STUB_FALLBACK` | `true` | `false` |
| `EMBEDDINGS_PROVIDER` | `ollama` | `bedrock` |
| `VECTOR_BACKEND` | `opensearch` | `opensearch` |
| `INVENTORY_BACKEND` | `dynamodb` | `dynamodb` |
| `CACHE_BACKEND` | `elasticache` | `elasticache` |
| `DOCS_BACKEND` | `s3` | `s3` |
| `WEB_SEARCH_BACKEND` | `duckduckgo` | `bedrock_kb` |
| `IAM_ENFORCEMENT` | `false` | `true` |

---

## 8. Política de tests

| Tipo | Qué prueba | Dónde |
|---|---|---|
| Unitario | Lógica pura, sin red ni Docker | `tests/unit/` |
| Contrato | Que cada adaptador cumple su interfaz | `tests/contract/` |
| Integración | S3, DynamoDB, OpenSearch, ElastiCache reales en Floci | `tests/integration/` |
| Terraform | `fmt`, `validate`, `plan`, `tflint`, `checkov` | CI |
| Staging | Bedrock, KB y smoke e2e | `tests/staging/` o script |

Reglas:

- Un adaptador nuevo **no se considera terminado** sin test de contrato.
- Un test de integración debe poder correr desde cero con `bootstrap.sh`.
- Los tests no deben depender de datos manuales ni de recursos ya existentes.
- Los tests de staging no se ejecutan en cada PR.
- No usar `skip` permanente para evitar fallos; si algo no se puede probar,
  documentar por qué y añadir el test de contrato correspondiente.

---

## 9. Seguridad y operación

- IAM de mínimo privilegio; nada de credenciales de larga duración en código.
- Secretos en Secrets Manager/SSM en staging; `.env` solo en local.
- No loggear claves, tokens ni datos personales.
- Timeouts y reintentos acotados en llamadas externas.
- CORS restringido y rate limiting en staging.
- Alarmas de errores, latencia, tokens y coste.
- Los recursos de staging deben poder apagarse para controlar costes.

---

## 10. Definition of Done de una tarea

Una tarea está terminada cuando:

- [ ] El cambio está en la rama correcta y no toca `master`.
- [ ] La suite de tests existente sigue pasando.
- [ ] Hay tests nuevos para el comportamiento añadido.
- [ ] El adaptador tiene test de contrato si aplica.
- [ ] La configuración nueva está en `config.py` y documentada en
      `.env.example`.
- [ ] La bandera correspondiente permite volver al comportamiento anterior.
- [ ] No se commitearon secretos ni artefactos generados.
- [ ] Se actualizó la documentación afectada (`README.md`, `CONTEXT.md`,
      `AWS_MIGRATION_PLAN.md`).

---

## 11. Errores conocidos que no se deben reintroducir

- Bucle infinito del grafo por reintentos condicionales.
- Respuesta duplicada en el CLI.
- Respuestas vacías del LLM por `max_tokens` insuficiente.
- Ruido de warnings cuando la búsqueda web no devuelve resultados.
- Fallo del agente cuando DynamoDB o S3 no están disponibles; ambas fuentes
  deben degradar sin bloquear la respuesta.
- Uso de `requirements.txt` obsoleto: las dependencias se gestionan con
  `pyproject.toml` y `uv.lock`.
- Reintroducir Pinecone o Webdis: se retiraron del compose, las dependencias,
  la configuración y los tests. Chroma es solo el rollback temporal.
