"""
config.py — Environment variables, Pydantic schemas and shared constants.

All secrets are loaded from environment variables (never hardcoded).
Pydantic models act as the single source of truth for the graph state
and every intermediate data structure produced by the agents.
"""

from __future__ import annotations

import operator
import os
from enum import Enum
from typing import Annotated, Any, Literal, Optional

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator
from typing_extensions import TypedDict

load_dotenv()

# ---------------------------------------------------------------------------
# Secrets & configuration
# ---------------------------------------------------------------------------

class Settings(BaseModel):
    """Validated application settings loaded from environment variables."""

    figma_token: str = Field(default_factory=lambda: os.environ["FIGMA_TOKEN"])
    google_api_key: str = Field(default_factory=lambda: os.environ.get("GOOGLE_API_KEY", ""))
    anthropic_api_key: str = Field(default_factory=lambda: os.environ["ANTHROPIC_API_KEY"])
    figma_file_id: str = Field(default="", description="Figma file ID to process")
    openapi_spec_path: str = Field(
        default="openapi.json",
        description="Path to the OpenAPI/Swagger spec file",
    )
    gemini_model_analyst: str = Field(
        default="gemini-1.5-flash",
        description="Fast model for structured extraction tasks (deprecated, use Claude)",
    )
    gemini_model_coder: str = Field(
        default="gemini-1.5-pro",
        description="Powerful model for code generation tasks (deprecated, use Claude)",
    )
    claude_model_planner: str = Field(
        default="claude-opus-4-6",
        description="Claude Opus for planning and strategy",
    )
    claude_model_worker: str = Field(
        default="claude-sonnet-4-6",
        description="Claude Sonnet for task execution",
    )
    openai_api_key: str = Field(default_factory=lambda: os.environ.get("OPENAI_API_KEY", ""))
    codex_model: str = Field(
        default_factory=lambda: os.environ.get("CODEX_MODEL", "codex-mini-latest"),
        description="OpenAI Codex model for adversarial code review (Plan B)",
    )
    codex_timeout_seconds: int = Field(
        default_factory=lambda: int(os.environ.get("CODEX_TIMEOUT_SECONDS", "30")),
        description="Timeout for Codex API calls in seconds",
    )
    max_qa_retries: int = Field(default_factory=lambda: int(os.environ.get("MAX_QA_RETRIES", 3)))
    checkpoints_db: str = Field(default_factory=lambda: os.environ.get("CHECKPOINTS_DB", "checkpoints.db"))
    log_level: str = Field(default_factory=lambda: os.environ.get("LOG_LEVEL", "INFO"))
    cache_ttl_hours: int = Field(default=1, ge=1, le=72, description="Gemini context cache TTL (deprecated)")

    @field_validator("figma_token", "anthropic_api_key", mode="before")
    @classmethod
    def must_not_be_empty(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Secret cannot be empty")
        return v


# Singleton — imported everywhere instead of re-reading env each time.
settings = Settings()


# ---------------------------------------------------------------------------
# Domain models (Pydantic) — intermediate data structures
# ---------------------------------------------------------------------------

class FigmaNode(BaseModel):
    """Cleaned representation of a single Figma node."""

    id: str
    name: str
    node_type: str = Field(alias="type")
    children: list["FigmaNode"] = Field(default_factory=list)
    properties: dict[str, Any] = Field(default_factory=dict)

    model_config = {"populate_by_name": True}

    @classmethod
    def from_raw(cls, raw: dict[str, Any]) -> "FigmaNode":
        return cls(
            id=raw["id"],
            name=raw.get("name", ""),
            type=raw.get("type", "UNKNOWN"),
            children=[
                FigmaNode.from_raw(c)
                for c in raw.get("children", [])
                if not _is_redundant_node(c)
            ],
            properties=_extract_relevant_properties(raw),
        )


def _is_redundant_node(node: dict[str, Any]) -> bool:
    """Return True for nodes that add no design signal (hidden, empty groups, etc.)."""
    if node.get("visible") is False:
        return True
    if node.get("type") == "GROUP" and not node.get("children"):
        return True
    if node.get("opacity", 1.0) == 0:
        return True
    # Empty TEXT nodes (no visible content)
    if node.get("type") == "TEXT" and not node.get("characters", "").strip():
        return True
    # Pure spacer rectangles (no fills, no strokes, no children)
    if (
        node.get("type") == "RECTANGLE"
        and not node.get("fills")
        and not node.get("strokes")
        and not node.get("children")
    ):
        return True
    return False


# Keys that are always removed — they contain geometry/vector/animation data that is
# large, irrelevant to code generation and can account for 60-80% of a Figma JSON's size.
_STRIP_ALWAYS_KEYS: frozenset[str] = frozenset({
    "vectorPaths",                  # SVG path data — can be thousands of chars per node
    "strokeGeometry",               # Raw geometry arrays
    "fillGeometry",                 # Raw geometry arrays
    "absoluteBoundingBox",          # Absolute coords — use size + relative layout instead
    "absoluteRenderBounds",         # Redundant with absoluteBoundingBox
    "transitionNodeID",             # Prototype animation targets
    "transitionDuration",           # Prototype animation timing
    "transitionEasing",             # Prototype animation easing
    "reactions",                    # Click/hover prototype interactions
    "exportSettings",               # Export format configuration
    "componentPropertyDefinitions", # Variant property definitions (complex, verbose)
    "boundVariables",               # Design token variable bindings
    "pluginData",                   # Plugin-specific metadata
    "sharedPluginData",             # Plugin-specific metadata
    "documentationLinks",           # Figma docs links
    "flowStartingPoints",           # Prototype flow metadata
    "prototypeDevice",              # Prototype preview device settings
    "prototypeStartNodeID",         # Prototype entry point
    "styles",                       # Style IDs (we capture the rendered values below)
    "overrides",                    # Component instance overrides (verbose)
    "variantGroupProperties",       # Component set variant groupings
    "interactions",                 # Interaction definitions
    "measuredBaseline",             # Text baseline metrics
    "lineIndentations",             # Text indent arrays
    "characterStyleOverrides",      # Per-character style indices (very large)
    "styleOverrideTable",           # Per-character style lookup table
})

# Keys to keep after stripping — layout, typography and colour are all a code generator needs.
# OPTIMISED: removed x, y (absolute coords don't map to CSS), width/height (use auto-layout),
# constraints (Figma-specific, not CSS), blendMode (almost always PASS_THROUGH),
# effects (rarely useful, often empty arrays that waste tokens).
_KEEP_KEYS: frozenset[str] = frozenset({
    # Auto-layout (the primary layout system for generating CSS flex/grid)
    "layoutMode", "primaryAxisAlignItems", "counterAxisAlignItems",
    "paddingLeft", "paddingRight", "paddingTop", "paddingBottom",
    "itemSpacing", "counterAxisSpacing", "layoutWrap",
    # Border radius
    "cornerRadius",
    # Typography
    "fontSize", "fontWeight", "fontFamily",
    "textAlignHorizontal", "letterSpacing", "lineHeightPx",
    "characters",
    # Colour (our simplified fills)
    "fills_hex", "stroke_hex",
    # Sizing — only keep layoutGrow (flex-grow equivalent)
    "layoutGrow",
})


def _simplify_fills(fills: list[Any]) -> list[str]:
    """
    Convert Figma fills array into compact hex/rgba strings.

    Before: [{"type": "SOLID", "color": {"r": 0.239, "g": 0.478, "b": 0.996, "a": 1}, ...}]
    After:  ["#3d7afe"]

    This single transformation typically reduces fill data by 95%.
    Non-solid fills (gradients, images) are represented as type strings.
    """
    result: list[str] = []
    for fill in fills:
        if not isinstance(fill, dict):
            continue
        fill_type = fill.get("type", "UNKNOWN")
        if fill_type == "SOLID":
            color = fill.get("color", {})
            r = round(color.get("r", 0) * 255)
            g = round(color.get("g", 0) * 255)
            b = round(color.get("b", 0) * 255)
            a = color.get("a", 1.0)
            if a < 1.0:
                result.append(f"rgba({r},{g},{b},{a:.2f})")
            else:
                result.append(f"#{r:02x}{g:02x}{b:02x}")
        elif fill_type in ("GRADIENT_LINEAR", "GRADIENT_RADIAL"):
            result.append(f"gradient:{fill_type.lower()}")
        elif fill_type == "IMAGE":
            result.append("image:fill")
    return result


def _extract_relevant_properties(raw: dict[str, Any]) -> dict[str, Any]:
    """
    Two-pass extraction:
    1. Strip all heavy/irrelevant keys (geometry, vectors, prototyping, plugins).
    2. Simplify complex structures (fills → hex strings).
    3. Keep only keys relevant to layout, typography and colour.
    """
    # Pass 1: strip always-remove keys
    stripped = {k: v for k, v in raw.items() if k not in _STRIP_ALWAYS_KEYS and v is not None}

    # Pass 2: simplify fills into compact hex strings
    result: dict[str, Any] = {}
    if "fills" in stripped and isinstance(stripped["fills"], list):
        hex_fills = _simplify_fills(stripped["fills"])
        if hex_fills:
            result["fills_hex"] = hex_fills

    if "strokes" in stripped and isinstance(stripped["strokes"], list):
        hex_strokes = _simplify_fills(stripped["strokes"])  # same structure as fills
        if hex_strokes:
            result["stroke_hex"] = hex_strokes

    # Pass 3: add remaining allowed keys (excluding fills/strokes — already handled)
    for k, v in stripped.items():
        if k in _KEEP_KEYS and k not in ("fills_hex", "stroke_hex"):
            result[k] = v

    return result


# ---------------------------------------------------------------------------
# Figma → compact DSL converter (token-optimised)
# ---------------------------------------------------------------------------

def figma_nodes_to_dsl(nodes: list[dict[str, Any]], *, max_depth: int = 12) -> str:
    """
    Convert a cleaned Figma node tree into a compact, human-readable DSL.

    This is the **single biggest token-saving optimisation**: the DSL
    representation is typically 60-70% smaller than JSON while preserving
    all information the LLM needs to generate React/Tailwind code.

    Example output (one node):
        FRAME "NavBar" horizontal gap=12 px=16 bg=#fff
          TEXT "Home" inter/14/600 #424242
          TEXT "About" inter/14/600 #424242

    Tokens comparison for a typical Figma page:
        JSON (indent=2):   ~120K tokens
        JSON (compact):    ~85K tokens
        DSL:               ~30K tokens
    """
    lines: list[str] = []

    def _node_to_line(node: dict[str, Any], depth: int = 0) -> None:
        if depth > max_depth:
            return

        indent = "  " * depth
        ntype = node.get("node_type", node.get("type", "?")).upper()
        name = node.get("name", "")
        props = node.get("properties", {})

        # --- Build compact property tokens ---
        tokens: list[str] = []

        # Layout mode
        lm = props.get("layoutMode", "")
        if lm:
            tokens.append(lm.lower())  # "HORIZONTAL" → "horizontal"

        # Alignment
        pa = props.get("primaryAxisAlignItems", "")
        ca = props.get("counterAxisAlignItems", "")
        if pa and pa != "MIN":
            tokens.append(f"main={pa.lower()}")
        if ca and ca != "MIN":
            tokens.append(f"cross={ca.lower()}")

        # Spacing
        gap = props.get("itemSpacing")
        if gap and gap > 0:
            tokens.append(f"gap={int(gap)}")

        # Padding — collapse to shorthand if possible
        pt = int(props.get("paddingTop", 0))
        pr = int(props.get("paddingRight", 0))
        pb = int(props.get("paddingBottom", 0))
        pl = int(props.get("paddingLeft", 0))
        if pt or pr or pb or pl:
            if pt == pr == pb == pl:
                tokens.append(f"p={pt}")
            elif pt == pb and pl == pr:
                tokens.append(f"py={pt}" if pt else "")
                tokens.append(f"px={pl}" if pl else "")
            else:
                tokens.append(f"p={pt}/{pr}/{pb}/{pl}")

        # Corner radius
        cr = props.get("cornerRadius")
        if cr and cr > 0:
            tokens.append(f"r={int(cr)}")

        # Fills / strokes
        fills = props.get("fills_hex", [])
        if fills:
            tokens.append(f"bg={fills[0]}")
        strokes = props.get("stroke_hex", [])
        if strokes:
            tokens.append(f"border={strokes[0]}")

        # Flex grow
        lg = props.get("layoutGrow")
        if lg and lg > 0:
            tokens.append("grow=1")

        # Wrap
        if props.get("layoutWrap"):
            tokens.append("wrap")

        # --- TEXT-specific: inline font info ---
        text_content = props.get("characters", "")
        if ntype == "TEXT" and text_content:
            font = props.get("fontFamily", "")
            size = props.get("fontSize")
            weight = props.get("fontWeight")
            color = fills[0] if fills else ""
            parts = []
            if font:
                parts.append(font)
            if size:
                parts.append(str(int(size)))
            if weight:
                parts.append(str(int(weight)))
            font_tok = "/".join(parts)
            line = f'{indent}TEXT "{text_content}" {font_tok}'
            if color:
                line += f" {color}"
            align = props.get("textAlignHorizontal", "")
            if align and align != "LEFT":
                line += f" align={align.lower()}"
            lines.append(line)
            return  # TEXT nodes have no children

        # --- Compose the line ---
        props_str = " ".join(t for t in tokens if t)
        line = f'{indent}{ntype} "{name}"'
        if props_str:
            line += f" {props_str}"
        lines.append(line)

        # --- Recurse into children ---
        for child in node.get("children", []):
            _node_to_line(child, depth + 1)

    for node in nodes:
        _node_to_line(node, depth=0)

    return "\n".join(lines)


# ---------------------------------------------------------------------------

class ComponentProp(BaseModel):
    """A single prop expected by a UI component."""

    name: str
    prop_type: str = Field(description="TypeScript type, e.g. 'string', 'number', 'boolean'")
    required: bool = True
    default_value: Optional[str] = None


class UIComponent(BaseModel):
    """A functional React component derived from Figma analysis."""

    component_id: str = Field(description="Unique identifier, derived from Figma node id")
    name: str = Field(description="PascalCase component name")
    component_type: str = Field(
        description="Category: 'layout', 'form', 'data-display', 'navigation', 'feedback'"
    )
    description: str = Field(description="Short plain-english description of purpose")
    props: list[ComponentProp] = Field(default_factory=list)
    children: list[str] = Field(
        default_factory=list,
        description="Names of child components this one composes",
    )
    tailwind_hints: list[str] = Field(
        default_factory=list,
        description="Relevant Tailwind utility classes inferred from Figma styles",
    )
    lucide_icons: list[str] = Field(
        default_factory=list,
        description="Lucide icon names to use, if applicable",
    )


class UIComponentList(BaseModel):
    """Container returned by Agent_UI_Analyst."""

    components: list[UIComponent]


# ---------------------------------------------------------------------------

class APIMapping(BaseModel):
    """Maps a specific API endpoint to a UI component."""

    component_name: str
    http_method: str = Field(description="GET | POST | PUT | PATCH | DELETE")
    endpoint_path: str = Field(description="e.g. '/api/v1/users/{id}'")
    request_body_schema: Optional[dict[str, Any]] = None
    response_schema: Optional[dict[str, Any]] = None
    hook_name: str = Field(description="Name for the custom React hook, e.g. 'useCreateUser'")
    description: str


class APIMappingList(BaseModel):
    """Container returned by Agent_API_Architect."""

    mappings: list[APIMapping]


# ---------------------------------------------------------------------------

class GeneratedFile(BaseModel):
    """A single generated source file."""

    file_path: str = Field(description="Relative path, e.g. 'components/UserCard.tsx'")
    content: str = Field(description="Full file content as a string")
    language: str = Field(default="typescript")


class GeneratedCode(BaseModel):
    """Output of Agent_Frontend_Coder."""

    files: list[GeneratedFile]
    entry_point: str = Field(description="The main page/route file path")


# ---------------------------------------------------------------------------

class QASeverity(str, Enum):
    ERROR = "ERROR"
    WARNING = "WARNING"
    INFO = "INFO"


class QAIssue(BaseModel):
    file_path: str
    line_hint: Optional[int] = None
    severity: QASeverity
    code: str = Field(description="Short error code, e.g. 'MISSING_TYPE', 'BROKEN_IMPORT'")
    message: str
    suggestion: str


class QAReport(BaseModel):
    """Output of Agent_QA_Validator."""

    passed: bool
    issues: list[QAIssue] = Field(default_factory=list)
    summary: str


# ---------------------------------------------------------------------------
# Repo Architect models
# ---------------------------------------------------------------------------

class ComponentPlacement(BaseModel):
    """Where a single component should live inside the target repository."""

    component_name: str = Field(description="PascalCase component name")
    relative_file_path: str = Field(
        description="Exact relative path from repo root, e.g. 'src/components/ui/UserCard.tsx'"
    )
    placement_reason: str = Field(
        description="Why this path was chosen (e.g. 'matches existing Atomic Design atoms/')"
    )


class RepoInsertionMap(BaseModel):
    """
    The 'blueprint' the Repo Architect hands to the Frontend Coder.
    Contains detected conventions and an exact placement for every component.
    """

    architecture_pattern: str = Field(
        description="Detected pattern, e.g. 'Next.js App Router', 'Vite + Atomic Design'"
    )
    tech_stack: list[str] = Field(
        description="Detected technologies, e.g. ['typescript', 'tailwind', 'shadcn-ui']"
    )
    components_dir: str = Field(description="Base directory for UI components, e.g. 'src/components/ui'")
    hooks_dir: str = Field(description="Directory for custom hooks, e.g. 'src/hooks'")
    pages_dir: str = Field(description="Directory for pages/routes, e.g. 'app' or 'src/pages'")
    types_dir: str = Field(description="Directory for TypeScript type definitions, e.g. 'src/types'")
    placements: list[ComponentPlacement] = Field(default_factory=list)
    conventions_notes: str = Field(
        description="Free-text summary of naming conventions or patterns observed in the repo"
    )


# ---------------------------------------------------------------------------
# File writer model
# ---------------------------------------------------------------------------

class WrittenFile(BaseModel):
    """Record of a file that was physically written to the target repository."""

    absolute_path: str
    relative_path: str
    bytes_written: int


# ---------------------------------------------------------------------------
# Planner model (A2)
# ---------------------------------------------------------------------------

class ExecutionPlan(BaseModel):
    """Produced by the Opus planner — decides which nodes to run."""

    skip_api_architect: bool = Field(
        default=False,
        description="Whether to skip API endpoint mapping (e.g., if OpenAPI spec is missing)",
    )
    skip_repo_architect: bool = Field(
        default=False,
        description="Whether to skip repo scanning (e.g., if target repo not provided)",
    )
    complexity: Literal["simple", "medium", "complex"] = Field(
        default="medium",
        description="Estimated complexity to guide coder temperature/retries",
    )
    strategy_notes: str = Field(
        default="",
        description="Planner's analysis notes to guide subsequent agents",
    )
    component_hints: list[str] = Field(
        default_factory=list,
        description="Hints for ui_analyst on component focus areas",
    )


# ---------------------------------------------------------------------------
# LangGraph State (TypedDict)
# ---------------------------------------------------------------------------

class OrchestratorState(TypedDict):
    """
    Central shared state passed between all LangGraph nodes.
    Every field is optional so nodes only write what they produce.
    """

    # Inputs
    figma_file_id: str
    openapi_spec: dict[str, Any]
    target_repo_path: str                        # absolute path to the target codebase
    target_node_ids: list[str]                   # specific Figma node IDs to extract (token saver)

    # Planner output (A2)
    execution_plan: dict[str, Any]               # serialised ExecutionPlan dict

    # Agent outputs — populated progressively
    raw_figma_data: dict[str, Any]
    cleaned_figma_nodes: list[dict[str, Any]]    # serialised FigmaNode dicts
    repo_structure: str                          # directory tree of the target repo
    insertion_map: dict[str, Any]                # serialised RepoInsertionMap dict
    ui_components: list[dict[str, Any]]          # serialised UIComponent dicts
    api_mappings: list[dict[str, Any]]           # serialised APIMapping dicts
    generated_code: dict[str, Any]               # serialised GeneratedCode dict
    written_files: list[dict[str, Any]]          # serialised WrittenFile dicts

    # QA / self-healing
    qa_report: dict[str, Any]                    # serialised QAReport dict
    qa_history: list[dict[str, Any]]             # all previous QA reports
    retry_count: int

    # Observability
    # Annotated with operator.add so parallel fan-out branches concatenate their
    # errors instead of the last writer overwriting the first (C3 fan-out support).
    errors: Annotated[list[str], operator.add]
    current_node: str                            # name of the node currently executing
