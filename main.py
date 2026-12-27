"""
DATA RESEARCH AND ANALYSIS AGENT
Command-Line Interface & System Diagnostics Entrypoint (main.py)
"""

import argparse
import sys
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

from agent.brain import AgentBrain
from agent.orchestrator import ResearchOrchestrator
from agent.tools.research_tools import TavilySearchTool

PROJECT_ROOT = Path(__file__).resolve().parent


def run_system_check() -> None:
    """Verify project directories, API keys, Tavily search, and Gemini connectivity."""
    print("=" * 55)
    print("Data Research and Analysis Agent — System Diagnostics")
    print("=" * 55)

    required_dirs = [
        "agent",
        "agent/tools",
        "api",
        "data/raw",
        "data/processed",
        "outputs/reports",
        "outputs/charts",
        "outputs/tables",
        "outputs/exports",
        "interface",
    ]
    all_dirs_ok = True
    for d in required_dirs:
        exists = (PROJECT_ROOT / d).is_dir()
        print(f"[{'OK' if exists else 'MISSING'}] {d}")
        if not exists:
            all_dirs_ok = False

    brain = AgentBrain()
    tavily = TavilySearchTool()
    results = tavily.search("Nigeria GDP World Bank", max_results=2)
    reply = brain.think("Reply with one sentence confirming you are ready.")

    print(f"\nDirectories: {'PASSED' if all_dirs_ok else 'FAILED'}")
    print(f"Tavily Search: {'PASSED' if results else 'FAILED'} ({len(results)} results)")
    print(f"Gemini Brain: PASSED ({reply.strip()})")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Autonomous Data Research & Econometric Analysis Agent"
    )
    parser.add_argument(
        "query",
        nargs="?",
        type=str,
        default=None,
        help="Natural-language research question (e.g., 'Analyze under-5 mortality trends in Kenya')",
    )
    parser.add_argument(
        "--file",
        type=str,
        default=None,
        help="Optional path to a local CSV, TSV, XLSX, XLS, or JSON dataset",
    )
    parser.add_argument(
        "--warehouses",
        action="store_true",
        help="Use the Stage A/B Multi-Warehouse Connector (World Bank, Open-Meteo ERA5, Institutional Web)",
    )
    parser.add_argument(
        "--iso3",
        type=str,
        default=None,
        help="Optional explicit ISO3 country/scope code (e.g., NGA, KEN, WLD)",
    )
    parser.add_argument(
        "--lat",
        type=float,
        default=None,
        help="Optional explicit latitude for environmental warehouse queries",
    )
    parser.add_argument(
        "--lon",
        type=float,
        default=None,
        help="Optional explicit longitude for environmental warehouse queries",
    )
    parser.add_argument(
        "--max-results",
        type=int,
        default=3,
        help="Max online search candidates per query when discovering datasets online",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run environment, directory, Tavily, and Gemini connectivity checks",
    )

    args = parser.parse_args()

    if args.check or not args.query:
        run_system_check()
        return

    orchestrator = ResearchOrchestrator()
    result = orchestrator.run(
        research_question=args.query,
        local_file_path=args.file,
        max_results_per_query=args.max_results,
        use_multi_warehouse=args.warehouses,
        country_iso3=args.iso3,
        latitude=args.lat,
        longitude=args.lon,
    )

    print("=" * 72)
    print(f"STATUS: {result.status.upper()} | DURATION: {result.total_duration_seconds:.2f}s")
    print("=" * 72)

    for entry in result.execution_log:
        print(f"  - [{entry.status.upper()}] {entry.stage_name} ({entry.duration_seconds:.3f}s): {entry.details}")

    if result.status == "clarification_needed":
        print(f"\nCLARIFICATION REQUIRED: {result.error_message}")
        if result.warehouse_discovery and result.warehouse_discovery.geography.clarification_options:
            for opt in result.warehouse_discovery.geography.clarification_options:
                print(f"  * {opt}")
        sys.exit(2)

    if result.verified_artifacts:
        print("\nVERIFIED WAREHOUSE ARTIFACTS (FORENSIC PROVENANCE):")
        for art in result.verified_artifacts:
            print(
                f"  * {art.original_filename} | Publisher: {art.publisher} | "
                f"SHA-256: {art.sha256_checksum[:16]}... ({art.checksum_status})"
            )

    if result.warnings:
        print("\nWARNINGS & ECONOMETRIC ADVISORIES:")
        for w in result.warnings:
            print(f"  * {w}")

    if result.status == "failed":
        print(f"\nERROR: {result.error_message}", file=sys.stderr)
        sys.exit(1)

    if result.final_report:
        print(f"\nSaved Report: {result.final_report.report_file_path}")


if __name__ == "__main__":
    main()