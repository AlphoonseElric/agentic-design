# FigmAPI Orchestrator

Convierte **diseños de Figma en código React/Next.js funcional** mediante agentes de IA. El pipeline automatizado extrae componentes, analiza la interfaz, genera código y lo integra en tu repositorio existente.

## Quick Start

```bash
# 1. Clonar y configurar entorno
cd figmapi_orchestrator
python -m venv .venv
source .venv/bin/activate  # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# 2. Configurar credenciales (.env)
cp .env.example .env
# Editar .env con:
# - FIGMA_TOKEN (de https://www.figma.com/settings)
# - ANTHROPIC_API_KEY (de https://console.anthropic.com)
# - OPENAI_API_KEY (de https://platform.openai.com)

# 3. Ejecutar pipeline
python main.py run \
  --figma-id <FILE_ID> \
  --spec openapi.json \
  --thread my-first-run

# 4. Revisar código generado
# El pipeline pausa para revisión manual. Inspecciona y luego:
python main.py resume --thread my-first-run
```

## Características

- **Extracción automática** de diseños Figma (componentes, layouts, estilos)
- **Planning inteligente** con Claude Opus -- decide qué pasos ejecutar según los inputs
- **Generación de código** React + TypeScript con Claude Sonnet
- **QA con tooling real** -- tsc + eslint + revisión adversarial con Codex
- **Integración en repo existente** (detección de patrones, convenciones)
- **Self-healing loop** -- Codex identifica errores reales, Sonnet los corrige
- **Human-in-the-loop** -- pausa para revisión manual antes de QA
- **Resumible** -- guarda checkpoints en SQLite, continúa en cualquier momento
- **Paralelización** -- api_architect y repo_architect corren en paralelo

## Stack Tecnológico

| Capa | Tecnología |
|------|-----------|
| Planning | Claude Opus (razonamiento, estrategia) |
| Análisis y código | Claude Sonnet (extracción, mapping, generación) |
| QA / Validación | tsc + eslint + OpenAI Codex (adversarial review) |
| Orquestación | LangGraph 0.3+ con interrupt() y fan-out |
| Schemas | Pydantic v2 |
| Persistencia | SQLite (checkpoints) |
| Observabilidad | LangSmith + structured JSON logging |
| API diseño | Figma REST API v1 |
| Output | Next.js 14 App Router + TypeScript + Tailwind + Lucide |

## Pipeline

```
START
  |
figma_extractor --- (no data? -> END)
  |
planner (Opus) --- decide qué nodos ejecutar
  |
ui_analyst (Sonnet) --- (no components? -> END)
  |
  +-----[paralelo]-----+
  |                     |
api_architect       repo_architect
  (Sonnet)            (Sonnet)
  |                     |
  +------[fan-in]------+
  |
frontend_coder (Sonnet)
  |
[human review -- interrupt()]
  |
codex_qa_validator (tsc + eslint + Codex)
  |
  +- PASS -> file_writer -> END
  +- FAIL + retries left -> frontend_coder (self-heal)
  +- FAIL + max retries -> file_writer (best-effort)
```

## Estructura del Proyecto

```
figmapi_orchestrator/
├── main.py               # CLI entry point
├── graph.py              # Orquestación LangGraph (nodos, edges, persistence)
├── agents.py             # Agentes del pipeline (funciones puras)
├── config.py             # Schemas Pydantic, Settings, limpieza Figma JSON
├── cache.py              # Context caching (Anthropic prompt caching)
├── studio_graph.py       # Entrypoint para LangGraph Studio
├── langgraph.json        # Config de LangGraph Studio
├── requirements.txt      # Dependencias Python
├── .env.example          # Template de variables de entorno
├── tasks/                # Planes de trabajo y roadmap
│   ├── README.md         # Roadmap general
│   ├── PLAN_A_model_migration.md
│   ├── PLAN_B_codex_qa.md
│   └── PLAN_C_langgraph_observability.md
└── docs/                 # Documentación
    ├── GETTING_STARTED.md
    ├── ARCHITECTURE.md
    ├── OVERVIEW.md
    ├── USAGE.md
    ├── COST_GUIDE.md
    └── MERMAID_DIAGRAM.md
```

## Comandos CLI

```bash
# Ejecutar pipeline completo (pausa antes de QA)
python main.py run --figma-id <ID> --spec spec.json --thread run-01

# Extraer solo nodos específicos (80-90% menos tokens)
python main.py run --figma-id <ID> --spec spec.json \
  --thread run-01 --node-ids "1:5373,1:6420"

# Escribir directamente en tu repo
python main.py run --figma-id <ID> --spec spec.json \
  --thread run-01 --repo-path /path/to/nextjs-app

# Modo automático (sin pausa manual)
python main.py run --figma-id <ID> --spec spec.json \
  --thread run-01 --auto

# Reanudar un run pausado
python main.py resume --thread run-01

# Listar todos los runs guardados
python main.py list-threads

# Exportar código a carpeta custom
python main.py export --thread run-01 --output ./output
```

## Requisitos

- **Python 3.11+**
- **Node.js 18+** (para QA: tsc, eslint)
- **Figma token** (personal access token)
- **Anthropic API key** (para Claude Opus/Sonnet)
- **OpenAI API key** (para Codex QA)
- **OpenAPI spec** de tu backend (opcional -- el planner adapta el pipeline)

## Documentación

- [GETTING_STARTED.md](docs/GETTING_STARTED.md) -- Instalación y configuración detallada
- [ARCHITECTURE.md](docs/ARCHITECTURE.md) -- Cómo funciona el pipeline internamente
- [OVERVIEW.md](docs/OVERVIEW.md) -- Vista general del proyecto
- [USAGE.md](docs/USAGE.md) -- Ejemplos de uso y opciones avanzadas
- [COST_GUIDE.md](docs/COST_GUIDE.md) -- Optimización de costos por modelo
- [MERMAID_DIAGRAM.md](docs/MERMAID_DIAGRAM.md) -- Diagrama visual del flujo

## Roadmap

Ver [tasks/README.md](tasks/README.md) para el plan de trabajo detallado.

## Licencia

MIT
