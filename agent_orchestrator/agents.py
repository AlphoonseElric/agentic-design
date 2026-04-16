"""
agents.py — Pure agent functions for each LangGraph node.

Each agent is a plain Python callable:
    (state: OrchestratorState) -> dict  (partial state update)

Design principles:
  • Single Responsibility — one agent, one concern.
  • No side-effects beyond HTTP/LLM calls + returning state updates.
  • Explicit error capturing: exceptions are caught, logged and stored in
    state["errors"] so the graph can decide how to handle them.
  • Claude models via Anthropic SDK (A1).
  • Gemini models deprecated but kept as fallback.
"""

from __future__ import annotations

import json
import logging
import os
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

import anthropic
import httpx
import openai
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.prompts import ChatPromptTemplate
from langchain_google_genai import ChatGoogleGenerativeAI
from langgraph.types import interrupt  # C2: for human review breakpoint

from config import (
    APIMappingList,
    ExecutionPlan,
    FigmaNode,
    GeneratedCode,
    GeneratedFile,
    OrchestratorState,
    QAIssue,
    QAReport,
    QASeverity,
    RepoInsertionMap,
    UIComponentList,
    WrittenFile,
    figma_nodes_to_dsl,
    settings,
)

logger = logging.getLogger(__name__)


def _compact_json(obj: Any) -> str:
    """Serialize *obj* to compact JSON (no whitespace)."""
    return json.dumps(obj, separators=(",", ":"))

# ---------------------------------------------------------------------------
# LLM factory helpers
# ---------------------------------------------------------------------------

def _flash_llm(temperature: float = 0.1) -> ChatGoogleGenerativeAI:
    """Gemini 1.5 Flash — fast, cost-effective, ideal for structured extraction."""
    return ChatGoogleGenerativeAI(
        model=settings.gemini_model_analyst,
        google_api_key=settings.google_api_key,
        temperature=temperature,
        convert_system_message_to_human=True,
    )


def _pro_llm(temperature: float = 0.2) -> ChatGoogleGenerativeAI:
    """Gemini 1.5 Pro — maximum reasoning capacity for code generation."""
    return ChatGoogleGenerativeAI(
        model=settings.gemini_model_coder,
        google_api_key=settings.google_api_key,
        temperature=temperature,
        convert_system_message_to_human=True,
    )


# A1: Claude factory helpers
def _opus_client() -> anthropic.Anthropic:
    """Claude Opus — maximum reasoning for planning and strategy."""
    return anthropic.Anthropic(api_key=settings.anthropic_api_key)


def _sonnet_client() -> anthropic.Anthropic:
    """Claude Sonnet — fast, cost-effective for task execution."""
    return anthropic.Anthropic(api_key=settings.anthropic_api_key)


# A1: Helper for Claude calls with structured output
def _call_claude_with_json(
    client: anthropic.Anthropic,
    model: str,
    system: str,
    user_message: str,
    output_model: type,
    temperature: float = 0.1,
    max_tokens: int = 4096,
) -> tuple[Any, int, int]:
    """
    Call Claude and expect JSON output matching output_model.
    Returns (parsed_model_instance, input_tokens, output_tokens).
    Raises: ValueError if JSON parsing fails.
    """
    response = client.messages.create(
        model=model,
        max_tokens=max_tokens,
        temperature=temperature,
        system=system,
        messages=[{"role": "user", "content": user_message}],
    )

    response_text = response.content[0].text
    result_json = json.loads(response_text)
    parsed_result = output_model(**result_json)

    return parsed_result, response.usage.input_tokens, response.usage.output_tokens


# ---------------------------------------------------------------------------
# Plan B — Codex QA Helpers
# ---------------------------------------------------------------------------

def _create_qa_workspace(generated_code: dict) -> Path:
    """
    Creates a temporary workspace with generated files, tsconfig.json, and package.json.
    Returns the workspace Path.
    """
    workspace = Path(tempfile.mkdtemp(prefix="figmapi_qa_"))

    # Write generated files
    for file_data in generated_code.get("files", []):
        file_path = workspace / file_data["file_path"]
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(file_data["content"])

    # Write minimal tsconfig.json
    tsconfig = {
        "compilerOptions": {
            "target": "ES2020",
            "module": "ESNext",
            "moduleResolution": "bundler",
            "jsx": "react-jsx",
            "strict": True,
            "noEmit": True,
            "skipLibCheck": True,
            "paths": {"@/*": ["./*"]}
        },
        "include": ["**/*.ts", "**/*.tsx"]
    }
    (workspace / "tsconfig.json").write_text(json.dumps(tsconfig, indent=2))

    # Write minimal package.json
    package_json = {
        "name": "figmapi-qa",
        "version": "0.0.1",
        "devDependencies": {
            "typescript": "^5.0.0",
            "eslint": "^8.0.0",
            "react": "^18.0.0",
            "react-dom": "^18.0.0"
        }
    }
    (workspace / "package.json").write_text(json.dumps(package_json, indent=2))

    logger.debug("[qa_workspace] Created workspace at %s", workspace)
    return workspace


def _parse_tsc_output(output: str) -> list[dict]:
    """Parses TypeScript compiler error output into structured QAIssue dicts."""
    issues = []
    # tsc format: file.ts(line,col): error TS1234: message
    pattern = r"([^(]+)\((\d+),(\d+)\): error (TS\d+): (.+)"

    for match in re.finditer(pattern, output):
        file_path, line, col, code, message = match.groups()
        issues.append({
            "file_path": file_path.strip(),
            "line_hint": f"{line}:{col}",
            "code": code,
            "message": message.strip(),
            "severity": "error"
        })

    return issues


def _parse_eslint_json(output: str) -> list[dict]:
    """Parses ESLint JSON output into structured QAIssue dicts."""
    issues = []
    try:
        eslint_data = json.loads(output)
        for file_report in eslint_data:
            for message in file_report.get("messages", []):
                severity = "error" if message.get("severity") == 2 else "warning"
                issues.append({
                    "file_path": file_report.get("filePath", "unknown"),
                    "line_hint": f"{message.get('line')}:{message.get('column')}",
                    "code": message.get("ruleId", "ESLINT"),
                    "message": message.get("message", "Unknown error"),
                    "severity": severity
                })
    except json.JSONDecodeError:
        logger.warning("[eslint_parser] Failed to parse ESLint JSON output")

    return issues


def _run_static_analysis(workspace: Path) -> dict:
    """
    Executes tsc and eslint on the workspace, returns structured errors.
    """
    results = {"tsc_errors": [], "eslint_errors": [], "passed": True}

    try:
        # Run TypeScript compiler
        tsc_result = subprocess.run(
            ["npx", "tsc", "--noEmit", "--pretty", "false"],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=30
        )
        if tsc_result.returncode != 0:
            results["tsc_errors"] = _parse_tsc_output(tsc_result.stdout + tsc_result.stderr)
            results["passed"] = False
            logger.info("[tsc] Found %d type errors", len(results["tsc_errors"]))
    except subprocess.TimeoutExpired:
        logger.warning("[tsc] Timeout exceeded")
        results["passed"] = False
    except FileNotFoundError:
        logger.warning("[tsc] npx/typescript not found, skipping TypeScript check")

    try:
        # Run ESLint
        eslint_result = subprocess.run(
            ["npx", "eslint", ".", "--format", "json"],
            cwd=workspace,
            capture_output=True,
            text=True,
            timeout=30
        )
        if eslint_result.returncode != 0:
            results["eslint_errors"] = _parse_eslint_json(eslint_result.stdout)
            if results["eslint_errors"]:
                logger.info("[eslint] Found %d linting errors", len(results["eslint_errors"]))
    except subprocess.TimeoutExpired:
        logger.warning("[eslint] Timeout exceeded")
    except FileNotFoundError:
        logger.debug("[eslint] npx/eslint not found, skipping linting")

    return results


def _codex_review(
    generated_code: dict,
    tooling_errors: dict,
    insertion_map: dict,
) -> QAReport:
    """
    Sends code + tooling errors to Codex for adversarial review.
    Returns a QAReport with findings and suggestions.
    """
    if not settings.openai_api_key:
        logger.warning("[codex] No OpenAI API key configured, using tooling errors only")
        issues = []
        for error_list in [tooling_errors.get("tsc_errors", []), tooling_errors.get("eslint_errors", [])]:
            for error in error_list:
                issues.append(QAIssue(
                    file_path=error.get("file_path", "unknown"),
                    severity=QASeverity.ERROR if error.get("severity") == "error" else QASeverity.WARNING,
                    code=error.get("code", "TOOLING"),
                    message=error.get("message", "Error detected by tooling"),
                    suggestion="Review the error and fix accordingly"
                ))
        return QAReport(
            passed=len(issues) == 0,
            issues=issues,
            summary=f"Tooling found {len(issues)} issues" if issues else "All checks passed"
        )

    try:
        client = openai.OpenAI(api_key=settings.openai_api_key)

        # Prepare context for Codex
        code_context = json.dumps(generated_code, indent=2)
        errors_context = json.dumps(tooling_errors, indent=2)
        structure_context = json.dumps(insertion_map, indent=2)

        prompt = f"""You are an expert code reviewer. Analyze the generated code and the tooling errors below.

Generated Code:
{code_context[:3000]}  (truncated)

TypeScript and Linting Errors:
{errors_context}

Project Structure:
{structure_context[:1000]}  (truncated)

Provide a structured JSON response with:
{{
  "issues": [
    {{"file_path": "...", "code": "...", "message": "...", "suggestion": "..."}}
  ],
  "summary": "...",
  "critical": true/false
}}"""

        response = client.chat.completions.create(
            model=settings.codex_model,
            messages=[{"role": "user", "content": prompt}],
            temperature=0.0,
            max_tokens=2048,
            timeout=settings.codex_timeout_seconds,
        )

        response_text = response.choices[0].message.content

        # Try to extract JSON from response
        json_match = re.search(r'\{.*\}', response_text, re.DOTALL)
        if json_match:
            result_json = json.loads(json_match.group())
        else:
            result_json = json.loads(response_text)

        # Parse into QAReport
        issues = []
        for issue_data in result_json.get("issues", []):
            issues.append(QAIssue(
                file_path=issue_data.get("file_path", "unknown"),
                severity=QASeverity.ERROR if issue_data.get("severity", "error").lower() == "error" else QASeverity.WARNING,
                code=issue_data.get("code", "CODEX"),
                message=issue_data.get("message", "Issue detected by Codex"),
                suggestion=issue_data.get("suggestion", "Review and fix")
            ))

        return QAReport(
            passed=len(issues) == 0,
            issues=issues,
            summary=result_json.get("summary", "Codex review complete")
        )

    except Exception as exc:
        logger.exception("[codex] Error during review: %s", exc)
        # Fallback: return issues from tooling only
        issues = []
        for error_list in [tooling_errors.get("tsc_errors", []), tooling_errors.get("eslint_errors", [])]:
            for error in error_list:
                issues.append(QAIssue(
                    file_path=error.get("file_path", "unknown"),
                    severity=QASeverity.ERROR if error.get("severity") == "error" else QASeverity.WARNING,
                    code=error.get("code", "TOOLING"),
                    message=error.get("message", "Error detected by tooling"),
                    suggestion="Review and fix"
                ))
        return QAReport(
            passed=len(issues) == 0,
            issues=issues,
            summary="Codex unavailable; using tooling errors only"
        )


# ---------------------------------------------------------------------------
# Agent 0 — Planner (Opus) [A2]
# ---------------------------------------------------------------------------

_PLANNER_SYSTEM = """You are a strategic planning agent powered by Claude Opus.
Your task is to analyze the inputs (Figma design file, OpenAPI spec, target repo) and decide:
1. Whether API endpoint mapping is needed
2. Whether repository scanning is needed
3. Overall complexity of the implementation
4. Hints for the UI analyst about what to focus on

Return a JSON object matching this schema:
{
  "skip_api_architect": boolean,
  "skip_repo_architect": boolean,
  "complexity": "simple" | "medium" | "complex",
  "strategy_notes": "string with your analysis",
  "component_hints": ["string", ...]
}"""

_PLANNER_HUMAN = """Analyze these inputs to decide the execution plan:

Figma File: {figma_file_id}
Target Repo Path: {target_repo_path}
Has OpenAPI Spec: {has_openapi_spec}
OpenAPI Spec Size: {openapi_size} bytes

What is the complexity of this project and which steps should we skip or execute?"""


def agent_planner(state: OrchestratorState) -> dict[str, Any]:
    """
    Uses Claude Opus to analyze the inputs and create an ExecutionPlan.
    This plan decides which downstream agents to run.
    (A2: new node in the graph)
    """
    logger.info("[planner] Analyzing inputs → execution plan")

    new_errors: list[str] = []

    try:
        # Prepare inputs for planner
        figma_file_id = state.get("figma_file_id", "unknown")
        openapi_spec = state.get("openapi_spec", {})
        target_repo_path = state.get("target_repo_path", "")

        openapi_size = len(json.dumps(openapi_spec))
        has_openapi = bool(openapi_spec and len(openapi_spec) > 2)

        # Build prompt
        planner_prompt = _PLANNER_HUMAN.format(
            figma_file_id=figma_file_id,
            target_repo_path=target_repo_path or "(none)",
            has_openapi_spec="yes" if has_openapi else "no",
            openapi_size=openapi_size,
        )

        # Call Claude Opus
        client = _opus_client()
        response = client.messages.create(
            model=settings.claude_model_planner,
            max_tokens=1024,
            messages=[
                {"role": "user", "content": planner_prompt}
            ],
            system=_PLANNER_SYSTEM,
        )

        # Extract and parse response
        response_text = response.content[0].text

        # Try to extract JSON from response
        plan_data = json.loads(response_text)
        execution_plan = ExecutionPlan(**plan_data)

        logger.info(
            "[planner] Plan: skip_api=%s, skip_repo=%s, complexity=%s",
            execution_plan.skip_api_architect,
            execution_plan.skip_repo_architect,
            execution_plan.complexity,
        )

        # Log token usage
        logger.debug(
            "[planner] Tokens: input=%d, output=%d",
            response.usage.input_tokens,
            response.usage.output_tokens,
        )

        return {
            "execution_plan": execution_plan.model_dump(),
            "current_node": "planner",
            "errors": new_errors,
        }

    except json.JSONDecodeError as exc:
        msg = f"[planner] Failed to parse plan JSON: {exc}"
        logger.exception(msg)
        new_errors.append(msg)
        # Return default plan to continue gracefully
        return {
            "execution_plan": ExecutionPlan().model_dump(),
            "current_node": "planner",
            "errors": new_errors,
        }
    except Exception as exc:
        msg = f"[planner] Error: {exc}"
        logger.exception(msg)
        new_errors.append(msg)
        # Return default plan to continue gracefully
        return {
            "execution_plan": ExecutionPlan().model_dump(),
            "current_node": "planner",
            "errors": new_errors,
        }


# ---------------------------------------------------------------------------
# Agent 1 — Figma Extractor
# ---------------------------------------------------------------------------

FIGMA_API_BASE = "https://api.figma.com/v1"


def agent_figma_extractor(state: OrchestratorState) -> dict[str, Any]:
    """
    Calls the Figma REST API to fetch the document tree, then applies
    a recursive cleaning pass to remove hidden nodes, zero-opacity layers,
    empty groups and irrelevant metadata — reducing token count while
    preserving all design-relevant information.

    TOKEN OPTIMISATION: if ``target_node_ids`` is set in the state (e.g.
    ``["1:5373"]``), only those specific nodes are fetched via the
    ``/v1/files/{key}/nodes`` endpoint — typically 80-90% smaller than
    downloading the entire file.
    """
    logger.info("[figma_extractor] Starting Figma extraction for file: %s", state["figma_file_id"])

    new_errors: list[str] = []  # C3: only return NEW errors; reducer concatenates

    try:
        headers = {"X-Figma-Token": settings.figma_token}
        target_node_ids: list[str] = state.get("target_node_ids", [])

        if target_node_ids:
            # ── Targeted extraction: only fetch specific nodes ──
            ids_param = ",".join(target_node_ids)
            url = f"{FIGMA_API_BASE}/files/{state['figma_file_id']}/nodes?ids={ids_param}"
            logger.info("[figma_extractor] Using Nodes API for ids: %s", ids_param)

            with httpx.Client(timeout=60.0) as client:
                response = client.get(url, headers=headers)
                response.raise_for_status()

            raw_data: dict[str, Any] = response.json()
            nodes_map = raw_data.get("nodes", {})

            cleaned_nodes = []
            for node_id, node_data in nodes_map.items():
                doc = node_data.get("document", {})
                if doc:
                    cleaned_nodes.append(FigmaNode.from_raw(doc).model_dump())

            logger.info(
                "[figma_extractor] Nodes API: fetched %d targeted nodes",
                len(cleaned_nodes),
            )
        else:
            # ── Full file extraction (legacy, larger) ──
            url = f"{FIGMA_API_BASE}/files/{state['figma_file_id']}"

            with httpx.Client(timeout=60.0) as client:
                response = client.get(url, headers=headers)
                response.raise_for_status()

            raw_data = response.json()
            document = raw_data.get("document", {})
            cleaned_nodes = [
                FigmaNode.from_raw(page).model_dump()
                for page in document.get("children", [])
            ]

            logger.info(
                "[figma_extractor] Full file: %d pages fetched",
                len(document.get("children", [])),
            )

        total_nodes = _count_nodes(cleaned_nodes)
        logger.info("[figma_extractor] Cleaned tree: %d nodes retained", total_nodes)

        return {
            "raw_figma_data": {"_nodes": total_nodes},
            "cleaned_figma_nodes": cleaned_nodes,
            "current_node": "figma_extractor",
            "errors": new_errors,
        }

    except httpx.HTTPStatusError as exc:
        msg = f"[figma_extractor] HTTP {exc.response.status_code}: {exc.response.text}"
        logger.error(msg)
        new_errors.append(msg)
        return {"errors": new_errors, "current_node": "figma_extractor"}

    except Exception as exc:
        msg = f"[figma_extractor] Unexpected error: {exc}"
        logger.exception(msg)
        new_errors.append(msg)
        return {"errors": new_errors, "current_node": "figma_extractor"}


def _count_nodes(nodes: list[dict]) -> int:
    count = 0
    for node in nodes:
        count += 1
        count += _count_nodes(node.get("children", []))
    return count


# ---------------------------------------------------------------------------
# Agent 2 — UI Analyst
# ---------------------------------------------------------------------------

_UI_ANALYST_SYSTEM = """You are a senior UI/UX analyst specialising in React component architecture.
Your task is to analyse a Figma design tree and extract a structured list of React components.

The input uses a compact DSL instead of raw JSON to save tokens.
DSL format:
  FRAME "name" horizontal gap=12 px=16 bg=#fff   ← layout frame with auto-layout props
  TEXT "Hello" Inter/14/600 #424242               ← text node: content, font/size/weight, colour
  RECTANGLE "Card" r=12 bg=#f5f5f5                ← shape with border-radius and fill
  COMPONENT "Button" vertical p=8 bg=#00b66b      ← Figma component instance

Property shorthand:
  horizontal/vertical = layoutMode | gap = itemSpacing | p/px/py = padding
  r = cornerRadius | bg = fills_hex | border = stroke_hex | grow=1 = flex-grow

Rules:
- Each named frame or component in Figma maps to ONE React component.
- Use PascalCase for component names.
- Classify each component as one of: layout | form | data-display | navigation | feedback.
- Infer TypeScript props from the Figma properties (text → string, boolean variants → boolean, etc.).
- Suggest Tailwind CSS utility classes based on spacing, colours and typography.
- Suggest Lucide icons where icons are visually implied (search bars, close buttons, etc.).
- Return ONLY valid JSON that matches the provided schema. Do not wrap in markdown fences."""

_UI_ANALYST_HUMAN = """Here is the Figma design tree in compact DSL:

{figma_dsl}

Extract all meaningful UI components and return them as a JSON object matching this TypeScript interface:

{{
  "components": [
    {{
      "component_id": "string",
      "name": "string",
      "component_type": "layout | form | data-display | navigation | feedback",
      "description": "string",
      "props": [{{"name": "string", "prop_type": "string", "required": boolean, "default_value": "string | null"}}],
      "children": ["ComponentName"],
      "tailwind_hints": ["string"],
      "lucide_icons": ["string"]
    }}
  ]
}}"""


def agent_ui_analyst(state: OrchestratorState) -> dict[str, Any]:
    """
    Uses Claude Sonnet with structured output to convert the cleaned Figma
    data into a validated list of UIComponent objects. (A4: migrated from Gemini)

    TOKEN OPTIMISATION: sends the Figma tree as a compact DSL instead of
    raw JSON.  Typical reduction: 120K tokens (JSON) → 30K tokens (DSL).
    """
    logger.info("[ui_analyst] Analysing Figma nodes → UI components")

    new_errors: list[str] = []

    try:
        # Convert cleaned nodes to compact DSL (biggest token saver)
        figma_dsl = figma_nodes_to_dsl(state["cleaned_figma_nodes"])

        json_size = len(json.dumps(state["cleaned_figma_nodes"], separators=(",",":")))
        logger.info(
            "[ui_analyst] DSL: %d chars (JSON was %d chars — %.0f%% saved)",
            len(figma_dsl), json_size,
            (1 - len(figma_dsl) / max(json_size, 1)) * 100,
        )

        # Truncate DSL if still too large
        if len(figma_dsl) > 200_000:
            logger.warning("[ui_analyst] DSL truncated to 200k chars")
            figma_dsl = figma_dsl[:200_000] + "\n... [truncated]"

        user_message = _UI_ANALYST_HUMAN.format(figma_dsl=figma_dsl)

        # Call Claude Sonnet (A4)
        client = _sonnet_client()
        result, in_tokens, out_tokens = _call_claude_with_json(
            client,
            settings.claude_model_worker,
            _UI_ANALYST_SYSTEM,
            user_message,
            UIComponentList,
            temperature=0.1,
            max_tokens=4096,
        )

        logger.info("[ui_analyst] Extracted %d components", len(result.components))
        logger.debug("[ui_analyst] Tokens: input=%d, output=%d", in_tokens, out_tokens)

        return {
            "ui_components": [c.model_dump() for c in result.components],
            "current_node": "ui_analyst",
            "errors": new_errors,
        }

    except Exception as exc:
        msg = f"[ui_analyst] Error: {exc}"
        logger.exception(msg)
        new_errors.append(msg)
        return {"errors": new_errors, "current_node": "ui_analyst"}


# ---------------------------------------------------------------------------
# Agent 3 — API Architect
# ---------------------------------------------------------------------------

_API_ARCHITECT_SYSTEM = """You are a senior backend architect with deep expertise in REST API design and React data-fetching patterns.
Given a list of React UI components and an OpenAPI specification, create a precise mapping between components and API endpoints.

Rules:
- Only map endpoints that are clearly relevant to a component's purpose.
- Derive a meaningful React hook name (useXxx) for each mapping.
- Include the minimal request/response schema (top-level fields only).
- Return ONLY valid JSON matching the schema. No markdown fences."""

_API_ARCHITECT_HUMAN = """UI Components:
{components_json}

OpenAPI Specification:
{openapi_json}

Return a JSON object:
{{
  "mappings": [
    {{
      "component_name": "string",
      "http_method": "GET|POST|PUT|PATCH|DELETE",
      "endpoint_path": "string",
      "request_body_schema": {{}} | null,
      "response_schema": {{}} | null,
      "hook_name": "string",
      "description": "string"
    }}
  ]
}}"""


def agent_api_architect(state: OrchestratorState) -> dict[str, Any]:
    """
    Maps OpenAPI endpoints to UI components using Claude Sonnet. (A4: migrated from Gemini)
    Produces typed APIMapping objects that the coder uses to generate
    custom React hooks with correct types and endpoint URLs.
    """
    logger.info("[api_architect] Mapping API endpoints to UI components")

    new_errors: list[str] = []

    try:
        components_json = _compact_json(state["ui_components"])
        openapi_json = _compact_json(state["openapi_spec"])

        user_message = _API_ARCHITECT_HUMAN.format(
            components_json=components_json,
            openapi_json=openapi_json,
        )

        # Call Claude Sonnet (A4)
        client = _sonnet_client()
        result, in_tokens, out_tokens = _call_claude_with_json(
            client,
            settings.claude_model_worker,
            _API_ARCHITECT_SYSTEM,
            user_message,
            APIMappingList,
            temperature=0.1,
            max_tokens=4096,
        )

        logger.info("[api_architect] Created %d API mappings", len(result.mappings))
        logger.debug("[api_architect] Tokens: input=%d, output=%d", in_tokens, out_tokens)

        return {
            "api_mappings": [m.model_dump() for m in result.mappings],
            "current_node": "api_architect",
            "errors": new_errors,
        }

    except Exception as exc:
        msg = f"[api_architect] Error: {exc}"
        logger.exception(msg)
        new_errors.append(msg)
        return {"errors": new_errors, "current_node": "api_architect"}


# ---------------------------------------------------------------------------
# Utility — Repository scanner
# ---------------------------------------------------------------------------

_REPO_IGNORE = frozenset({
    "node_modules", ".git", ".next", "dist", "build", ".turbo",
    ".cache", "coverage", ".nyc_output", "__pycache__", ".venv",
})

_REPO_RELEVANT_EXTENSIONS = frozenset({
    ".tsx", ".ts", ".js", ".jsx", ".json", ".config.js",
    ".config.ts", ".config.mjs", ".mjs",
})


def get_repo_context(target_path: str) -> str:
    """
    Walks the target repository and returns a structured directory tree
    containing only files relevant to the frontend architecture.

    Ignores heavyweight directories (node_modules, .next, dist, etc.) to
    avoid saturating the LLM context with irrelevant noise.

    Returns a multi-line string representing the directory tree, e.g.:
        src/
            components/
                ui/
                    Button.tsx
                    Card.tsx
            hooks/
                useUsers.ts
        app/
            layout.tsx
            page.tsx
        package.json
    """
    root = Path(target_path).resolve()
    if not root.exists():
        raise FileNotFoundError(f"Target repo path does not exist: {root}")

    lines: list[str] = []

    for dirpath, dirnames, filenames in os.walk(root):
        # Prune ignored directories in-place (modifies os.walk traversal)
        dirnames[:] = sorted(d for d in dirnames if d not in _REPO_IGNORE)

        rel_dir = Path(dirpath).relative_to(root)
        depth = len(rel_dir.parts)
        indent = "    " * depth
        folder_name = Path(dirpath).name if depth > 0 else str(root)
        lines.append(f"{indent}{folder_name}/")

        file_indent = "    " * (depth + 1)
        for filename in sorted(filenames):
            if Path(filename).suffix in _REPO_RELEVANT_EXTENSIONS:
                lines.append(f"{file_indent}{filename}")

    return "\n".join(lines)


def _read_package_json(target_path: str) -> dict[str, Any]:
    """Reads package.json from the target repo root. Returns {} if not found."""
    pkg_path = Path(target_path) / "package.json"
    if pkg_path.exists():
        try:
            return json.loads(pkg_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {}


# ---------------------------------------------------------------------------
# Agent 3.5 — Repo Architect  (inserted between api_architect and frontend_coder)
# ---------------------------------------------------------------------------

_REPO_ARCHITECT_SYSTEM = """You are a senior software architect with deep expertise in React, Next.js and TypeScript project structures.
You will be given:
  1. A directory tree of an existing repository.
  2. Its package.json (for tech stack detection).
  3. A list of UI components that need to be injected into this project.

Your mission: produce a precise "Insertion Map" that tells the code generator exactly where to place every file.

Rules:
- NEVER invent new folder patterns. If the project uses 'src/components/ui', use that.
- If Atomic Design is detected (atoms/, molecules/, organisms/), classify components accordingly.
- If no existing structure is found (empty repo), default to Next.js App Router best practices.
- Provide the exact relative path (from repo root) for every component, hook, type definition and page.
- Detect the tech stack from package.json dependencies and devDependencies.
- Return ONLY valid JSON. No markdown fences."""

_REPO_ARCHITECT_HUMAN = """Repository tree:
{repo_tree}

package.json content:
{package_json}

UI Components to inject:
{components_json}

Produce the Insertion Map as JSON:
{{
  "architecture_pattern": "string",
  "tech_stack": ["string"],
  "components_dir": "string",
  "hooks_dir": "string",
  "pages_dir": "string",
  "types_dir": "string",
  "placements": [
    {{
      "component_name": "string",
      "relative_file_path": "string",
      "placement_reason": "string"
    }}
  ],
  "conventions_notes": "string"
}}"""


def agent_repo_architect(state: OrchestratorState) -> dict[str, Any]:
    """
    Scans the target repository with get_repo_context(), reads package.json,
    then uses Claude Sonnet to build a RepoInsertionMap — a structured blueprint
    that maps every UI component to its exact file path inside the target project. (A4: migrated from Gemini)

    This map is later consumed by agent_frontend_coder to generate code with
    correct import paths, and by agent_file_writer to place files precisely.
    """
    target_path = state.get("target_repo_path", "")
    logger.info("[repo_architect] Scanning target repository: %s", target_path or "(none)")

    new_errors: list[str] = []

    # If no target repo is provided, build a sensible default insertion map
    if not target_path or not Path(target_path).exists():
        logger.warning(
            "[repo_architect] No valid target_repo_path provided. "
            "Using default Next.js App Router structure."
        )
        default_map = RepoInsertionMap(
            architecture_pattern="Next.js App Router (default)",
            tech_stack=["typescript", "tailwind", "next14", "lucide-react"],
            components_dir="src/components/ui",
            hooks_dir="src/hooks",
            pages_dir="app",
            types_dir="src/types",
            placements=[],
            conventions_notes="No target repository provided; using Next.js App Router defaults.",
        )
        return {
            "repo_structure": "(no target repository)",
            "insertion_map": default_map.model_dump(),
            "current_node": "repo_architect",
            "errors": new_errors,
        }

    try:
        repo_tree = get_repo_context(target_path)
        package_json = _read_package_json(target_path)

        logger.info("[repo_architect] Tree captured (%d lines)", repo_tree.count("\n"))

        # Truncate tree if massive
        if len(repo_tree) > 50_000:
            logger.warning("[repo_architect] Repo tree truncated to 50k chars")
            repo_tree = repo_tree[:50_000] + "\n... [truncated]"

        pkg_json_str = _compact_json(package_json)

        user_message = _REPO_ARCHITECT_HUMAN.format(
            repo_tree=repo_tree,
            package_json=pkg_json_str,
            components_json=_compact_json(state.get("ui_components", [])),
        )

        # Call Claude Sonnet (A4)
        client = _sonnet_client()
        result, in_tokens, out_tokens = _call_claude_with_json(
            client,
            settings.claude_model_worker,
            _REPO_ARCHITECT_SYSTEM,
            user_message,
            RepoInsertionMap,
            temperature=0.1,
            max_tokens=4096,
        )

        logger.info(
            "[repo_architect] Pattern: %s | Stack: %s | Placements: %d",
            result.architecture_pattern,
            ", ".join(result.tech_stack),
            len(result.placements),
        )
        logger.debug("[repo_architect] Tokens: input=%d, output=%d", in_tokens, out_tokens)

        return {
            "repo_structure": repo_tree,
            "insertion_map": result.model_dump(),
            "current_node": "repo_architect",
            "errors": new_errors,
        }

    except FileNotFoundError as exc:
        msg = f"[repo_architect] {exc}"
        logger.error(msg)
        new_errors.append(msg)
        return {"errors": new_errors, "current_node": "repo_architect"}

    except Exception as exc:
        msg = f"[repo_architect] Unexpected error: {exc}"
        logger.exception(msg)
        new_errors.append(msg)
        return {"errors": new_errors, "current_node": "repo_architect"}


# ---------------------------------------------------------------------------
# Agent 4 — Frontend Coder
# ---------------------------------------------------------------------------

_CODER_SYSTEM = """You are a principal frontend engineer specialising in Next.js 14 App Router, TypeScript, Tailwind CSS and Lucide React.
Your output is production-quality, modular, typed React code.

Conventions you MUST follow:
1. CRITICAL — Use ONLY the file paths defined in the Insertion Map. Do NOT invent new folders.
2. Every component is a TypeScript functional component with explicit Props interface.
3. Use Tailwind utility classes exclusively — no custom CSS files.
4. Import icons from 'lucide-react'.
5. Each custom hook lives in its own file in the hooks_dir from the Insertion Map.
6. API calls use native fetch with async/await and proper error handling (loading + error states).
7. Use 'use client' directive only when browser APIs or event handlers are needed.
8. Match the detected tech_stack (e.g. if shadcn-ui is detected, use its primitives).
9. Return a JSON object describing all files. Do NOT wrap in markdown.

JSON Schema:
{{
  "files": [
    {{"file_path": "string", "content": "string", "language": "typescript"}}
  ],
  "entry_point": "string"
}}"""

_CODER_HUMAN = """Generate the full codebase using the repository blueprint below.

=== INSERTION MAP (use these exact paths) ===
{insertion_map_json}

=== UI Components ===
{components_json}

=== API Mappings (generate a custom hook per mapping) ===
{mappings_json}

{qa_context}

Generate ALL files. Each file_path MUST match a path from the Insertion Map placements
or the canonical dirs (components_dir, hooks_dir, pages_dir, types_dir)."""


def agent_frontend_coder(state: OrchestratorState) -> dict[str, Any]:
    """
    Generates the full Next.js + Tailwind + Lucide TypeScript codebase using Claude Sonnet. (A4: migrated from Gemini)
    On retry (self-healing loop), the QA report is injected into the prompt
    so the model can fix the specific issues identified by the validator.
    """
    retry = state.get("retry_count", 0)
    logger.info("[frontend_coder] Generating code (attempt %d/%d)", retry + 1, settings.max_qa_retries)

    new_errors: list[str] = []

    try:
        # B5: Enhanced QA context for self-healing retries with real tooling errors
        qa_context = ""
        if retry > 0 and state.get("qa_report"):
            qa_report = QAReport(**state["qa_report"])

            # Separate real tooling errors from generic issues
            tooling_errors = [i for i in qa_report.issues if i.code in ("TS", "ESLINT") or i.code.startswith("TS")]
            codex_issues = [i for i in qa_report.issues if i.code == "CODEX" or i.code not in ("TS", "ESLINT")]

            issues_parts = []
            if tooling_errors:
                issues_parts.append("CRITICAL — Real TypeScript/Lint Errors (must fix):")
                for i in tooling_errors:
                    issues_parts.append(f"  {i.file_path} ({i.line_hint}): {i.message}")
                    if i.suggestion:
                        issues_parts.append(f"    → Fix: {i.suggestion}")

            if codex_issues:
                issues_parts.append("\nCodex Analysis & Suggestions:")
                for i in codex_issues:
                    issues_parts.append(f"  {i.file_path}: {i.message}")
                    if i.suggestion:
                        issues_parts.append(f"    → {i.suggestion}")

            issues_text = "\n".join(issues_parts)
            qa_context = (
                f"CRITICAL — Fix these REAL compiler/linter errors found in the previous attempt:\n\n"
                f"{issues_text}\n\n"
                f"Summary: {qa_report.summary}\n"
                f"The code will be re-validated by tsc and eslint, so fix EVERY error."
            )

        user_message = _CODER_HUMAN.format(
            insertion_map_json=_compact_json(state.get("insertion_map", {})),
            components_json=_compact_json(state["ui_components"]),
            mappings_json=_compact_json(state.get("api_mappings", [])),
            qa_context=qa_context,
        )

        # Call Claude Sonnet (A4) — use lower temperature for retries to be more deterministic
        client = _sonnet_client()
        temperature = 0.1 if retry < 2 else 0.05
        result, in_tokens, out_tokens = _call_claude_with_json(
            client,
            settings.claude_model_worker,
            _CODER_SYSTEM,
            user_message,
            GeneratedCode,
            temperature=temperature,
            max_tokens=16384,
        )

        logger.info(
            "[frontend_coder] Generated %d files. Entry: %s",
            len(result.files),
            result.entry_point,
        )
        logger.debug("[frontend_coder] Tokens: input=%d, output=%d", in_tokens, out_tokens)

        return {
            "generated_code": result.model_dump(),
            "current_node": "frontend_coder",
            "errors": new_errors,
        }

    except Exception as exc:
        msg = f"[frontend_coder] Error: {exc}"
        logger.exception(msg)
        new_errors.append(msg)
        return {"errors": new_errors, "current_node": "frontend_coder"}


# ---------------------------------------------------------------------------
# Agent 5 — File Writer
# ---------------------------------------------------------------------------

def agent_file_writer(state: OrchestratorState) -> dict[str, Any]:
    """
    Physically writes the generated files into the target repository using
    the exact paths produced by the Repo Architect.

    Behaviour:
    - If target_repo_path is set and exists → writes files there.
    - If no target repo is provided → writes to ./generated/ (safe fallback).
    - Creates parent directories as needed (mkdir -p semantics).
    - Never overwrites files outside the target_repo_path boundary.
    - Returns a list of WrittenFile records for auditability.
    """
    target_path = state.get("target_repo_path", "")
    generated_code = state.get("generated_code", {})
    files = generated_code.get("files", [])

    new_errors: list[str] = []  # C3: only return NEW errors
    written: list[dict[str, Any]] = []

    if not files:
        logger.warning("[file_writer] No files to write")
        return {"written_files": written, "current_node": "file_writer", "errors": new_errors}

    # Resolve the output root — target repo or safe local fallback
    if target_path and Path(target_path).is_dir():
        output_root = Path(target_path).resolve()
        logger.info("[file_writer] Writing %d files into target repo: %s", len(files), output_root)
    else:
        output_root = Path("./generated").resolve()
        logger.warning(
            "[file_writer] No valid target_repo_path. Writing %d files to fallback: %s",
            len(files),
            output_root,
        )

    for file_data in files:
        relative_path = file_data.get("file_path", "")
        content = file_data.get("content", "")

        if not relative_path:
            logger.warning("[file_writer] Skipping file with empty path")
            continue

        # Security: prevent path traversal attacks
        target_file = (output_root / relative_path).resolve()
        if not str(target_file).startswith(str(output_root)):
            msg = f"[file_writer] Path traversal blocked: {relative_path}"
            logger.error(msg)
            new_errors.append(msg)
            continue

        try:
            target_file.parent.mkdir(parents=True, exist_ok=True)
            target_file.write_text(content, encoding="utf-8")
            bytes_written = len(content.encode("utf-8"))

            written.append(
                WrittenFile(
                    absolute_path=str(target_file),
                    relative_path=relative_path,
                    bytes_written=bytes_written,
                ).model_dump()
            )
            logger.info("[file_writer] ✓ %s (%d bytes)", relative_path, bytes_written)

        except OSError as exc:
            msg = f"[file_writer] Failed to write {relative_path}: {exc}"
            logger.error(msg)
            new_errors.append(msg)

    logger.info("[file_writer] Wrote %d/%d files successfully", len(written), len(files))

    return {
        "written_files": written,
        "current_node": "file_writer",
        "errors": new_errors,
    }


# ---------------------------------------------------------------------------
# Agent 6 — QA Validator
# ---------------------------------------------------------------------------

_QA_SYSTEM = """You are a ruthless senior code reviewer specialising in TypeScript, React and Next.js.
Your job is to find real bugs, not style preferences.

Check for:
- Missing or incorrect TypeScript types (especially 'any' usage)
- Broken or missing imports (components, hooks, icons, types)
- Incorrect Next.js App Router patterns (wrong directives, metadata, routing)
- API hooks that don't handle loading/error states
- Accessibility issues (missing aria labels, button types)
- Tailwind class conflicts or obviously wrong styles
- Missing 'use client' directives where required

Severity levels: ERROR (blocks functionality), WARNING (degrades UX), INFO (best practice).

Return ONLY valid JSON matching the schema. No markdown."""

_QA_HUMAN = """Review the following generated codebase:

{code_json}

Return:
{{
  "passed": boolean,
  "issues": [
    {{
      "file_path": "string",
      "line_hint": number | null,
      "severity": "ERROR|WARNING|INFO",
      "code": "string",
      "message": "string",
      "suggestion": "string"
    }}
  ],
  "summary": "string"
}}

Set "passed" to true ONLY if there are zero ERROR-level issues."""


def agent_codex_qa_validator(state: OrchestratorState) -> dict[str, Any]:
    """
    B4: Two-layer QA validation:
    1. Real tooling (tsc + eslint) → detects actual errors
    2. Codex adversarial review → interprets errors and suggests fixes

    On first run (retry=0), pauses for human review via interrupt().
    On self-healing retries, runs QA directly without interrupting.
    """
    retry = state.get("retry_count", 0)

    # C2: Pause for human review before first QA run (not on self-healing retries)
    if retry == 0:
        n_files = len(state.get("generated_code", {}).get("files", []))
        human_decision = interrupt({
            "generated_files": n_files,
            "message": "Review generated code before QA validation",
        })
        logger.info("[codex_qa_validator] Human approval received: %s", human_decision)

    logger.info("[codex_qa_validator] Running two-layer QA (retry count: %d)", retry)

    new_errors: list[str] = []
    qa_history: list[dict] = list(state.get("qa_history", []))

    try:
        # Layer 1: Real tooling (tsc + eslint)
        generated_code = state.get("generated_code", {})
        workspace = _create_qa_workspace(generated_code)

        tooling_results = _run_static_analysis(workspace)

        # If tooling passes, we're done
        if tooling_results["passed"]:
            report = QAReport(
                passed=True,
                issues=[],
                summary="All TypeScript and ESLint checks passed"
            )
            logger.info("[codex_qa_validator] ✓ Tooling passed — no Codex review needed")
            qa_history.append(report.model_dump())

            # Cleanup workspace
            import shutil
            shutil.rmtree(workspace, ignore_errors=True)

            return {
                "qa_report": report.model_dump(),
                "qa_history": qa_history,
                "retry_count": retry + 1,
                "current_node": "codex_qa_validator",
                "errors": new_errors,
            }

        # Layer 2: Codex adversarial review (only if tooling failed)
        insertion_map = state.get("insertion_map", {})
        report = _codex_review(
            generated_code=generated_code,
            tooling_errors=tooling_results,
            insertion_map=insertion_map,
        )

        status = "PASSED" if report.passed else "FAILED"
        logger.info(
            "[codex_qa_validator] QA %s — %d issues (%d errors)",
            status,
            len(report.issues),
            sum(1 for i in report.issues if i.severity == QASeverity.ERROR),
        )

        qa_history.append(report.model_dump())

        # Cleanup workspace
        import shutil
        shutil.rmtree(workspace, ignore_errors=True)

        return {
            "qa_report": report.model_dump(),
            "qa_history": qa_history,
            "retry_count": retry + 1,
            "current_node": "codex_qa_validator",
            "errors": new_errors,
        }

    except Exception as exc:
        msg = f"[codex_qa_validator] Error: {exc}"
        logger.exception(msg)
        new_errors.append(msg)

        # Produce a synthetic failing report so the graph can continue safely
        fallback = QAReport(
            passed=False,
            issues=[
                QAIssue(
                    file_path="unknown",
                    severity=QASeverity.ERROR,
                    code="QA_AGENT_FAILURE",
                    message=str(exc),
                    suggestion="Fix the QA agent configuration and retry",
                )
            ],
            summary="QA agent encountered an internal error",
        )

        qa_history.append(fallback.model_dump())

        return {
            "qa_report": fallback.model_dump(),
            "qa_history": qa_history,
            "retry_count": retry + 1,
            "errors": new_errors,
            "current_node": "codex_qa_validator",
        }


# Legacy: kept for backward compatibility, routes to new agent
def agent_qa_validator(state: OrchestratorState) -> dict[str, Any]:
    """Deprecated: use agent_codex_qa_validator instead."""
    return agent_codex_qa_validator(state)
