"""
TEST: DATA RESEARCH AND ANALYSIS AGENT
11-Scenario Master Orchestrator Integration Suite (agent/test_orchestrator.py)

Covers Tests #21 - #31:
21. Valid local CSV -> Complete analysis and report generation (discovery/retrieval skipped)
22. Nonexistent local file -> Clear structured failure
23. Invalid or unsupported local file -> Controlled rejection
24. No online candidates found -> Discovery marked failed; downstream steps skipped
25. Candidates found but downloads fail -> Retrieval marked failed; error details retained
26. Downloaded file has no valid time dimension -> Quality audit rejects it; downstream skipped
27. Dataset has incomplete requested coverage -> Actual coverage and gaps reported
28. Statistical analysis fails -> Earlier artifacts retained; downstream stages skipped
29. Chart generation fails -> Statistics retained; partial_success status
30. Report generation fails -> Analysis and charts retained; partial_success status
31. Complete online workflow -> All seven stages execute successfully
"""

import tempfile
from pathlib import Path

import pandas as pd

from agent.orchestrator import ResearchOrchestrator
from agent.planner import PlanStep, TaskPlan
from agent.tools.data_quality import DataQualityAuditor
from agent.tools.dataset_download import RetrievalResult
from agent.tools.dataset_search import DatasetCandidate
from agent.tools.report_tools import ReportGenerator
from agent.tools.stats_tools import StatisticalAnalyzer
from agent.tools.viz_tools import ChartGenerator


class StubBrain:
    """Fast deterministic brain stub for offline integration testing."""

    def think(self, prompt: str, system_instruction: str | None = None, temperature: float = 0.2) -> str:
        return (
            "### Executive Summary\n"
            "Verified empirical series analyzed across the observed period.\n\n"
            "### Key Analytical Findings\n"
            "- Descriptive and in-sample OLS diagnostics computed deterministically.\n\n"
            "### Methodological Notes & Limitations\n"
            "- Small-sample and in-sample linear trend caveats apply."
        )


class StubPlanner:
    """Returns a realistic 6-step TaskPlan matching the exact TaskPlan schema."""

    def create_plan(self, user_query: str, has_local_file: bool = False) -> TaskPlan:
        return TaskPlan(
            research_question=user_query,
            has_local_file=has_local_file,
            research_domain="Macroeconomics",
            research_objective="Evaluate monthly inflation and food price dynamics.",
            primary_variables=["Headline_Inflation", "Food_Inflation"],
            related_variables=[],
            geographical_coverage="Nigeria",
            start_year=2022,
            end_year=2023,
            granularity="monthly",
            require_timestamp=True,
            search_queries=[] if has_local_file else ["Nigeria inflation CSV"],
            statistical_methods=["descriptive_statistics", "ols_linear_trend", "pearson_correlation"],
            assumptions_and_limitations=[
                "Small sample sizes reduce statistical power.",
                "In-sample OLS slopes are descriptive fits, not forecasts.",
            ],
            steps=[
                PlanStep(step_number=1, tool="search_dataset", description="Search online datasets"),
                PlanStep(step_number=2, tool="download_dataset", description="Download candidate dataset"),
                PlanStep(step_number=3, tool="validate_and_clean", description="Audit timestamps and clean"),
                PlanStep(step_number=4, tool="statistical_analysis", description="Compute statistics"),
                PlanStep(step_number=5, tool="visualize", description="Generate charts"),
                PlanStep(step_number=6, tool="generate_report", description="Compile Markdown report"),
            ],
        )


class EmptySearcher:
    def discover(self, plan: TaskPlan, max_results_per_query: int = 3) -> list[DatasetCandidate]:
        return []


class SampleSearcher:
    def discover(self, plan: TaskPlan, max_results_per_query: int = 3) -> list[DatasetCandidate]:
        return [
            DatasetCandidate(
                candidate_id="R1",
                title="Nigeria Inflation CSV",
                url="https://nigerianstat.gov.ng/inflation.csv",
                domain="nigerianstat.gov.ng",
                provider="NBS Nigeria",
                credibility_tier="high",
                access_type="direct_file",
                detected_format="CSV",
                time_dimension_claimed=True,
                claimed_granularity="monthly",
                relevance_score=9,
                composite_score=9.5,
                rationale="Direct official CSV.",
                snippet="Monthly inflation data.",
            )
        ]


class FailingDownloader:
    def retrieve_best_candidate(self, candidates: list[DatasetCandidate], max_attempts: int = 6) -> RetrievalResult:
        return RetrievalResult(
            success=False,
            candidate_id="R1",
            provider="NBS Nigeria",
            credibility_tier="high",
            source_url="https://nigerianstat.gov.ng/inflation.csv",
            retrieval_method="failed",
            downloaded_at_utc="2026-11-14T18:00:00Z",
            error_message="HTTP 503 Service Unavailable",
        )


class WorkingDownloader:
    def __init__(self, file_to_return: Path):
        self.file_to_return = file_to_return

    def retrieve_best_candidate(self, candidates: list[DatasetCandidate], max_attempts: int = 6) -> RetrievalResult:
        return RetrievalResult(
            success=True,
            candidate_id="R1",
            provider="NBS Nigeria",
            credibility_tier="high",
            source_url="https://nigerianstat.gov.ng/inflation.csv",
            retrieval_method="direct_file_download",
            saved_file_path=str(self.file_to_return),
            downloaded_at_utc="2026-11-14T18:00:00Z",
        )


class BrokenAnalyzer:
    def analyze(self, quality_report):
        raise RuntimeError("Simulated statistical solver failure")


class BrokenVisualizer:
    def generate_charts(self, quality_report, stats_report, title_prefix=""):
        raise RuntimeError("Simulated Matplotlib rendering failure")


class BrokenReporter:
    def generate_report(self, plan, quality_report, stats_report, viz_report, retrieval_result=None):
        raise RuntimeError("Simulated report synthesis failure")


def run_orchestrator_tests() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        raw_dir = tmp / "raw"
        proc_dir = tmp / "processed"
        tables_dir = tmp / "tables"
        charts_dir = tmp / "charts"
        reports_dir = tmp / "reports"
        for d in (raw_dir, proc_dir, tables_dir, charts_dir, reports_dir):
            d.mkdir(parents=True, exist_ok=True)

        valid_csv = raw_dir / "valid_inflation.csv"
        pd.DataFrame({
            "Year": [2023, 2023, 2023, 2023, 2023],
            "Month": ["Jan", "Feb", "Mar", "May", "Jun"],
            "Headline_Inflation": [21.82, 21.91, 22.04, 22.41, 22.79],
            "Food_Inflation": [24.32, 24.35, 24.45, 24.82, 25.25],
        }).to_csv(valid_csv, index=False)

        undated_csv = raw_dir / "undated.csv"
        pd.DataFrame({
            "State": ["Lagos", "Rivers", "Kano", "Abuja"],
            "Inflation": [22.1, 21.8, 23.0, 21.5],
        }).to_csv(undated_csv, index=False)

        bad_ext_file = raw_dir / "notes.txt"
        bad_ext_file.write_text("Not a tabular dataset", encoding="utf-8")

        def make_orch(**overrides) -> ResearchOrchestrator:
            brain = StubBrain()
            return ResearchOrchestrator(
                brain=brain,  # type: ignore[arg-type]
                planner=overrides.get("planner", StubPlanner()),  # type: ignore[arg-type]
                searcher=overrides.get("searcher"),
                downloader=overrides.get("downloader"),
                auditor=DataQualityAuditor(processed_dir=proc_dir),
                analyzer=overrides.get("analyzer", StatisticalAnalyzer(tables_dir=tables_dir)),
                visualizer=overrides.get("visualizer", ChartGenerator(charts_dir=charts_dir)),
                reporter=overrides.get("reporter", ReportGenerator(brain=brain, reports_dir=reports_dir)),  # type: ignore[arg-type]
                max_network_retries=1,
            )

        outcomes: list[tuple[str, bool, str]] = []

        # 21. Valid local CSV -> Complete analysis and report generation
        r21 = make_orch().run("Analyze Nigeria inflation", local_file_path=valid_csv)
        step_statuses_21 = {s.tool: s.status for s in r21.plan.steps}
        ok21 = (
            r21.status == "completed"
            and step_statuses_21["search_dataset"] == "skipped"
            and step_statuses_21["download_dataset"] == "skipped"
            and r21.final_report is not None
        )
        outcomes.append(("21. Valid local CSV end-to-end", ok21, f"status={r21.status}"))

        # 22. Nonexistent local file -> Clear structured failure
        r22 = make_orch().run("Analyze Nigeria inflation", local_file_path=raw_dir / "missing.csv")
        outcomes.append(("22. Nonexistent local file rejected", r22.status == "failed" and not r22.success, f"err={r22.error_message[:38]}..."))

        # 23. Invalid or unsupported local file -> Controlled rejection
        r23 = make_orch().run("Analyze Nigeria inflation", local_file_path=bad_ext_file)
        outcomes.append(("23. Unsupported local extension rejected", r23.status == "failed" and not r23.success, f"err={r23.error_message[:38]}..."))

        # 24. No online candidates found -> Discovery failed; downstream skipped
        r24 = make_orch(searcher=EmptySearcher()).run("Analyze Nigeria inflation")
        st24 = {s.tool: s.status for s in r24.plan.steps}
        ok24 = r24.status == "failed" and st24["search_dataset"] == "failed" and st24["validate_and_clean"] == "skipped"
        outcomes.append(("24. No online candidates -> downstream skipped", ok24, f"dl_step={st24['download_dataset']}"))

        # 25. Candidates found but downloads fail -> Retrieval failed; error retained
        r25 = make_orch(searcher=SampleSearcher(), downloader=FailingDownloader()).run("Analyze Nigeria inflation")
        ok25 = r25.status == "failed" and len(r25.candidates) == 1 and r25.retrieval_result is not None
        outcomes.append(("25. Download fails -> error & candidates kept", ok25, f"err={r25.error_message[:38]}..."))

        # 26. Downloaded file has no valid time dimension -> Quality audit rejects it
        r26 = make_orch(searcher=SampleSearcher(), downloader=WorkingDownloader(undated_csv)).run("Analyze Nigeria inflation")
        ok26 = r26.status == "failed" and r26.quality_report is not None and not r26.quality_report.passed
        outcomes.append(("26. Undated downloaded file rejected", ok26, f"qa_status={r26.quality_report.temporal_verification_status}"))

        # 27. Dataset has incomplete requested coverage -> Actual coverage and gaps reported
        ok27 = (
            r21.alignment_check is not None
            and r21.alignment_check.coverage_status == "partial_coverage"
            and r21.quality_report.temporal_gaps_detected == 1
        )
        outcomes.append(("27. Incomplete coverage & gaps reported", ok27, f"cov={r21.alignment_check.requested_coverage_pct}%, gaps={r21.quality_report.temporal_gaps_detected}"))

        # 28. Statistical analysis fails -> Earlier artifacts retained; downstream skipped
        r28 = make_orch(analyzer=BrokenAnalyzer()).run("Analyze Nigeria inflation", local_file_path=valid_csv)
        st28 = {s.tool: s.status for s in r28.plan.steps}
        ok28 = r28.status == "failed" and r28.quality_report is not None and st28["visualize"] == "skipped"
        outcomes.append(("28. Stats fails -> QA kept, viz skipped", ok28, f"viz_step={st28['visualize']}"))

        # 29. Chart generation fails -> Statistics retained; partial_success
        r29 = make_orch(visualizer=BrokenVisualizer()).run("Analyze Nigeria inflation", local_file_path=valid_csv)
        ok29 = r29.status == "partial_success" and r29.stats_report is not None and r29.final_report is not None
        outcomes.append(("29. Chart fails -> stats & report preserved", ok29, f"status={r29.status}"))

        # 30. Report generation fails -> Analysis and charts retained; partial_success
        r30 = make_orch(reporter=BrokenReporter()).run("Analyze Nigeria inflation", local_file_path=valid_csv)
        ok30 = r30.status == "partial_success" and r30.stats_report is not None and len(r30.viz_report.charts_generated) >= 1
        outcomes.append(("30. Report fails -> stats & charts preserved", ok30, f"status={r30.status}"))

        # 31. Complete online workflow -> All stages execute successfully
        r31 = make_orch(searcher=SampleSearcher(), downloader=WorkingDownloader(valid_csv)).run("Analyze Nigeria inflation")
        st31 = [s.status for s in r31.plan.steps]
        ok31 = r31.status == "completed" and all(s == "completed" for s in st31) and r31.final_report is not None
        outcomes.append(("31. Complete online 7-stage workflow", ok31, f"steps={st31}"))

        print("=" * 78)
        print("ORCHESTRATOR — 11-SCENARIO INTEGRATION SUITE (TESTS #21 - #31)")
        print("=" * 78)
        passed = 0
        for label, ok, detail in outcomes:
            tag = "PASS" if ok else "FAIL"
            if ok:
                passed += 1
            print(f"[{tag}] {label:<44} ({detail})")
        print("=" * 78)
        print(f"SUMMARY: {passed}/{len(outcomes)} SCENARIOS PASSED")
        print("=" * 78)


if __name__ == "__main__":
    run_orchestrator_tests()