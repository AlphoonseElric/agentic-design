# Getting Started — FigmAPI Orchestrator

Guía paso a paso para instalar, configurar y ejecutar el proyecto.

## 📋 Requisitos Previos

- **Python 3.9 o superior**
- **Git** (para clonar el repo)
- **Cuenta de Figma** con acceso a un archivo de diseño
- **Cuenta de Google AI** con API key para Gemini

## 1️⃣ Instalación

### Paso 1: Clonar/navegar al proyecto

```bash
cd figmapi_orchestrator
```

### Paso 2: Crear entorno virtual

```bash
python -m venv .venv
```

Activar el entorno:
- **macOS/Linux**: `source .venv/bin/activate`
- **Windows**: `.venv\Scripts\activate`

Deberías ver `(.venv)` en tu terminal.

### Paso 3: Instalar dependencias

```bash
pip install -r requirements.txt
```

Esto instala:
- `langgraph` — Orquestación del pipeline
- `langchain` + `langchain-google-genai` — Integración con Gemini
- `pydantic` — Validación de datos
- `httpx` — Cliente HTTP para Figma API
- `python-dotenv` — Carga de variables de entorno

## 2️⃣ Configuración de Credenciales

### Paso 1: Copiar template de .env

```bash
cp .env.example .env
```

### Paso 2: Obtener Figma Token

1. Ve a [figma.com/settings](https://www.figma.com/settings)
2. Pestaña **Account** → **Personal access tokens**
3. Crea un nuevo token
4. Copia el token (es largo, empieza con números/letras)
5. Pega en `.env`:

```env
FIGMA_TOKEN=tu_token_aqui_12345abcde...
```

### Paso 3: Obtener Google API Key

1. Ve a [aistudio.google.com/app/apikey](https://aistudio.google.com/app/apikey)
2. Haz clic en "Create API Key"
3. Selecciona o crea un proyecto
4. Copia la key
5. Pega en `.env`:

```env
GOOGLE_API_KEY=tu_key_aqui_AIzaSy...
```

### Paso 4: Obtener Figma File ID

1. Abre tu diseño en Figma
2. La URL es: `figma.com/design/<FILE_ID>/filename`
3. Copia el `FILE_ID` (es la parte después de `/design/`)

Ejemplo:
```
URL: https://www.figma.com/design/abc123xyz/MyDesign
FILE_ID: abc123xyz
```

### Paso 5: Crear OpenAPI Spec (opcional pero recomendado)

Crea un archivo `openapi.json` con tu API backend:

```json
{
  "openapi": "3.0.0",
  "info": {
    "title": "My API",
    "version": "1.0.0"
  },
  "paths": {
    "/api/users": {
      "get": {
        "responses": {
          "200": {
            "description": "List of users"
          }
        }
      }
    }
  }
}
```

Si no tienes spec, el pipeline igual funciona sin problemas.

## 3️⃣ Verificar Instalación

Ejecuta el siguiente comando para verificar que todo está correctamente configurado:

```bash
python main.py --help
```

Deberías ver la lista de comandos disponibles.

## 4️⃣ Ejecutar tu Primer Pipeline

### Comando básico

```bash
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread primer-run
```

**Parámetros:**
- `--figma-id` — Tu Figma File ID
- `--spec` — Ruta al OpenAPI spec (default: openapi.json)
- `--thread` — Identificador único para este run

### Qué esperar

El pipeline ejecutará los primeros 5 pasos y se pausará **antes del QA** para que hagas revisión manual:

```
==============================================================
  FigmAPI Orchestrator — New Run
  Figma File : abc123xyz
  Thread     : primer-run
  Auto QA    : False
==============================================================

[15:23:44]  INFO     figmapi — Starting run. Thread: primer-run
[15:23:45]  INFO     figmapi — ✓ Node completed: figma_extractor
[15:23:50]  INFO     figmapi — ✓ Node completed: ui_analyst
[15:24:00]  INFO     figmapi — ✓ Node completed: api_architect
[15:24:10]  INFO     figmapi — ✓ Node completed: repo_architect
[15:24:30]  INFO     figmapi — ✓ Node completed: frontend_coder

[pipeline] ⏸  BREAKPOINT — Human review requested.
  Generated files: 12
  Run resume_pipeline(thread_id='primer-run') to continue.
```

En este punto, el código está guardado en `checkpoints.db`. Puedes:
- Inspeccionar el estado
- Modificar código manualmente si quieres
- Continuar al QA

## 5️⃣ Reanudar Después de Revisión

Una vez que hayas revisado el código generado:

```bash
python main.py resume --thread primer-run
```

El pipeline:
1. Corre el **QA Validator** para validar el código
2. Si hay errores, reintentar **Frontend Coder** (auto-healing)
3. Escribir archivos a disco
4. Terminar

## 6️⃣ Opciones Avanzadas

### Extraer solo componentes específicos

Usa node IDs para extraer solo partes del diseño (mucho más eficiente):

```bash
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread run-02 \
  --node-ids "1:5373,1:6420"
```

Cómo obtener node IDs:
1. En Figma, haz clic derecho en un componente
2. Copia el link (contiene `?node-id=X:Y`)
3. Usa los valores X:Y

### Escribir directamente en tu repo

Escanea tu codebase y escribe archivos automáticamente:

```bash
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread run-03 \
  --repo-path /Users/tu-usuario/mi-nextjs-app
```

El **Repo Architect** analizará tu estructura y el **File Writer** integrará el código.

### Modo completamente automático

Salta el breakpoint y corre QA automáticamente:

```bash
python main.py run \
  --figma-id abc123xyz \
  --spec openapi.json \
  --thread run-04 \
  --auto
```

## 7️⃣ Gestionar Runs

### Listar todos los runs guardados

```bash
python main.py list-threads
```

Output:
```
Thread ID                            Latest Checkpoint
--------------------------------------------------------------
primer-run                           12345
run-02                               23456
run-03                               34567
```

### Exportar código a carpeta custom

```bash
python main.py export --thread primer-run --output ./mi-output
```

Los archivos se escribirán en `./mi-output/`.

### Reanudar un run antiguo

Incluso si pasó tiempo, puedes reanudar cualquier run:

```bash
python main.py resume --thread primer-run
```

Los checkpoints se persisten en `checkpoints.db`.

## 🐛 Troubleshooting

### Error: "Missing required environment variable: FIGMA_TOKEN"

**Solución:** Verifica que .env existe y tiene `FIGMA_TOKEN` y `GOOGLE_API_KEY` válidos.

```bash
cat .env | grep FIGMA_TOKEN
cat .env | grep GOOGLE_API_KEY
```

### Error: "OpenAPI spec not found"

**Solución:** El archivo `openapi.json` no existe. Puedes:
- Especificar otra ruta: `--spec /ruta/a/tu/spec.json`
- Crear un spec básico vacío:

```bash
echo '{"openapi":"3.0.0","info":{"title":"API","version":"1.0.0"},"paths":{}}' > openapi.json
```

### El pipeline es lento

Esto es normal la primera vez. El LLM tarda en procesar diseños complejos. Tips:

- Usa `--node-ids` para extraer solo los componentes importantes (80% más rápido)
- Reduce el tamaño de tu spec OpenAPI si tiene muchos endpoints
- Aumenta `CACHE_TTL_HOURS` en .env para reutilizar caché

### El código generado no se ve bien

Esto es común. El pipeline genera un **baseline**, no código perfecto:

1. Revisa el código en el breakpoint
2. Hazle cambios manualmente si quieres
3. Continúa al QA con `resume`

El AI learns from feedback cada vez que reintenta.

## ✅ Next Steps

- Lee [ARCHITECTURE.md](ARCHITECTURE.md) para entender cómo funciona internamente
- Ve [USAGE.md](USAGE.md) para ejemplos más avanzados
- Visualiza el flujo en [MERMAID_DIAGRAM.md](MERMAID_DIAGRAM.md)

## 📚 Referencias Útiles

- [Figma API Docs](https://www.figma.com/developers/api)
- [LangGraph Docs](https://langchain-ai.github.io/langgraph/)
- [Gemini API Docs](https://ai.google.dev/docs)
- [OpenAPI Spec](https://swagger.io/specification/)
