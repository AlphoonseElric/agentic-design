"""
graph.py — LangGraph orchestration: nodes, edges, persistence and breakpoints.

Graph topology (v3 — planner + fan-out + interrupt):

    figma_extractor
         │
      planner (Opus, A2)  ← decides which architects to run
         │
    ui_analyst
         │
         ├─────────────────────────┐  (based on execution_plan)
         ▼                         ▼
    api_architect           repo_architect    ← parallel fan-out (A3)
         │                         │
         └──────────┬──────────────┘          ← fan-in (LangGraph waits for both)
                    ▼
             frontend_coder (Sonnet, A4) ◄─────────────┐
                    │                                  │  (self-healing loop)
                    ▼                                  │
             qa_validator ──── interrupt() ───────────┤  ← human review pause
                    │                                  │
               PASS / FAIL ─── FAIL + retries left ────┘
                    │
               file_writer
                    │
                   END
"""

from __future__ import annotations

import logging
from typing import Literal

from langgraph.checkpoint.sqlite import SqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command  # C2: for resuming after interrupt()

from agents import (
    agent_api_architect,
    agent_figma_extractor,
    agent_file_writer,
    agent_frontend_coder,
    agent_planner,
    agent_qa_validator,
    agent_repo_architect,
    agent_ui_analyst,
)
from config import OrchestratorState, settings

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Conditional edge: QA routing
# ---------------------------------------------------------------------------

def route_qa_result(
    state: OrchestratorState,
) -> Literal["frontend_coder", "file_writer", "__end__"]:
    """
    After QA validation decides the next step:

    • PASS                → file_writer (write files to the target repo).
    • FAIL + retries left → loop back to frontend_coder for self-healing.
    • FAIL + budget gone  → file_writer anyway (best-effort output) with a warning.
    """
    qa_report = state.get("qa_report", {})
    passed = qa_report.get("passed", False)
    retry_count = state.get("retry_count", 0)

    if passed:
        logger.info("[router] QA PASSED → file_writer")
        return "file_writer"

    if retry_count >= settings.max_qa_retries:
        logger.warning(
            "[router] QA FAILED but max retries (%d) reached → file_writer (best-effort)",
            settings.max_qa_retries,
        )
        return "file_writer"

    logger.info(
        "[router] QA FAILED (retry %d/%d) → frontend_coder",
        retry_count,
        settings.max_qa_retries,
    )
    return "frontend_coder"


# ---------------------------------------------------------------------------
# Guard edges: short-circuit if a previous node recorded critical errors
# ---------------------------------------------------------------------------

def route_after_extraction(
    state: OrchestratorState,
) -> Literal["planner", "__end__"]:
    """Abort pipeline if Figma extraction failed (no data to process). Routes to planner if OK. (A3)"""
    if not state.get("cleaned_figma_nodes"):
        logger.error("[router] No Figma nodes extracted — aborting")
        return END
    return "planner"


# A3: Routing after planner
def route_after_planner(state: OrchestratorState) -> Literal["ui_analyst"]:
    """Route to UI analyst (always run). (A3)"""
    return "ui_analyst"


def route_after_analysis(
    state: OrchestratorState,
) -> list[str] | Literal["frontend_coder", "__end__"]:
    """
    C3 + A3: Fan-out — dispatch api_architect and/or repo_architect in parallel.

    Returns a list of node names so LangGraph runs them concurrently.
    Both write to different state fields (api_mappings vs insertion_map)
    so there are no write conflicts.  frontend_coder acts as the fan-in
    target and only starts once ALL dispatched branches have completed.

    Decision logic uses execution_plan from the planner (A3):
    • skip_api_architect: False  → include api_architect
    • skip_repo_architect: False → include repo_architect
    • neither               → skip both, go straight to frontend_coder
    """
    if not state.get("ui_components"):
        logger.error("[router] No UI components extracted — aborting")
        return END

    plan = state.get("execution_plan", {})
    skip_api = plan.get("skip_api_architect", False)
    skip_repo = plan.get("skip_repo_architect", False)

    nodes: list[str] = []
    if not skip_api:
        nodes.append("api_architect")
    if not skip_repo:
        nodes.append("repo_architect")

    if nodes:
        logger.info("[router] ui_analyst → fan-out: %s (parallel)", nodes)
        return nodes

    logger.info("[router] ui_analyst → frontend_coder (both architects skipped)")
    return "frontend_coder"


# ---------------------------------------------------------------------------
# Graph builder
# ---------------------------------------------------------------------------

def build_graph(checkpointer=None):
    """
    Constructs and compiles the StateGraph.

    Args:
        checkpointer: Optional SqliteSaver for thread persistence.
                      Pass None to compile without persistence
                      (used by LangGraph Studio and auto-approve mode).
    """
    builder = StateGraph(OrchestratorState)

    # ---- Register nodes -------------------------------------------------- #
    builder.add_node("figma_extractor", agent_figma_extractor)
    builder.add_node("planner", agent_planner)  # A2: new node
    builder.add_node("ui_analyst", agent_ui_analyst)
    builder.add_node("api_architect", agent_api_architect)
    builder.add_node("repo_architect", agent_repo_architect)
    builder.add_node("frontend_coder", agent_frontend_coder)
    builder.add_node("qa_validator", agent_qa_validator)   # interrupt() lives inside
    builder.add_node("file_writer", agent_file_writer)

    # ---- Edges ------------------------------------------------------------ #

    # Entry point
    builder.add_edge(START, "figma_extractor")

    # A3: Guard extraction, route to planner
    builder.add_conditional_edges(
        "figma_extractor",
        route_after_extraction,
        {"planner": "planner", END: END},
    )

    # A3: Planner always routes to ui_analyst
    builder.add_edge("planner", "ui_analyst")

    # C3: fan-out — api_architect and repo_architect run in parallel when applicable
    # path_map is omitted: the routing function returns literal node names / list of names
    builder.add_conditional_edges("ui_analyst", route_after_analysis)

    # C3: fan-in — both parallel branches converge on frontend_coder
    # LangGraph waits for all dispatched branches before starting frontend_coder
    builder.add_edge("api_architect", "frontend_coder")
    builder.add_edge("repo_architect", "frontend_coder")

    # C2: interrupt() is called INSIDE agent_qa_validator (no interrupt_before here)
    builder.add_edge("frontend_coder", "qa_validator")

    # Conditional: QA PASS → file_writer | QA FAIL → frontend_coder (self-heal)
    builder.add_conditional_edges(
        "qa_validator",
        route_qa_result,
        {
            "frontend_coder": "frontend_coder",
            "file_writer": "file_writer",
            END: END,
        },
    )

    builder.add_edge("file_writer", END)

    # C2: removed interrupt_before=["qa_validator"] — interrupt() is now inside the node
    # C4: checkpointer is optional (None = compile without persistence for Studio)
    graph = builder.compile(checkpointer=checkpointer)

    logger.info(
        "[graph] Compiled (checkpointer: %s)",
        type(checkpointer).__name__ if checkpointer else "None",
    )
    return graph


# ---------------------------------------------------------------------------
# Checkpointer context manager
# ---------------------------------------------------------------------------

def get_checkpointer() -> SqliteSaver:
    """Returns a SqliteSaver backed by the configured SQLite database."""
    return SqliteSaver.from_conn_string(settings.checkpoints_db)


# ---------------------------------------------------------------------------
# Public run helpers
# ---------------------------------------------------------------------------

def run_pipeline(
    figma_file_id: str,
    openapi_spec: dict,
    thread_id: str,
    *,
    target_repo_path: str = "",
    target_node_ids: list[str] | None = None,
    auto_approve_qa: bool = False,
) -> dict:
    """
    Runs the full pipeline for a given Figma file and OpenAPI spec.

    The pipeline pauses at the interrupt() inside agent_qa_validator so a
    human can inspect or modify the generated code before QA runs.

    Args:
        figma_file_id:    Figma file ID (from the Figma URL).
        openapi_spec:     Parsed OpenAPI spec as a Python dict.
        thread_id:        Unique identifier for this run (enables resumption).
        target_repo_path: Absolute path to the target codebase.
        target_node_ids:  Optional list of Figma node IDs for targeted extraction.
        auto_approve_qa:  If True, skip the human-in-the-loop pause and
                          continue automatically to QA.

    Returns:
        The final (or paused) graph state dict.
    """
    config = {"configurable": {"thread_id": thread_id}}
    initial_state: OrchestratorState = {
        "figma_file_id": figma_file_id,
        "openapi_spec": openapi_spec,
        "target_repo_path": target_repo_path,
        "target_node_ids": target_node_ids or [],
        "execution_plan": {},  # A2: populated by planner node
        "raw_figma_data": {},
        "cleaned_figma_nodes": [],
        "repo_structure": "",
        "insertion_map": {},
        "ui_components": [],
        "api_mappings": [],
        "generated_code": {},
        "written_files": [],
        "qa_report": {},
        "qa_history": [],
        "retry_count": 0,
        "errors": [],
        "current_node": "start",
    }

    with get_checkpointer() as checkpointer:
        graph = build_graph(checkpointer)

        logger.info("[pipeline] Starting run. Thread: %s", thread_id)

        # Stream until the graph finishes or hits the interrupt() in qa_validator
        for event in graph.stream(initial_state, config, stream_mode="updates"):
            for node_name in event:
                if node_name != "__interrupt__":
                    logger.info("[pipeline] ✓ Node completed: %s", node_name)

        # Check if the graph is suspended at interrupt()
        snapshot = graph.get_state(config)

        if snapshot.next:
            # Graph is paused — waiting for human input
            if not auto_approve_qa:
                n_files = len(snapshot.values.get("generated_code", {}).get("files", []))
                logger.info(
                    "\n[pipeline] ⏸  BREAKPOINT — Human review requested.\n"
                    "  Generated files : %d\n"
                    "  Resume with     : python main.py resume --thread %s\n",
                    n_files,
                    thread_id,
                )
                return dict(snapshot.values)

            # auto mode: immediately send approval and continue
            logger.info("[pipeline] Auto-approve: resuming immediately")
            return resume_pipeline(thread_id, checkpointer=checkpointer)

        return dict(snapshot.values)


def resume_pipeline(thread_id: str, *, checkpointer=None) -> dict:
    """
    Resumes a pipeline paused at the interrupt() breakpoint inside qa_validator.

    Sends Command(resume=True) to signal human approval and continue.

    Args:
        thread_id:    The thread ID used in the original run.
        checkpointer: Optional pre-existing checkpointer. If None, a new one
                      is opened from the configured database.

    Returns:
        The final graph state dict.
    """
    config = {"configurable": {"thread_id": thread_id}}

    def _execute(cp):
        g = build_graph(cp)
        logger.info("[pipeline] ▶  Resuming thread: %s", thread_id)

        # C2: Command(resume=True) signals approval and unblocks the interrupt()
        for event in g.stream(Command(resume=True), config, stream_mode="updates"):
            for node_name in event:
                if node_name != "__interrupt__":
                    logger.info("[pipeline] ✓ Node completed: %s", node_name)

        return dict(g.get_state(config).values)

    if checkpointer is not None:
        return _execute(checkpointer)

    with get_checkpointer() as cp:
        return _execute(cp)
