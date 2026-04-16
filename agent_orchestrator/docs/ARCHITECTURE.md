# Architecture -- FigmAPI Orchestrator v2

Explicación técnica de cómo funciona el pipeline internamente.

## Arquitectura General

El proyecto usa **LangGraph 0.3+** para orquestar un flujo de agentes que transforman diseños Figma en código funcional, usando **Claude Opus** para planning, **Claude Sonnet** para ejecución, y **Codex** para QA adversarial.

### Componentes Principales

```
┌─────────────────────────────────────────────────────────┐
│                   main.py (CLI)                         │
│  Parsea argumentos, carga config, lanza pipeline        │
└────────────────┬────────────────────────────────────────┘
                 │
                 ▼
┌─────────────────────────────────────────────────────────┐
│                graph.py (Orquestación)                  │
│  StateGraph, edges condicionales, interrupt(), fan-out  │
│  Checkpoints con langgraph-checkpoint-sqlite            │
└────────────────┬────────────────────────────────────────┘
                 │
                 ▼
┌──────────────┬──────────────┬──────────────┬───────────┐
│ agents.py    │ config.py    │ cache.py     │ Figma API │
│ Agentes      │ Pydantic     │ Prompt       │ httpx     │
│ (Opus/Sonnet │ schemas      │ Caching      │           │
│  /Codex)     │              │              │           │
└──────────────┴──────────────┴──────────────┴───────────┘
```

## Modelos por Nodo

| Nodo | Modelo | Razonamiento |
|------|--------|-------------|
| planner | Claude Opus | Máximo razonamiento para decidir estrategia |
| ui_analyst | Claude Sonnet | Extracción estructurada rápida |
| api_architect | Claude Sonnet | Mapping endpoints, tarea acotada |
| repo_architect | Claude Sonnet | Análisis de repo, tarea acotada |
| frontend_coder | Claude Sonnet | Generación de código production-ready |
| codex_qa_validator | tsc + eslint + Codex | Validación real + revisión adversarial |

## State Graph

```
START
  │
  ▼
figma_extractor ─── guard ─── (no data → END)
  │
  ▼
planner (Opus) ─── produce execution_plan
  │
  ▼
ui_analyst (Sonnet) ─── guard ─── (no components → END)
  │
  ├─────────[paralelo / fan-out]─────────┐
  │                                      │
  ▼                                      ▼
api_architect (Sonnet)          repo_architect (Sonnet)
  │  [skip si plan dice]          │  [skip si plan dice]
  │                                      │
  ├──────────[fan-in]────────────────────┘
  │
  ▼
frontend_coder (Sonnet)
  │
  ▼
[interrupt() — human review]
  │
  ▼
codex_qa_validator ──────────────────┐
  │                                  │
  │  Capa 1: tsc --noEmit + eslint   │
  │  Capa 2: Codex review            │
  │                                  │
  ├─ PASS → file_writer              │
  ├─ FAIL + retries < MAX            │
  │         → frontend_coder ◄───────┘
  └─ FAIL + max → file_writer (best-effort)
  │
  ▼
file_writer → END
```

## Nodos del Pipeline

### 1. Figma Extractor

Descarga componentes desde Figma, limpia datos redundantes, construye árbol jerárquico.

**Input:** `figma_file_id`, `target_node_ids` (opcional)
**Output:** `raw_figma_data`, `cleaned_figma_nodes`
**No usa LLM** -- solo HTTP + limpieza determinística

---

### 2. Planner (Opus)

Analiza los inputs disponibles y decide qué nodos ejecutar. Evita desperdiciar nodos cuando no hay datos para ellos.

**Input:** `cleaned_figma_nodes`, `openapi_spec`, `target_repo_path`
**Output:** `execution_plan` (ExecutionPlan)
**Modelo:** Claude Opus

Decisiones que toma:
- Si no hay OpenAPI spec → skip `api_architect`
- Si no hay repo target → skip `repo_architect`
- Clasifica complejidad del diseño (simple/medium/complex)
- Produce hints para el ui_analyst

---

### 3. UI Analyst (Sonnet)

Convierte el árbol de Figma (en DSL compacto) en una lista tipada de componentes React.

**Input:** `cleaned_figma_nodes` (como DSL), `execution_plan.component_hints`
**Output:** `ui_components` (UIComponentList)
**Modelo:** Claude Sonnet

---

### 4. API Architect (Sonnet) -- condicional

Mapea componentes UI a endpoints OpenAPI. Se skipea si el planner determina que no hay spec.

**Input:** `ui_components`, `openapi_spec`
**Output:** `api_mappings` (APIMappingList)
**Modelo:** Claude Sonnet

---

### 5. Repo Architect (Sonnet) -- condicional

Escanea repo existente, detecta framework, patrones, convenciones. Se skipea si no hay repo target.

**Input:** `target_repo_path`, `ui_components`
**Output:** `repo_structure`, `insertion_map` (RepoInsertionMap)
**Modelo:** Claude Sonnet

---

### 6. Frontend Coder (Sonnet)

Genera código React/TypeScript completo usando la información acumulada.

**Input:** `ui_components`, `insertion_map`, `api_mappings`
**Output:** `generated_code` (GeneratedCode)
**Modelo:** Claude Sonnet

En retries (self-healing), recibe errores REALES de tsc/eslint + análisis de Codex.

---

### 7. Human Review (interrupt)

Pipeline se detiene aquí. El humano puede:
- Inspeccionar el código generado
- Modificar archivos antes de QA
- Abortar si el resultado no es satisfactorio

Usa `interrupt()` de LangGraph -- más flexible que `interrupt_before`.

---

### 8. Codex QA Validator

QA en dos capas:

**Capa 1 -- Tooling real (determinístico):**
- Escribe archivos a workspace temporal
- Ejecuta `npx tsc --noEmit` → errores de tipos reales
- Ejecuta `npx eslint` → errores de linting reales
- Si 0 errores → `QAReport(passed=True)` sin llamar a Codex

**Capa 2 -- Codex adversarial (solo si hay errores):**
- Recibe código + errores exactos del tooling
- Interpreta errores y produce suggestions accionables
- Output: `QAReport` (mismo schema Pydantic, compatible con self-healing)

---

### 9. File Writer

Escribe archivos físicamente al repo target o `./generated/`.

**Input:** `generated_code`, `insertion_map`, `target_repo_path`
**Output:** `written_files`
**Protección:** path traversal check con `str.startswith`

---

## OrchestratorState

TypedDict que fluye a través del pipeline:

```python
{
    # Inputs
    "figma_file_id": str,
    "openapi_spec": dict,
    "target_repo_path": str,
    "target_node_ids": list[str],

    # Planner output (NUEVO)
    "execution_plan": dict,          # ExecutionPlan serializado

    # Agent outputs
    "raw_figma_data": dict,
    "cleaned_figma_nodes": list[dict],
    "repo_structure": str,
    "insertion_map": dict,
    "ui_components": list[dict],
    "api_mappings": list[dict],
    "generated_code": dict,
    "written_files": list[dict],

    # QA / self-healing
    "qa_report": dict,
    "qa_history": list[dict],
    "retry_count": int,

    # Observability
    "errors": list[str],
    "current_node": str,
}
```

## Rutas Condicionales

### Guard 1: Después de figma_extractor
```python
if not state.get("cleaned_figma_nodes"):
    return END  # Sin datos → abortar
return "planner"
```

### Guard 2: Después de ui_analyst
```python
if not state.get("ui_components"):
    return END  # Sin componentes → abortar
# Fan-out basado en execution_plan
```

### Plan-based routing: Después de ui_analyst
```python
plan = state.get("execution_plan", {})
if plan.skip_api and plan.skip_repo:
    return "frontend_coder"
# else: fan-out a api_architect + repo_architect
```

### QA Loop: Después de codex_qa_validator
```python
if passed:
    return "file_writer"
if retry_count >= MAX_QA_RETRIES:
    return "file_writer"  # best-effort
return "frontend_coder"   # self-heal con errores reales
```

## Persistence y Checkpoints

**langgraph-checkpoint-sqlite** en `checkpoints.db`:
- Cada nodo completado se guarda automáticamente
- Thread ID identifica cada run
- `interrupt()` guarda estado antes de la pausa humana
- Resume con `python main.py resume --thread <id>`

## Observabilidad

**LangSmith** (tracing en la nube):
- Todas las llamadas a Claude/Codex se registran automáticamente
- Dashboard con tokens, latencia, costos por nodo
- Activar con `LANGCHAIN_TRACING_V2=true`

**Structured logging** (local):
- JSON logs con campos: `node_name`, `model`, `tokens_in`, `tokens_out`, `duration_ms`
- Configurar nivel con `--log-level DEBUG`

## Paralelización

`api_architect` y `repo_architect` corren en paralelo (fan-out de LangGraph):
- Ambos leen de `ui_components` (lectura, no escritura)
- Escriben a campos distintos del state (`api_mappings` vs `insertion_map`)
- `frontend_coder` espera a que ambos terminen (fan-in automático)
- Reduce latencia ~50% en esa fase del pipeline

---

Siguiente: [USAGE.md](USAGE.md) para ejemplos prácticos.
