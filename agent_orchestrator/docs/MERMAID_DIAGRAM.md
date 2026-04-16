# Pipeline Diagram — FigmAPI Orchestrator

Visualización del flujo completo del pipeline en formato Mermaid.

## 📊 Diagrama Principal del Pipeline

```mermaid
graph TD
    Start([START]) --> FigmaExt["🎨 Figma Extractor<br/>Descarga diseño<br/>Limpia datos"]
    
    FigmaExt --> GuardExt{¿Hay datos?}
    GuardExt -->|No| EndNoData["❌ END<br/>Sin datos de Figma"]
    GuardExt -->|Sí| UIAnalyst["📊 UI Analyst<br/>Detecta componentes<br/>Analiza patrones"]
    
    UIAnalyst --> GuardAnalysis{¿Hay<br/>componentes?}
    GuardAnalysis -->|No| EndNoComp["❌ END<br/>Sin componentes"]
    GuardAnalysis -->|Sí| APIArch["🏗 API Architect<br/>Mapea a endpoints<br/>Define schemas"]
    
    APIArch --> RepoArch["📁 Repo Architect<br/>Escanea codebase<br/>Detecta convenciones"]
    
    RepoArch --> FrontCoder["💻 Frontend Coder<br/>Genera React code<br/>Integra APIs"]
    
    FrontCoder --> Breakpoint["⏸ BREAKPOINT<br/>Human Review"]
    
    Breakpoint --> QA["✅ QA Validator<br/>Valida TypeScript<br/>Verifica imports"]
    
    QA --> QACheck{¿Code<br/>OK?}
    
    QACheck -->|PASS| FileWriter["📝 File Writer<br/>Escribe archivos<br/>en repo"]
    
    QACheck -->|FAIL| RetryCheck{¿Retries<br/>disponibles?}
    RetryCheck -->|Sí| FrontCoder
    RetryCheck -->|No| FileWriter
    
    FileWriter --> End(["✓ END"])
    EndNoData --> End
    EndNoComp --> End
    
    style Start fill:#90EE90
    style End fill:#90EE90
    style EndNoData fill:#FFB6C6
    style EndNoComp fill:#FFB6C6
    style Breakpoint fill:#FFE4B5
    style QACheck fill:#87CEEB
    style RetryCheck fill:#DDA0DD
```

## 🔄 Detalles por Nodo

### 1. Figma Extractor

```mermaid
graph LR
    subgraph Extract["🎨 Figma Extractor"]
        A["Obtener archivo<br/>(API o Node IDs)"]
        B["Descargar JSON<br/>de Figma"]
        C["Limpiar nodos<br/>redundantes"]
        D["Construir árbol<br/>jerárquico"]
    end
    
    A --> B --> C --> D
    
    style Extract fill:#FFF0F5
```

### 2. UI Analyst

```mermaid
graph LR
    subgraph Analysis["📊 UI Analyst"]
        A["Procesar árbol<br/>de Figma"]
        B["Usar Gemini Flash<br/>para análisis"]
        C["Detectar patrones<br/>Button, Card, etc"]
        D["Extraer propiedades<br/>Color, Typography"]
        E["Agrupar en<br/>categorías"]
    end
    
    A --> B --> C --> D --> E
    
    style Analysis fill:#E6F3FF
```

### 3. API Architect

```mermaid
graph LR
    subgraph APIArch["🏗 API Architect"]
        A["Leer OpenAPI<br/>spec"]
        B["Mapear componentes<br/>a endpoints"]
        C["Definir request<br/>params"]
        D["Definir response<br/>schemas"]
    end
    
    A --> B --> C --> D
    
    style APIArch fill:#F0FFE6
```

### 4. Repo Architect

```mermaid
graph LR
    subgraph RepoArch["📁 Repo Architect"]
        A["Escanear repo<br/>estructura"]
        B["Detectar framework<br/>Next.js, React, etc"]
        C["Identificar carpetas<br/>components, pages"]
        D["Extraer convenciones<br/>naming, styling"]
        E["Crear insertion_map<br/>guía de ubicaciones"]
    end
    
    A --> B --> C --> D --> E
    
    style RepoArch fill:#FFF5E6
```

### 5. Frontend Coder

```mermaid
graph LR
    subgraph Coder["💻 Frontend Coder"]
        A["Leer ui_components<br/>+ api_mappings"]
        B["Usar Gemini Pro<br/>para código"]
        C["Generar React<br/>components"]
        D["Generar pages<br/>que usan componentes"]
        E["Aplicar convenciones<br/>del repo"]
    end
    
    A --> B --> C --> D --> E
    
    style Coder fill:#F5E6FF
```

### 6-7. QA Loop

```mermaid
graph TD
    A["QA Validator<br/>analiza código"] --> B{Válido?}
    
    B -->|Sí| C["✓ PASS<br/>→ File Writer"]
    B -->|No| D{Retries<br/>disponibles?}
    D -->|Sí| E["↻ Retry<br/>→ Frontend Coder"]
    D -->|No| F["⚠ Best-effort<br/>→ File Writer"]
    
    C --> END["END"]
    E --> A
    F --> END
    
    style A fill:#E6F3FF
    style B fill:#87CEEB
    style D fill:#DDA0DD
    style C fill:#90EE90
    style E fill:#FFD700
    style F fill:#FFB6C6
```

### 8. File Writer

```mermaid
graph LR
    subgraph Writer["📝 File Writer"]
        A["Revisar generated<br/>_code"]
        B["Decidir destino<br/>repo o ./generated"]
        C["Crear directorios<br/>necesarios"]
        D["Escribir archivos<br/>a disco"]
        E["Logging de archivos<br/>escritos"]
    end
    
    A --> B --> C --> D --> E
    
    style Writer fill:#FFE6F0
```

## 📈 State Flow (OrchestratorState)

```mermaid
graph TD
    subgraph Init["Inicialización"]
        S0["figma_file_id<br/>openapi_spec<br/>target_repo_path<br/>target_node_ids"]
    end
    
    subgraph Extract["Después Figma Extractor"]
        S1["raw_figma_data ✓<br/>cleaned_figma_nodes ✓"]
    end
    
    subgraph Analysis["Después UI Analyst"]
        S2["ui_components ✓"]
    end
    
    subgraph API["Después API Architect"]
        S3["api_mappings ✓"]
    end
    
    subgraph Repo["Después Repo Architect"]
        S4["repo_structure ✓<br/>insertion_map ✓"]
    end
    
    subgraph Code["Después Frontend Coder"]
        S5["generated_code ✓"]
    end
    
    subgraph Validation["Después QA Validator"]
        S6["qa_report ✓<br/>retry_count ✓"]
    end
    
    subgraph Files["Después File Writer"]
        S7["written_files ✓"]
    end
    
    S0 --> S1 --> S2 --> S3 --> S4 --> S5 --> S6 --> S7
    
    style Init fill:#F0F0F0
    style S1 fill:#E6F3FF
    style S2 fill:#E6F3FF
    style S3 fill:#E6F3FF
    style S4 fill:#E6F3FF
    style S5 fill:#FFE6E6
    style S6 fill:#FFF5E6
    style S7 fill:#E6FFE6
```

## 🔀 Rutas Condicionales

```mermaid
graph TD
    A["figma_extractor"] --> B{cleaned_figma_nodes<br/>vacío?}
    B -->|Sí| END1["❌ END"]
    B -->|No| UI["ui_analyst"]
    
    UI --> C{ui_components<br/>vacío?}
    C -->|Sí| END2["❌ END"]
    C -->|No| API["api_architect →<br/>repo_architect →<br/>frontend_coder"]
    
    API --> QA["qa_validator"]
    QA --> D{qa_report<br/>passed?}
    
    D -->|true| WRITE["file_writer"]
    D -->|false| E{retry_count >=<br/>MAX?}
    E -->|true| WRITE
    E -->|false| RETRY["frontend_coder"]
    
    RETRY --> QA
    WRITE --> END3["✓ END"]
    
    style B fill:#87CEEB
    style C fill:#87CEEB
    style D fill:#87CEEB
    style E fill:#DDA0DD
    style END1 fill:#FFB6C6
    style END2 fill:#FFB6C6
    style END3 fill:#90EE90
```

## ⏱ Timeline Típico

```mermaid
timeline
    title FigmAPI Orchestrator — Timeline de Ejecución Típica
    
    section Extracción
        🎨 Figma Extractor (2 min) : Descarga y limpia diseño
    
    section Análisis
        📊 UI Analyst (1 min) : Detecta componentes
        🏗 API Architect (1 min) : Mapea endpoints
        📁 Repo Architect (30 seg) : Escanea repo
    
    section Generación
        💻 Frontend Coder (3 min) : Genera React code
    
    section Review
        ⏸ BREAKPOINT (manual) : Revisión humana
    
    section Validación
        ✅ QA Validator (30 seg) : Valida código
    
    section Finalización
        📝 File Writer (10 seg) : Escribe archivos
```

## 🎯 Pipeline en Diferentes Modos

### Modo Manual (con breakpoint)

```mermaid
sequenceDiagram
    User->>Pipeline: run --figma-id X --spec spec.json
    Pipeline->>Figma: Descargar diseño
    Figma-->>Pipeline: JSON datos
    Pipeline->>Gemini: Analizar + generar código
    Gemini-->>Pipeline: Código generado
    Pipeline->>DB: Guardar checkpoint
    Pipeline-->>User: [PAUSA] Revisar código
    
    Note over User: Usuario revisa código generado
    
    User->>Pipeline: resume --thread X
    Pipeline->>Gemini: QA Validation
    Gemini-->>Pipeline: Validación OK/FAIL
    alt Código OK
        Pipeline->>Disk: Escribir archivos
        Disk-->>User: ✓ Completado
    else Código con errores
        Pipeline->>Pipeline: Retry (si retries < MAX)
        Pipeline->>Gemini: Regenerar
    end
```

### Modo Automático (--auto)

```mermaid
sequenceDiagram
    User->>Pipeline: run --figma-id X --auto
    Pipeline->>Figma: Extrae diseño
    Pipeline->>Gemini: Analiza + genera código
    
    loop Validación automática
        Gemini-->>Pipeline: Código generado
        Pipeline->>Gemini: QA Check
        alt Válido
            break Pipeline continúa
        else Inválido + retries
            Gemini-->>Pipeline: Regenerar
        end
    end
    
    Pipeline->>Disk: Escribe archivos finales
    Disk-->>User: ✓ Done (sin pausa)
```

---

## 📚 Referencias

- Ver [ARCHITECTURE.md](ARCHITECTURE.md) para explicación técnica
- Ver [USAGE.md](USAGE.md) para ejemplos
- Ver [GETTING_STARTED.md](GETTING_STARTED.md) para instalación
