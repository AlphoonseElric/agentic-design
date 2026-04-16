# Usage Guide — FigmAPI Orchestrator

Ejemplos prácticos y casos de uso comunes.

## Básico: Tu Primer Run

### 1. Extracto solo el archivo completo

```bash
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread primer-run
```

El pipeline extrae TODO el archivo Figma, genera código, y pausa antes del QA.

### 2. Revisar el código generado

En este punto, el código está en memoria. Puedes:
- Ver el estado en `checkpoints.db`
- Hacer introspección del pipeline
- Tomar una decisión: continuar o abortar

### 3. Continuar al QA

```bash
python main.py resume --thread primer-run
```

QA valida el código. Si todo está bien, escribe archivos a `./generated/`.

---

## Avanzado: Extracción Parcial (Node IDs)

**Problema:** Tu archivo Figma tiene 200 componentes, solo necesitas 5.

**Solución:** Usa `--node-ids` para extraer solo los que quieres.

### ¿Cómo obtener node IDs?

1. Abre tu diseño en Figma
2. Haz clic derecho en un componente
3. "Copy link" (copia la URL)
4. La URL contiene: `?node-id=1:5373`
5. El valor `1:5373` es lo que necesitas

### Comando

```bash
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread run-parcial \
  --node-ids "1:5373,1:6420,2:1234"
```

**Ventajas:**
- 80-90% más pequeño que archivo completo
- Tokens reducidos significativamente
- Más rápido

---

## Avanzado: Integración en Repo Existente

**Problema:** Tienes un Next.js app, quieres que el código generado se integre respetando convenciones.

**Solución:** Usa `--repo-path` para que el pipeline escanee tu repo.

### Comando

```bash
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread run-repo \
  --repo-path /Users/tu-usuario/mi-nextjs-app
```

### Qué sucede

1. **Repo Architect** escanea `/Users/tu-usuario/mi-nextjs-app`:
   - Detecta framework (Next.js)
   - Identifica estructura (`src/components`, `app/`, etc)
   - Extrae convenciones (PascalCase, Tailwind, imports)

2. **Frontend Coder** genera código respetando:
   - Ubicaciones de carpetas
   - Style de imports (`@/components`)
   - Convenciones de naming
   - Sistema de styling (Tailwind, CSS modules, etc)

3. **File Writer** escribe archivos directamente en tu repo:
   ```
   /Users/tu-usuario/mi-nextjs-app/
   ├── src/components/
   │   ├── Button.tsx        ← Generado
   │   ├── Card.tsx          ← Generado
   │   └── ...
   └── app/
       ├── page.tsx
       └── dashboard/
           └── page.tsx      ← Generado
   ```

---

## Avanzado: Modo Completamente Automático

**Problema:** Confías en el pipeline y no quieres esperar para reviews.

**Solución:** Usa `--auto` para saltar el breakpoint.

```bash
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread run-auto \
  --auto
```

El pipeline corre de principio a fin sin pausas:
1. Extracción
2. Análisis
3. QA automático (con self-healing si falla)
4. Escritura de archivos
5. ✓ Listo

---

## Combinación: Node IDs + Repo + Auto

```bash
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread run-combo \
  --node-ids "1:5373,1:6420" \
  --repo-path /Users/tu-usuario/mi-nextjs-app \
  --auto
```

Extrae solo componentes específicos, respeta convenciones, y corre automáticamente.

---

## Gestionar Runs

### Listar todos los runs

```bash
python main.py list-threads
```

Output:
```
Thread ID                            Latest Checkpoint
--------------------------------------------------------------
primer-run                           checkpoint-001
run-parcial                          checkpoint-002
run-repo                             checkpoint-003
run-combo                            checkpoint-004
```

### Reanudar un run pausado

```bash
python main.py resume --thread primer-run
```

Continúa desde donde se pausó (antes del QA).

### Reanudar un run de hace días

```bash
python main.py resume --thread run-repo
```

Aunque hayan pasado días, el checkpoint se preserva en `checkpoints.db`. LangGraph continúa desde donde lo dejaste.

### Exportar código a carpeta personalizada

```bash
python main.py export --thread primer-run --output ~/Desktop/generated-code
```

Copia todos los archivos generados a `~/Desktop/generated-code/`.

---

## Debugging

### Ver logs detallados

```bash
python main.py --log-level DEBUG run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread debug-run
```

Output con timestamps y detalles de cada nodo.

### Log levelse

- `DEBUG` — Logs de todo (muy verboso)
- `INFO` — Info general (default)
- `WARNING` — Solo warnings y errores
- `ERROR` — Solo errores

### Inspeccionar estado en breakpoint

Cuando el pipeline pausa en el breakpoint, puedes escribir un script para ver qué se generó:

```python
from langgraph.checkpoint.sqlite import SqliteSaver
from graph import build_graph

checkpointer = SqliteSaver.from_conn_string("checkpoints.db")
graph = build_graph(checkpointer)

config = {"configurable": {"thread_id": "primer-run"}}
snapshot = graph.get_state(config)
state = snapshot.values

print("UI Components:")
print(state["ui_components"])

print("\nGenerated Code Files:")
for f in state["generated_code"]["files"]:
    print(f"  - {f['file_path']}")
```

---

## Casos de Uso Comunes

### Caso 1: Un solo componente

Tienes un botón en Figma, quieres el código React.

```bash
# Obtén el node ID del botón
# Ejecuta:
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread button-run \
  --node-ids "1:5373" \
  --auto
```

Resultado: `./generated/src/components/Button.tsx`

---

### Caso 2: Pantalla completa de una app

Tienes un dashboard en Figma, quieres código React + integración API.

```bash
# 1. Obtén todos los node IDs de la pantalla (button, table, chart, etc)
# 2. Ejecuta:
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread dashboard-run \
  --node-ids "1:100,1:200,1:300,1:400"
  
# 3. Revisar en breakpoint
# 4. Reanudar
python main.py resume --thread dashboard-run
```

Resultado: Carpeta `/generated` con dashboard completo.

---

### Caso 3: Inyectar en proyecto existente

Tienes un Next.js app en producción, quieres agregar nuevas features desde Figma.

```bash
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread features-run \
  --node-ids "5:1000,5:2000,5:3000" \
  --repo-path /Users/tu-usuario/mi-nextjs-app
```

El pipeline:
1. Escanea tu repo → detecta Next.js + Tailwind
2. Genera componentes en `src/components/`
3. Genera páginas en `app/`
4. Respeta tus imports y naming conventions
5. Pausa para review
6. Puedes hacer `resume` cuando estés listo

---

### Caso 4: Iteración rápida

Cambias el diseño en Figma 10 veces, necesitas actualizar el código.

```bash
# Run 1
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread iter-1 \
  --auto

# [Cambias diseño en Figma]

# Run 2 (nuevo)
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread iter-2 \
  --auto

# [Cambias diseño en Figma]

# Run 3
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread iter-3 \
  --auto

# etc...

# Listar todos
python main.py list-threads

# Comparar versiones exportando
python main.py export --thread iter-1 --output ./iter-1
python main.py export --thread iter-2 --output ./iter-2
python main.py export --thread iter-3 --output ./iter-3
diff -r ./iter-1 ./iter-2  # Comparar cambios
```

---

## Optimizaciones de Costo

### 1. Node IDs (máximo ahorro)

Extraer solo componentes específicos es **80-90% más barato** que el archivo completo.

```bash
# Caro: archivo completo
python main.py run --figma-id abc123xyz --spec spec.json --thread run-all

# Barato: solo 5 componentes
python main.py run --figma-id abc123xyz --spec spec.json --thread run-lite \
  --node-ids "1:100,1:200,1:300,1:400,1:500"
```

### 2. Context Caching

El proyecto reutiliza contexto de Gemini automáticamente. Configurar `CACHE_TTL_HOURS`:

```env
# .env
CACHE_TTL_HOURS=24  # Reutiliza caché por 24 horas (90% ahorro)
```

### 3. Modelo correcto para cada tarea

- `GEMINI_MODEL_ANALYST=gemini-1.5-flash` (barato, rápido para análisis)
- `GEMINI_MODEL_CODER=gemini-1.5-pro` (potente, para código)

No cambies a Pro si no es necesario.

### 4. Menos retries

Si confías en el código:

```bash
python main.py run ... --auto
```

Salta el breakpoint, ahorra tiempo.

---

## Tips & Tricks

### Guardar runscomara reproducibilidad

```bash
# Guardar con ID descriptivo
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread "2025-04-08-dashboard-v1"
```

Luego puedes reanudar:
```bash
python main.py resume --thread "2025-04-08-dashboard-v1"
```

### Comparar versiones

```bash
# Generación 1
python main.py run --figma-id abc123xyz --thread v1 --auto
python main.py export --thread v1 --output ./v1

# Generación 2 (después de cambios)
python main.py run --figma-id abc123xyz --thread v2 --auto
python main.py export --thread v2 --output ./v2

# Comparar
diff -r ./v1 ./v2
```

### Limpiar old runs

```bash
# Listar qué runs tienes
python main.py list-threads

# Para eliminar un thread, simplemente bórralo de SQLite
# (o mantén los que importan, SQLite es pequeño)
```

---

Próximo: ve a [MERMAID_DIAGRAM.md](MERMAID_DIAGRAM.md) para diagrama visual del flujo.
