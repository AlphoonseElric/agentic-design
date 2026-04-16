# LangGraph Studio y LangSmith — Guía de uso

Dos herramientas complementarias para desarrollar y depurar el pipeline:

| Herramienta | Propósito | Acceso |
|---|---|---|
| **LangGraph Studio** | UI visual del grafo, estado nodo a nodo, replay | Local (`localhost:2024`) |
| **LangSmith** | Trazas de LLM en nube, latencia, costos, debugging | `smith.langchain.com` |

---

## LangGraph Studio

### Qué es

LangGraph Studio es una interfaz web que muestra el grafo en tiempo real: qué nodo está ejecutándose, qué contiene el estado antes y después de cada nodo, y permite reanudar pipelines pausados en el breakpoint sin salir del navegador.

### Requisitos

- Python **3.11 o superior** (el proyecto usa `.venv313/` con Python 3.13)
- `langgraph-cli[inmem]` instalado en ese entorno
- `langgraph-checkpoint-sqlite` instalado

```bash
# Verificar que el entorno tiene todo
source .venv313/bin/activate
pip show langgraph-cli langgraph-checkpoint-sqlite
```

### Arrancar Studio

```bash
# Opción A — script incluido
./start-studio.sh

# Opción B — manual
source .venv313/bin/activate
cd figmapi_orchestrator/
langgraph dev
```

La terminal mostrará una URL similar a:

```
Ready!
- API: http://127.0.0.1:2024
- Docs: http://127.0.0.1:2024/docs
- LangGraph Studio: https://smith.langchain.com/studio/?baseUrl=http://127.0.0.1:2024
```

Abre la última URL en Chrome. Studio se conecta al servidor local y carga el grafo `figmapi_orchestrator`.

### Cómo ejecutar el pipeline desde Studio

1. En la barra lateral izquierda selecciona el grafo **figmapi_orchestrator**.
2. Pulsa **New Run** (o el botón `+`).
3. Rellena el input JSON del estado inicial:

```json
{
  "figma_file_id": "TU_FILE_ID",
  "openapi_spec": {},
  "target_repo_path": "/ruta/opcional/al/repo",
  "target_node_ids": []
}
```

4. Pulsa **Submit**. Verás cada nodo iluminarse en verde conforme avanza.
5. El grafo se detendrá antes de `qa_validator` (breakpoint configurado).
6. Inspecciona el estado — especialmente `generated_code` — en el panel derecho.
7. Pulsa **Continue** para reanudar hacia QA.

### Cómo funciona internamente

`studio_graph.py` expone la variable `graph` a nivel de módulo compilada **sin checkpointer**. Studio inyecta su propio checkpointer en memoria en tiempo de ejecución.

`langgraph.json` (en la raíz del proyecto) apunta a ese archivo y carga `.env` automáticamente:

```json
{
  "dependencies": ["."],
  "graphs": {
    "figmapi_orchestrator": "./studio_graph.py:graph"
  },
  "env": ".env"
}
```

> **Nota**: el CLI de producción (`main.py` + `graph.py`) sigue usando `SqliteSaver` para persistencia real entre sesiones. Studio y el CLI son independientes.

### Solución de problemas frecuentes

| Error | Causa | Solución |
|---|---|---|
| `Python 3.11 or higher required` | Usando `.venv/` con Python 3.9 | Activar `.venv313/` |
| `[Errno 48] Address already in use` | Puerto 2024 ocupado | `lsof -ti:2024 \| xargs kill -9` |
| `Connection failed` en Studio UI | Servidor no arrancado | Ejecutar `langgraph dev` primero |
| `No module named 'langgraph.checkpoint.sqlite'` | Falta paquete | `pip install langgraph-checkpoint-sqlite` |
| Protobuf conflict | Mezcla de SDK antiguo y nuevo | Ver nota sobre `google-generativeai` abajo |

#### Nota: SDK de Gemini

El proyecto usa **exclusivamente** el nuevo SDK unificado `google-genai`:

```python
from google import genai          # correcto
# NO: import google.generativeai  # SDK antiguo — eliminado
```

Si aparecen conflictos de `protobuf`, verificar que `google-generativeai` **no está instalado**:

```bash
pip show google-generativeai  # debe dar "not found"
pip install "google-genai>=1.0" "protobuf>=6.32"
```

---

## LangSmith

### Qué es

LangSmith es la plataforma de observabilidad de LangChain. Registra automáticamente cada llamada LLM del pipeline: prompt completo, respuesta, latencia, tokens consumidos y coste estimado. Indispensable para detectar qué agente consume más tokens o qué prompts producen errores.

### Configuración (5 minutos)

#### 1. Crear cuenta y API key

1. Ve a [smith.langchain.com](https://smith.langchain.com) y crea una cuenta gratuita.
2. En **Settings → API Keys**, genera una nueva key.
3. Copia la key — solo se muestra una vez.

#### 2. Añadir variables al `.env`

```env
# LangSmith — trazas automáticas de todos los agentes
LANGCHAIN_TRACING_V2=true
LANGCHAIN_API_KEY=ls__xxxxxxxxxxxxxxxxxxxxxxxx
LANGCHAIN_PROJECT=figmapi                    # nombre del proyecto en Smith
```

> Estas variables son leídas automáticamente por `langchain-core`. No hace falta modificar ningún archivo Python.

#### 3. Ejecutar el pipeline normalmente

```bash
python main.py run --figma-id X --spec openapi.json --thread test-01
```

Cada llamada LLM aparecerá en `smith.langchain.com/o/TU_ORG/projects/p/figmapi` en tiempo real.

### Qué ver en LangSmith

#### Vista de runs

Cada ejecución del pipeline aparece como un **run** padre con subruns anidados, uno por agente:

```
figmapi_orchestrator (run padre)
  ├── figma_extractor       (sin LLM — no aparece traza de modelo)
  ├── ui_analyst            → traza Flash: prompt, tokens, latencia
  ├── api_architect         → traza Flash
  ├── repo_architect        → traza Flash (con cache hit/miss)
  ├── frontend_coder        → traza Pro / Flash según retry
  ├── qa_validator          → traza Flash temperature=0
  └── file_writer           (sin LLM)
```

#### Métricas útiles

| Métrica | Dónde encontrarla | Para qué sirve |
|---|---|---|
| Total tokens | Panel del run padre | Control de costos |
| Latencia por agente | Timeline del run | Detectar cuellos de botella |
| Prompt completo | Click en subrun → Input | Verificar que el contexto llega bien |
| Respuesta del LLM | Click en subrun → Output | Depurar outputs mal formateados |
| Error trace | Runs con estado `error` | Ver el traceback completo |

#### Filtros útiles

- **`project:figmapi`** — ver solo runs de este proyecto
- **`status:error`** — ver solo ejecuciones fallidas
- **`name:agent_frontend_coder`** — ver todas las llamadas del coder

### LangSmith + Studio juntos

LangGraph Studio y LangSmith funcionan en paralelo sin configuración extra. Si `LANGCHAIN_TRACING_V2=true` está en `.env`, cada run que lances desde Studio también aparece en LangSmith con el mismo thread ID.

```
Studio (visual)          LangSmith (datos)
  Run ID: abc123    →    Run abc123: 47k tokens, 12s, $0.003
```

Esto permite usar Studio para inspeccionar el estado del grafo y LangSmith para analizar el consumo de tokens del mismo run.

### Desactivar trazas temporalmente

```env
# Comentar o eliminar estas líneas en .env:
# LANGCHAIN_TRACING_V2=true
# LANGCHAIN_API_KEY=ls__xxx
```

O pasar la variable en el comando:

```bash
LANGCHAIN_TRACING_V2=false python main.py run ...
```

---

## Referencias

- [LangGraph Studio docs](https://langchain-ai.github.io/langgraph/concepts/langgraph_studio/)
- [LangSmith docs](https://docs.smith.langchain.com/)
- [langgraph-cli PyPI](https://pypi.org/project/langgraph-cli/)
