# Guía de optimización de costos

Tres capas de optimización que se pueden activar/desactivar sin afectar la lógica del pipeline.

---

## 1. Limpieza agresiva del JSON de Figma

**Dónde**: `config.py` -> `_extract_relevant_properties()`
**Cuándo se aplica**: `agent_figma_extractor`, antes de enviar datos al `ui_analyst`

### Qué se elimina

| Categoría | Claves eliminadas | Por qué |
|-----------|------------------|---------|
| Geometría vectorial | `vectorPaths`, `strokeGeometry`, `fillGeometry` | SVG paths crudos, inútiles para código |
| Coordenadas absolutas | `absoluteBoundingBox`, `absoluteRenderBounds` | El layout relativo es suficiente |
| Prototyping | `reactions`, `transitionNodeID`, `transitionDuration` | No se traduce a código |
| Metadatos de plugins | `pluginData`, `sharedPluginData` | Basura de terceros |
| Variantes complejas | `componentPropertyDefinitions`, `boundVariables` | Muy verboso, bajo signal |
| Estilos por carácter | `characterStyleOverrides`, `styleOverrideTable` | Arrays masivos en textos largos |

### Simplificación de fills

```
Antes: [{"type":"SOLID","color":{"r":0.239,"g":0.478,"b":0.996,"a":1},"opacity":1,...}]
Después: ["#3d7afe"]
```

### DSL compacto

El `figma_nodes_to_dsl()` convierte el árbol JSON a un DSL de texto plano:

```
FRAME "NavBar" horizontal gap=12 px=16 bg=#fff
  TEXT "Home" inter/14/600 #424242
  TEXT "About" inter/14/600 #424242
```

**Resultado**: reducción del 70-80% en tokens de input al `ui_analyst`.

---

## 2. Modelo correcto para cada tarea

### Asignación de modelos

| Nodo | Modelo | Tokens input aprox. | Tokens output aprox. | Costo estimado |
|------|--------|--------------------|--------------------|---------------|
| planner | Claude Opus | ~5K | ~500 | $0.08 |
| ui_analyst | Claude Sonnet | ~30K (DSL) | ~3K | $0.12 |
| api_architect | Claude Sonnet | ~5K | ~2K | $0.03 |
| repo_architect | Claude Sonnet | ~10K | ~2K | $0.05 |
| frontend_coder | Claude Sonnet | ~15K | ~10K | $0.18 |
| codex_qa | Codex | ~15K | ~2K | Verificar pricing |

### Pricing de referencia (Anthropic, abril 2025)

| Modelo | Input | Output |
|--------|-------|--------|
| Claude Opus | $15 / 1M tokens | $75 / 1M tokens |
| Claude Sonnet | $3 / 1M tokens | $15 / 1M tokens |

### Optimización: Opus solo planifica

Opus es 5x más caro que Sonnet. Por eso se usa SOLO para el planner (una llamada, ~500 tokens de output). Todo el trabajo pesado (análisis, código) lo hace Sonnet.

**Pipeline típico estimado:** ~$0.50 - $1.00 por run completo (archivo Figma mediano).

---

## 3. QA con tooling real -- ahorro en retries

### Antes (Gemini LLM-only QA)

```
Problema: LLM alucinaba errores o no los detectaba
Resultado: 2-3 retries promedio, cada uno = otra llamada al coder
Costo extra: ~$0.36 por retry (Sonnet coder)
```

### Después (tsc + eslint + Codex)

```
tsc --noEmit detecta errores de tipos REALES → 0 falsos positivos
eslint detecta problemas de linting REALES → 0 falsos positivos
Codex interpreta errores + sugiere fixes exactos

Resultado esperado: 0-1 retries promedio
Ahorro: ~$0.36-$0.72 por run (menos llamadas al coder)
```

### Cortocircuito inteligente

Si `tsc` y `eslint` pasan sin errores → no se llama a Codex en absoluto.
Esto significa que en el caso ideal, QA cuesta $0 en API calls.

---

## 4. Nodos condicionales -- no desperdiciar llamadas

El planner (Opus) decide qué nodos ejecutar:

| Escenario | Nodos que se skipean | Ahorro |
|-----------|---------------------|--------|
| Sin OpenAPI spec | `api_architect` | ~$0.03 |
| Sin repo target | `repo_architect` | ~$0.05 |
| Diseño simple (1-2 componentes) | Podría reducir retries | Variable |

---

## 5. Paralelización -- ahorro de tiempo, no de dinero

`api_architect` y `repo_architect` corren en paralelo.
No ahorra tokens pero reduce latencia ~50% en esa fase.

---

## Resumen de costos por escenario

### Escenario 1: Archivo Figma mediano, con repo y spec

```
planner:           $0.08
ui_analyst:        $0.12
api_architect:     $0.03
repo_architect:    $0.05
frontend_coder:    $0.18
codex_qa:          ~$0.05 (si hay errores) o $0 (si pasa limpio)
                   ─────
Total estimado:    ~$0.46 - $0.51
```

### Escenario 2: Sin spec, sin repo (diseño standalone)

```
planner:           $0.08
ui_analyst:        $0.12
api_architect:     SKIP ($0)
repo_architect:    SKIP ($0)
frontend_coder:    $0.18
codex_qa:          ~$0.05
                   ─────
Total estimado:    ~$0.43
```

### Escenario 3: Con 1 retry de self-healing

```
Escenario 1 +
frontend_coder retry: $0.18
codex_qa retry:       ~$0.05
                      ─────
Total estimado:       ~$0.74
```

---

## Ajustes de configuración

```env
# Modelos (cambiar si quieres experimentar con otros)
CLAUDE_MODEL_PLANNER=claude-opus-4-6
CLAUDE_MODEL_WORKER=claude-sonnet-4-6
CODEX_MODEL=codex-mini-latest

# Retries (menos retries = menos costo, pero menor calidad)
MAX_QA_RETRIES=3

# Codex timeout (si expira, QA se basa solo en tooling)
CODEX_TIMEOUT_SECONDS=30
```
