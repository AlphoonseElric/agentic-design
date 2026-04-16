# FigmAPI Orchestrator -- Overview

Convierte un archivo de Figma en código Next.js production-ready e inyecta los archivos directamente en un repositorio existente.

---

## Stack

| Capa | Tecnología |
|------|-----------|
| Orquestación | LangGraph 0.3+ con interrupt() y fan-out |
| Planning | Claude Opus (decide estrategia del pipeline) |
| Análisis y código | Claude Sonnet (extracción, mapping, generación) |
| QA / Validación | tsc + eslint + OpenAI Codex (adversarial review) |
| API diseño | Figma REST API v1 |
| Schemas | Pydantic v2 |
| Salida | Next.js 14 App Router + TypeScript + Tailwind + Lucide |
| Persistencia | SQLite (checkpoints) via langgraph-checkpoint-sqlite |
| Observabilidad | LangSmith (trazas en nube) + structured JSON logging |

---

## Estructura de archivos

```
figmapi_orchestrator/
├── config.py           → Settings (Pydantic), esquemas de datos, limpieza de Figma JSON
├── agents.py           → Lógica de cada nodo del grafo (funciones puras)
├── cache.py            → Prompt caching manager
├── graph.py            → Construcción del grafo, aristas condicionales, persistencia
├── studio_graph.py     → Entrypoint para LangGraph Studio (wrapper de graph.py)
├── main.py             → CLI (run / resume / list-threads / export)
├── langgraph.json      → Configuración de LangGraph Studio
├── requirements.txt
├── .env.example        → Variables de entorno requeridas
├── tasks/              → Planes de trabajo y roadmap
│   ├── README.md
│   ├── PLAN_A_model_migration.md
│   ├── PLAN_B_codex_qa.md
│   └── PLAN_C_langgraph_observability.md
└── docs/               → Esta documentación
```

---

## Quickstart -- CLI

```bash
# 1. Activar entorno e instalar dependencias
cd figmapi_orchestrator
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# 2. Configurar secrets
cp .env.example .env
# → Editar .env con FIGMA_TOKEN, ANTHROPIC_API_KEY, OPENAI_API_KEY

# 3. Ejecutar
python main.py run \
  --figma-id TU_FILE_ID \
  --spec openapi.json \
  --thread sprint-01 \
  --repo-path /ruta/a/tu/proyecto   # opcional
```

---

## Quickstart -- LangGraph Studio (interfaz visual)

LangGraph Studio permite visualizar el grafo, inspeccionar el estado en cada nodo y reanudar pipelines pausados desde una UI web.

```bash
./start-studio.sh

# O manualmente:
source .venv/bin/activate
langgraph dev
```

> Ver [LANGSMITH_STUDIO.md](LANGSMITH_STUDIO.md) para configuración completa de Studio y LangSmith.

---

## Comandos CLI

| Comando | Descripción |
|---------|------------|
| `run --figma-id X --spec Y --thread Z` | Inicia un nuevo pipeline (pausa antes de QA) |
| `run ... --auto` | Pipeline completo sin pausa humana |
| `run ... --repo-path /ruta` | Inyecta código directamente en un repo existente |
| `run ... --node-ids "1:5373,1:6420"` | Extrae solo nodos específicos (ahorro de tokens) |
| `resume --thread Z` | Reanuda desde el breakpoint de QA |
| `list-threads` | Muestra todos los hilos guardados en SQLite |
| `export --thread Z --output ./dir` | Escribe los archivos generados a disco |

---

## Variables de entorno

| Variable | Requerida | Default | Descripción |
|----------|-----------|---------|------------|
| `FIGMA_TOKEN` | Sí | -- | Personal access token de Figma |
| `ANTHROPIC_API_KEY` | Sí | -- | API key de Anthropic (Claude Opus/Sonnet) |
| `OPENAI_API_KEY` | Sí | -- | API key de OpenAI (Codex QA) |
| `CLAUDE_MODEL_PLANNER` | No | `claude-opus-4-6` | Modelo para el planner |
| `CLAUDE_MODEL_WORKER` | No | `claude-sonnet-4-6` | Modelo para análisis y código |
| `CODEX_MODEL` | No | `codex-mini-latest` | Modelo para QA adversarial |
| `MAX_QA_RETRIES` | No | `3` | Reintentos del self-healing loop |
| `CHECKPOINTS_DB` | No | `checkpoints.db` | Ruta de la base de datos SQLite |
| `LANGCHAIN_TRACING_V2` | No | `false` | `true` para activar trazas en LangSmith |
| `LANGCHAIN_API_KEY` | No | -- | API key de LangSmith |
| `LANGCHAIN_PROJECT` | No | `figmapi` | Nombre del proyecto en LangSmith |

---

## Flujo resumido

```
Input: Figma File ID + OpenAPI spec (opcional) + ruta del repo (opcional)
         ↓
1. Figma Extractor   → obtiene y limpia el árbol de nodos JSON
2. Planner (Opus)    → analiza inputs, decide qué nodos ejecutar
3. UI Analyst        → extrae lista tipada de componentes React
4. API Architect     → mapea endpoints OpenAPI a componentes [condicional]
5. Repo Architect    → escanea el repo destino, produce Insertion Map [condicional]
   (4 y 5 corren en paralelo cuando ambos están activos)
6. Frontend Coder    → genera código Next.js/TS usando la información acumulada
   ⏸ [Human review]
7. Codex QA          → tsc + eslint + Codex adversarial; si falla, vuelve al paso 6
8. File Writer       → escribe los archivos en el repo destino
         ↓
Output: Archivos .tsx/.ts escritos en las rutas exactas del repo
```
