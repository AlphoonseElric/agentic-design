"""
main.py — CLI entry point for the FigmAPI Orchestrator.

Usage:
  # Start a new pipeline run (pauses before QA for human review)
  python main.py run --figma-id <FILE_ID> --spec openapi.json --thread my-run-01

  # With repo awareness — agent scans your codebase and writes files directly into it
  python main.py run --figma-id <FILE_ID> --spec openapi.json \\
      --thread my-run-01 --repo-path /path/to/my/nextjs-app

  # Resume a paused thread after human review
  python main.py resume --thread my-run-01

  # Run in fully automated mode (no human breakpoint)
  python main.py run --figma-id <FILE_ID> --spec openapi.json --thread my-run-01 --auto

  # List all saved threads
  python main.py list-threads

  # Export generated code from a completed thread to a custom directory
  python main.py export --thread my-run-01 --output ./generated
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
from pathlib import Path

from config import settings
from graph import get_checkpointer, resume_pipeline, run_pipeline

# ---------------------------------------------------------------------------
# Logging setup (C6: structured JSON logging in DEBUG mode)
# ---------------------------------------------------------------------------

class _JSONFormatter(logging.Formatter):
    """C6: Structured JSON formatter for DEBUG mode — machine-readable logs."""

    def format(self, record: logging.LogRecord) -> str:
        data = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S"),
            "level": record.levelname,
            "logger": record.name,
            "msg": record.getMessage(),
        }
        # Add optional fields if present (added by agents for observability)
        for key in ("node_name", "model", "tokens_in", "tokens_out", "duration_ms"):
            if hasattr(record, key):
                data[key] = getattr(record, key)
        return json.dumps(data, ensure_ascii=False)


def _configure_logging(level: str = "INFO") -> None:
    log_level = getattr(logging, level.upper(), logging.INFO)

    # C6: Choose formatter based on level
    if log_level == logging.DEBUG:
        formatter = _JSONFormatter()
    else:
        formatter = logging.Formatter(
            "%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
            datefmt="%H:%M:%S",
        )

    handler = logging.StreamHandler()
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.setLevel(log_level)
    root.addHandler(handler)

    # Silence overly verbose third-party loggers
    for noisy in ("httpx", "httpcore", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


# ---------------------------------------------------------------------------
# CLI commands
# ---------------------------------------------------------------------------

def cmd_run(args: argparse.Namespace) -> None:
    """Start a new pipeline run."""
    spec_path = Path(args.spec)
    if not spec_path.exists():
        print(f"[ERROR] OpenAPI spec not found: {spec_path}", file=sys.stderr)
        sys.exit(1)

    with spec_path.open() as f:
        openapi_spec = json.load(f)

    repo_path = getattr(args, "repo_path", "") or ""
    if repo_path and not Path(repo_path).is_dir():
        print(f"[ERROR] --repo-path does not exist or is not a directory: {repo_path}", file=sys.stderr)
        sys.exit(1)

    # Parse --node-ids (comma-separated Figma node IDs for targeted extraction)
    node_ids_raw = getattr(args, "node_ids", "") or ""
    target_node_ids = [nid.strip() for nid in node_ids_raw.split(",") if nid.strip()] if node_ids_raw else []

    print(f"\n{'='*60}")
    print(f"  FigmAPI Orchestrator — New Run")
    print(f"  Figma File : {args.figma_id}")
    print(f"  Thread     : {args.thread}")
    print(f"  Node IDs   : {', '.join(target_node_ids) if target_node_ids else '(all — full file)'}")
    print(f"  Repo Path  : {repo_path or '(none — will write to ./generated)'}")
    print(f"  Auto QA    : {args.auto}")
    print(f"{'='*60}\n")

    final_state = run_pipeline(
        figma_file_id=args.figma_id,
        openapi_spec=openapi_spec,
        thread_id=args.thread,
        target_repo_path=repo_path,
        target_node_ids=target_node_ids,
        auto_approve_qa=args.auto,
    )

    _print_summary(final_state, args.thread)


def cmd_resume(args: argparse.Namespace) -> None:
    """Resume a paused pipeline thread."""
    print(f"\n{'='*60}")
    print(f"  FigmAPI Orchestrator — Resuming Thread: {args.thread}")
    print(f"{'='*60}\n")

    final_state = resume_pipeline(args.thread)
    _print_summary(final_state, args.thread)


def cmd_list_threads(args: argparse.Namespace) -> None:
    """List all checkpoint threads in the database."""
    import sqlite3

    db_path = settings.checkpoints_db
    if not Path(db_path).exists():
        print("No checkpoint database found. Run a pipeline first.")
        return

    try:
        con = sqlite3.connect(db_path)
        cur = con.execute(
            "SELECT DISTINCT thread_id, MAX(checkpoint_id) as latest "
            "FROM checkpoints GROUP BY thread_id ORDER BY latest DESC"
        )
        rows = cur.fetchall()
        con.close()
    except sqlite3.OperationalError:
        print("Checkpoint database exists but no threads recorded yet.")
        return

    if not rows:
        print("No threads found.")
        return

    print(f"\n{'Thread ID':<40} {'Latest Checkpoint'}")
    print("-" * 70)
    for thread_id, checkpoint_id in rows:
        print(f"{thread_id:<40} {checkpoint_id}")


def cmd_export(args: argparse.Namespace) -> None:
    """Export generated code from a completed thread to disk."""
    output_dir = Path(args.output)

    with get_checkpointer() as checkpointer:
        from graph import build_graph

        graph = build_graph(checkpointer)
        config = {"configurable": {"thread_id": args.thread}}
        snapshot = graph.get_state(config)

    state = snapshot.values
    generated_code = state.get("generated_code", {})

    if not generated_code or not generated_code.get("files"):
        print(f"[ERROR] No generated code found in thread '{args.thread}'", file=sys.stderr)
        sys.exit(1)

    output_dir.mkdir(parents=True, exist_ok=True)

    for file_data in generated_code["files"]:
        file_path = output_dir / file_data["file_path"]
        file_path.parent.mkdir(parents=True, exist_ok=True)
        file_path.write_text(file_data["content"], encoding="utf-8")
        print(f"  ✓ {file_data['file_path']}")

    entry_point = generated_code.get("entry_point", "unknown")
    print(f"\n  Entry point : {entry_point}")
    print(f"  Output dir  : {output_dir.resolve()}")
    print(f"\nExport complete — {len(generated_code['files'])} files written.")


# ---------------------------------------------------------------------------
# Summary printer
# ---------------------------------------------------------------------------

def _print_summary(state: dict, thread_id: str) -> None:
    """Print a human-friendly summary of the pipeline run."""
    print(f"\n{'='*60}")
    print(f"  Pipeline Summary — Thread: {thread_id}")
    print(f"{'='*60}")

    errors = state.get("errors", [])
    components = state.get("ui_components", [])
    mappings = state.get("api_mappings", [])
    generated = state.get("generated_code", {})
    written = state.get("written_files", [])
    qa_report = state.get("qa_report", {})
    retries = state.get("retry_count", 0)
    insertion_map = state.get("insertion_map", {})

    print(f"  UI Components extracted : {len(components)}")
    print(f"  API Mappings created    : {len(mappings)}")
    print(f"  Files generated         : {len(generated.get('files', []))}")
    print(f"  Files written to disk   : {len(written)}")
    print(f"  QA retries used         : {retries}")

    if insertion_map:
        print(f"  Repo pattern detected   : {insertion_map.get('architecture_pattern', 'N/A')}")
        print(f"  Tech stack              : {', '.join(insertion_map.get('tech_stack', []))}")
        print(f"  Components dir          : {insertion_map.get('components_dir', 'N/A')}")

    if qa_report:
        status = "PASSED ✓" if qa_report.get("passed") else "FAILED ✗"
        print(f"  QA Status               : {status}")
        print(f"  QA Summary              : {qa_report.get('summary', 'N/A')}")

    if errors:
        print(f"\n  Errors ({len(errors)}):")
        for err in errors:
            print(f"    • {err}")

    if written:
        print(f"\n  Files written to target repo:")
        for f in written:
            print(f"    • {f['relative_path']}  ({f['bytes_written']} bytes)")
    elif generated.get("files"):
        print(f"\n  Generated files (pending write):")
        for f in generated["files"]:
            print(f"    • {f['file_path']}")

    paused = not qa_report  # Paused at breakpoint if QA hasn't run yet
    if paused:
        print(f"\n  ⏸  Pipeline paused for human review.")
        print(f"     To continue: python main.py resume --thread {thread_id}")

    print(f"{'='*60}\n")


# ---------------------------------------------------------------------------
# Argument parser
# ---------------------------------------------------------------------------

def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="figmapi",
        description="FigmAPI Orchestrator — Figma → Next.js code generator",
    )
    parser.add_argument(
        "--log-level",
        default=settings.log_level,
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity (default: INFO)",
    )

    subparsers = parser.add_subparsers(dest="command", required=True)

    # ---- run ----------------------------------------------------------------
    run_parser = subparsers.add_parser("run", help="Start a new pipeline run")
    run_parser.add_argument(
        "--figma-id",
        required=True,
        help="Figma file ID (from the Figma URL: figma.com/file/<FILE_ID>/...)",
    )
    run_parser.add_argument(
        "--spec",
        default="openapi.json",
        help="Path to the OpenAPI/Swagger spec JSON file (default: openapi.json)",
    )
    run_parser.add_argument(
        "--thread",
        required=True,
        help="Unique thread identifier for this run (used to resume later)",
    )
    run_parser.add_argument(
        "--repo-path",
        default="",
        metavar="PATH",
        help=(
            "Absolute path to the target Next.js/React repository. "
            "The Repo Architect will scan it to detect conventions and "
            "the File Writer will inject generated files directly into it. "
            "If omitted, files are written to ./generated instead."
        ),
    )
    run_parser.add_argument(
        "--node-ids",
        default="",
        metavar="IDS",
        help=(
            "Comma-separated Figma node IDs to extract (e.g. '1:5373,1:6420'). "
            "Uses the Nodes API instead of downloading the full file — "
            "typically 80-90%% smaller and saves significant tokens. "
            "Get node IDs from the Figma URL (?node-id=X-Y → 'X:Y')."
        ),
    )
    run_parser.add_argument(
        "--auto",
        action="store_true",
        help="Skip human-in-the-loop breakpoint and run QA automatically",
    )
    run_parser.set_defaults(func=cmd_run)

    # ---- resume -------------------------------------------------------------
    resume_parser = subparsers.add_parser("resume", help="Resume a paused pipeline thread")
    resume_parser.add_argument(
        "--thread",
        required=True,
        help="Thread ID of the paused run to resume",
    )
    resume_parser.set_defaults(func=cmd_resume)

    # ---- list-threads -------------------------------------------------------
    list_parser = subparsers.add_parser("list-threads", help="List all saved pipeline threads")
    list_parser.set_defaults(func=cmd_list_threads)

    # ---- export -------------------------------------------------------------
    export_parser = subparsers.add_parser(
        "export", help="Export generated code from a thread to disk"
    )
    export_parser.add_argument("--thread", required=True, help="Thread ID to export")
    export_parser.add_argument(
        "--output",
        default="./generated",
        help="Output directory (default: ./generated)",
    )
    export_parser.set_defaults(func=cmd_export)

    return parser


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = _build_parser()
    args = parser.parse_args()

    _configure_logging(args.log_level)
    logger = logging.getLogger(__name__)

    # Validate secrets are present before doing any work
    try:
        _ = settings.figma_token
        _ = settings.google_api_key
    except (KeyError, ValueError) as exc:
        logger.error("Missing required environment variable: %s", exc)
        logger.error("Ensure FIGMA_TOKEN and GOOGLE_API_KEY are set in your .env file.")
        sys.exit(1)

    # C5: LangSmith observability check
    if os.environ.get("LANGCHAIN_TRACING_V2", "false").lower() == "true":
        project = os.environ.get("LANGCHAIN_PROJECT", "figmapi")
        logger.info("[main] ✓ LangSmith tracing ENABLED (project: %s)", project)
    else:
        logger.debug("[main] LangSmith tracing disabled (set LANGCHAIN_TRACING_V2=true to enable)")

    args.func(args)


if __name__ == "__main__":
    main()
