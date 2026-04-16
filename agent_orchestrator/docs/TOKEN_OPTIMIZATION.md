# Optimización de consumo de tokens

## Diagnóstico: ¿por qué se acaban rápido los tokens?

### Problema raíz: el JSON de Figma no es token-friendly

| Métrica | Valor actual |
|---|---|
| JSON crudo de Figma (`raw_figma_data`) | ~2.4 M chars |
| JSON limpio (`cleaned_figma_nodes`) | ~751 K chars (69% reducción) |
| Truncado que llega al LLM (`ui_analyst`) | 400 K chars (truncado forzado) |
| Tokens estimados (400K chars) | **~100K–120K tokens** por llamada |

Un solo Figma file consume **100K+ tokens solo en el input** del `ui_analyst`. Si multiplicamos por los 7 nodos del grafo (varios re-envían datos acumulados), el pipeline completo puede consumir **300K–500K tokens** en una sola ejecución.

### Multiplicadores ocultos de tokens

1. **`json.dumps(indent=2)`** — Cada indentación y newline añade ~30-40% de caracteres extra vs JSON compacto.
2. **`raw_figma_data` se guarda en el state** — Persiste en `checkpoints.db` (SQLite) pero nunca se vuelve a usar después de `figma_extractor`.
3. **QA self-healing loop** — Cada retry del `frontend_coder` re-envía insertion_map + ui_components + api_mappings + qa_report. Con 3 retries = 4x el costo del coder.
4. **Full file download** — `/v1/files/{key}` descarga TODO el documento Figma, incluyendo páginas, frames y componentes que no se necesitan.
5. **Datos innecesarios en el JSON limpio** — Se conservan `x`, `y`, `width`, `height` de cada nodo (coordenadas absolutas), `effects` vacíos, y propiedades que no aportan a la generación de código.

---

## Plan de optimización (por fases)

### Fase 1: Quick Wins — esfuerzo bajo, impacto alto

> Estimación: reducir tokens en un **40-60%** sin cambiar la arquitectura.

#### ✅ 1.1 Eliminar `indent=2` de todos los `json.dumps()` — **IMPLEMENTADO**

**Solución aplicada:** función `_compact_json()` a nivel de módulo en `agents.py`.

```python
def _compact_json(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"))
```

Todos los agentes (api_architect, repo_architect, frontend_coder) usan esta función. Eliminadas 3 lambdas duplicadas.

**Impacto conseguido:** ~30% menos tokens en cada llamada LLM.

#### ✅ 1.2 No almacenar `raw_figma_data` en el state — **IMPLEMENTADO**

**Solución aplicada:** `agent_figma_extractor` solo guarda el conteo de nodos:

```python
return {
    "raw_figma_data": {"_nodes": total_nodes},   # antes: 2.4M chars
    "cleaned_figma_nodes": cleaned_nodes,
    ...
}
```

**Impacto:** checkpoints.db y snapshots de Studio mucho más ligeros.

#### 1.3 Limpieza más agresiva del JSON de Figma

**Archivo:** `config.py`, función `_extract_relevant_properties` y `_KEEP_KEYS`

Eliminar keys que no aportan a la generación de código:

```python
# Quitar de _KEEP_KEYS (innecesarios para generar React):
"x", "y",           # coordenadas absolutas — no útiles para CSS
"width", "height",  # el LLM debe usar auto-layout, no dimensiones fijas
"constraints",      # restricciones de Figma, no CSS
"layoutGrow",       # redundante si ya tenemos layoutMode
"blendMode",        # casi siempre "PASS_THROUGH"
"effects",          # raramente usado, y cuando sí, es verbose

# Agregar filtro de nodos vacíos:
# - TEXT nodes con characters="" → eliminar
# - RECTANGLE sin fills (spacers) → simplificar a {type:"spacer", w, h}
# - Componentes repetidos (instancias) → solo mantener la primera
```

**Impacto estimado:** Reduce JSON limpio de 751K → ~300K chars. El truncado de 400K ya no sería necesario.

#### 1.4 Usar Figma Nodes API en vez de File API

**Archivo:** `agents.py`, función `agent_figma_extractor`

```python
# ANTES — descarga TODO el documento:
url = f"{FIGMA_API_BASE}/files/{state['figma_file_id']}"

# DESPUÉS — descarga solo los frames específicos:
node_ids = state.get("target_node_ids", [])  # e.g. ["1:5373"]
if node_ids:
    ids_param = ",".join(node_ids)
    url = f"{FIGMA_API_BASE}/files/{state['figma_file_id']}/nodes?ids={ids_param}"
else:
    url = f"{FIGMA_API_BASE}/files/{state['figma_file_id']}"
```

**Impacto:** Si el usuario solo necesita un frame (e.g., "Desktop"), el JSON baja de 2.4M → ~200-400K chars. Requiere que el usuario especifique `target_node_ids` (extraíbles del URL de Figma).

---

### Fase 2: Cambios arquitectónicos — esfuerzo medio

> Estimación: reducir tokens en un **70-80%** total.

#### 2.1 Extracción en dos pasos (shallow → deep)

**Nuevo flujo:**

```
figma_extractor_shallow  →  user selects frames  →  figma_extractor_deep  →  ...
```

**Paso 1 (shallow):** Descarga el file completo pero solo extrae la estructura de primer nivel:
```json
{
  "pages": [
    {"id": "0:1", "name": "Pre reserva", "frames": [
      {"id": "1:5373", "name": "Desktop", "children_count": 47},
      {"id": "1:6420", "name": "Mobile", "children_count": 38}
    ]}
  ]
}
```
Costo: ~500 tokens (vs 100K+).

**Paso 2 (deep):** El usuario selecciona qué frame(s) procesar. Solo se descarga el subárbol seleccionado con `/v1/files/{key}/nodes?ids=1:5373`.

#### 2.2 Convertir JSON a formato compacto (DSL)

En vez de enviar JSON verboso al LLM, convertir a un formato de texto plano optimizado:

```
# ANTES (JSON — ~180 tokens por componente):
{"id":"1:5373","name":"Frame 456","type":"FRAME","properties":{"layoutMode":"HORIZONTAL","itemSpacing":12,"paddingLeft":16,"paddingRight":16,"fills_hex":["#ffffff"],"fontSize":14,"fontWeight":"400","fontFamily":"Nunito"},"children":[...]}

# DESPUÉS (DSL — ~60 tokens por componente):
FRAME "Frame 456" horizontal gap=12 px=16 bg=#fff
  TEXT "Opera Tower" nunito/14/400 #616161
  TEXT "Apartamento BP13" inter/14/600 #616161
  TEXT "$295,000" inter/20/700 #00b66b
```

**Implementación:** Nueva función `figma_to_dsl(cleaned_nodes) -> str` en `config.py`.
**Impacto:** Reduce tokens por ~65% sin perder información semántica.

#### 2.3 Usar Figma Images API como complemento visual

```python
# Renderizar frames como PNG vía API:
url = f"{FIGMA_API_BASE}/images/{file_id}?ids={node_ids}&format=png&scale=2"
```

Enviar la imagen + DSL compacto al LLM. El modelo "ve" el diseño y usa los tokens del DSL solo para valores exactos (colores, spacing, fonts).

**Costo comparativo:**
- Imagen PNG de un frame: ~1K-2K tokens (visión)
- DSL de ese frame: ~5K tokens
- JSON de ese frame: ~50K tokens

#### 2.4 Context Cache para Figma (Gemini)

**Archivo:** `cache.py` — extender `RepoCacheManager` para cachear también el Figma JSON.

```python
# El ui_analyst y frontend_coder podrían compartir el mismo cache:
llm = figma_cache.get_llm(
    content=figma_dsl,
    system_instruction=_UI_ANALYST_SYSTEM,
    model="gemini-1.5-flash-001",  # -001 requerido para cache
    temperature=0.1,
)
```

**Restricción:** Context Cache requiere modelos con sufijo `-001`. TTL mínimo 1h. Solo rentable si se invoca múltiples veces en la misma hora.

---

### Fase 3: Optimizaciones avanzadas — esfuerzo alto

> Estimación: llevar el consumo total a **<50K tokens** por pipeline run.

#### 3.1 Procesamiento por componentes (chunking)

En vez de enviar TODO al `frontend_coder`, procesar componente por componente:

```
ui_components: [NavBar, PropertyCard, ReservationForm]

# Llamada 1: generate(NavBar)     → ~5K tokens
# Llamada 2: generate(PropertyCard) → ~8K tokens
# Llamada 3: generate(ReservationForm) → ~12K tokens
# Total: ~25K tokens vs ~100K de una sola llamada
```

**Ventajas:**
- Cada llamada es pequeña y precisa
- Si falla un componente, solo se re-genera ese
- El QA loop es por componente, no por todo el codebase

**Desventaja:** Más llamadas API (pero cada una más barata).

#### 3.2 Token budgeting por agente

Agregar un sistema de presupuesto de tokens:

```python
# config.py
TOKEN_BUDGET = {
    "figma_extractor": 0,            # no usa LLM
    "ui_analyst": 30_000,            # máximo input+output
    "api_architect": 20_000,
    "repo_architect": 15_000,
    "frontend_coder": 50_000,        # el más costoso
    "qa_validator": 30_000,
    "total_pipeline": 200_000,       # presupuesto total
}
```

Cada agente verifica antes de llamar al LLM si hay presupuesto disponible. Si no, loguea una advertencia y aplica estrategias de reducción (truncar, comprimir, saltar).

#### 3.3 Modelo híbrido: Flash para todo excepto código

Actualmente el pipeline usa Pro para el coder y Flash para lo demás. Considerar:

| Agente | Modelo actual | Modelo optimizado | Ahorro |
|---|---|---|---|
| ui_analyst | Flash | Flash 8B (Lite) | 50% costo |
| api_architect | Flash | Flash 8B (Lite) | 50% costo |
| repo_architect | Flash (con cache) | Flash 8B (Lite) | 50% costo |
| frontend_coder | Pro (retries 0-1) | Flash (todos) | 70% costo |
| qa_validator | Flash | Flash 8B (Lite) | 50% costo |

> Gemini 1.5 Flash 8B es ~50% más barato que Flash estándar y suficiente para tareas de extracción/clasificación.

---

## Resumen de impacto estimado

| Fase | Esfuerzo | Reducción tokens | Tokens por run |
|---|---|---|---|
| Actual | — | — | ~400K–500K |
| Fase 1 | 1-2 horas | 40-60% | ~200K–250K |
| Fase 2 | 4-8 horas | 70-80% | ~80K–120K |
| Fase 3 | 1-2 días | 85-90% | ~40K–60K |

## Orden recomendado de implementación

| # | Tarea | Estado | Esfuerzo | Impacto |
|---|---|---|---|---|
| 1.1 | Eliminar `indent=2` (compact JSON) | ✅ Hecho | — | ~30% menos tokens |
| 1.2 | No guardar raw_figma_data | ✅ Hecho | — | checkpoints más ligeros |
| 1.3 | Limpieza más agresiva del JSON | Pendiente | 30 min | gran impacto |
| 1.4 | Figma Nodes API | Pendiente | 30 min | evita descargar todo |
| 2.2 | DSL compacto | Pendiente | 2-3h | transformación fundamental |
| 2.1 | Extracción shallow → deep | Pendiente | 1-2h | UX mejorada |
| 2.3 | Figma Images API + visión | Pendiente | 2h | reduce JSON drásticamente |
| 3.1 | Procesamiento por componentes | Pendiente | 4-6h | refactor mayor |
