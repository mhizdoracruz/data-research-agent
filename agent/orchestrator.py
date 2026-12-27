"""
DATA RESEARCH AND ANALYSIS AGENT
Production Master Pipeline Orchestrator (agent/orchestrator.py)

Responsibilities:
1. Validate local file inputs upfront (existence, file type, supported extension).
2. Coordinate all 7 pipeline stages with stage-level exception isolation and retry policy:
  - Stage 1: Task Planning (TaskPlanner)
  - Stage 2: Online Dataset Discovery (DatasetSearcher or MultiWarehouseConnector) [skipped when local file supplied]
  - Stage 3: Dataset Retrieval & Forensic Verification (DatasetDownloader or MultiWarehouseConnector)
  - Stage 4: Temporal & Structural Quality Audit (DataQualityAuditor)
  - Stage 5: Post-Retrieval Research Alignment & Variable Compatibility Verification
  - Stage 6: Econometric & Statistical Analysis (StatisticalAnalyzer)
  - Stage 7: Visualization & Grounded Report Synthesis (ChartGenerator + ReportGenerator)
3. Track every stage with start/end UTC timestamps, elapsed duration, structured execution logs,
   and step-number-aware status updates ('completed', 'skipped', 'failed').
4. Preserve all intermediate artifacts upon partial or full failure and return a structured
   PipelineResult with explicit termination status ('completed', 'partial_success', 'clarification_needed', 'failed').
"""

import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Literal, TypeVar
from urllib.parse import urlparse

from pydantic import BaseModel, Field

from agent.brain import AgentBrain
from agent.planner import TaskPlan, TaskPlanner
from agent.tools.data_quality import DataQualityAuditor, DataQualityReport
from agent.tools.dataset_download import DatasetDownloader, RetrievalResult
from agent.tools.dataset_search import DatasetCandidate, DatasetSearcher
from agent.tools.report_tools import GeneratedReport, ReportGenerator
from agent.tools.stats_tools import StatisticalAnalysisReport, StatisticalAnalyzer
from agent.tools.viz_tools import ChartGenerator, VisualizationReport
from api.warehouses import (
    DiscoveryResponse,
    MultiWarehouseConnector,
    VerifiedDatasetArtifact,
    WarehouseDatasetOption,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SUPPORTED_LOCAL_EXTENSIONS = {".csv", ".tsv", ".xlsx", ".xls", ".json"}

T = TypeVar("T")


# ============================================================
# 1. EXECUTION TRACKING & PIPELINE RESULT SCHEMAS
# ============================================================

class StageLogEntry(BaseModel):
    """Structured telemetry record for a single pipeline stage."""

    stage_name: str
    step_number: int | None = None
    status: Literal["completed", "skipped", "partial_success", "failed"]
    started_at_utc: str
    finished_at_utc: str
    duration_seconds: float
    attempts: int = 1
    details: str
    error: str | None = None


class ResearchAlignmentCheck(BaseModel):
    """Post-retrieval verification comparing audited dataset against TaskPlan requirements."""

    matched_variables: list[str] = Field(default_factory=list)
    unmatched_requested_variables: list[str] = Field(default_factory=list)
    variable_compatibility_ok: bool = True
    compatibility_notes: list[str] = Field(default_factory=list)
    requested_start_year: int | None = None
    requested_end_year: int | None = None
    verified_start_date: str | None = None
    verified_end_date: str | None = None
    requested_coverage_pct: float | None = None
    coverage_status: Literal["full_or_unconstrained", "partial_coverage", "out_of_range"] = "full_or_unconstrained"


class PipelineResult(BaseModel):
    """Complete execution state, telemetry log, and preserved artifacts from a research run."""

    status: Literal["completed", "partial_success", "clarification_needed", "failed"]
    success: bool
    started_at_utc: str
    finished_at_utc: str
    total_duration_seconds: float

    plan: TaskPlan | None = None
    warehouse_discovery: DiscoveryResponse | None = None
    candidates: list[DatasetCandidate] = Field(default_factory=list)
    verified_artifacts: list[VerifiedDatasetArtifact] = Field(default_factory=list)
    retrieval_result: RetrievalResult | None = None
    quality_report: DataQualityReport | None = None
    alignment_check: ResearchAlignmentCheck | None = None
    stats_report: StatisticalAnalysisReport | None = None
    viz_report: VisualizationReport | None = None
    final_report: GeneratedReport | None = None

    execution_log: list[StageLogEntry] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    error_message: str | None = None


# ============================================================
# 2. MASTER RESEARCH ORCHESTRATOR
# ============================================================

class ResearchOrchestrator:
    """Executes the autonomous data research lifecycle with full fault isolation."""

    def __init__(
        self,
        brain: AgentBrain | None = None,
        planner: TaskPlanner | None = None,
        searcher: DatasetSearcher | None = None,
        downloader: DatasetDownloader | None = None,
        warehouse_connector: MultiWarehouseConnector | None = None,
        auditor: DataQualityAuditor | None = None,
        analyzer: StatisticalAnalyzer | None = None,
        visualizer: ChartGenerator | None = None,
        reporter: ReportGenerator | None = None,
        max_network_retries: int = 2,
    ):
        self.brain = brain or AgentBrain()
        self.planner = planner or TaskPlanner(brain=self.brain)
        self._custom_searcher = searcher
        self._custom_downloader = downloader
        self.warehouse_connector = warehouse_connector or MultiWarehouseConnector()
        self.auditor = auditor or DataQualityAuditor()
        self.analyzer = analyzer or StatisticalAnalyzer()
        self.visualizer = visualizer or ChartGenerator()
        self.reporter = reporter or ReportGenerator(brain=self.brain)
        self.max_network_retries = max(1, max_network_retries)

    @staticmethod
    def _now_utc() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _set_step_status(
        plan: TaskPlan | None,
        tool_name: str,
        status: Literal["pending", "in_progress", "completed", "skipped", "failed"],
        step_number: int | None = None,
    ) -> None:
        """Update specific plan step(s) safely by step_number and tool name."""
        if plan is None:
            return
        for step in plan.steps:
            if step_number is not None:
                if step.step_number == step_number and step.tool == tool_name:
                    step.status = status
                    return
            elif step.tool == tool_name and step.status in ("pending", "in_progress"):
                step.status = status
                return

    @staticmethod
    def _skip_remaining_pending_steps(plan: TaskPlan | None) -> None:
        """Mark all downstream pending steps as 'skipped' after an upstream failure."""
        if plan is None:
            return
        for step in plan.steps:
            if step.status == "pending":
                step.status = "skipped"

    @staticmethod
    def _find_step_number(plan: TaskPlan | None, tool_name: str) -> int | None:
        if plan is None:
            return None
        for step in plan.steps:
            if step.tool == tool_name and step.status == "pending":
                return step.step_number
        for step in plan.steps:
            if step.tool == tool_name:
                return step.step_number
        return None

    def _run_with_retry(self, fn: Callable[[], T], max_attempts: int) -> tuple[T, int]:
        """Execute transient network operations with bounded retry recovery."""
        last_exc: Exception | None = None
        for attempt in range(1, max_attempts + 1):
            try:
                return fn(), attempt
            except Exception as exc:
                last_exc = exc
                if attempt < max_attempts:
                    time.sleep(0.5 * attempt)
        assert last_exc is not None
        raise last_exc

    @staticmethod
    def _validate_local_file(local_file_path: str | Path) -> Path:
        """Verify local file exists, is a regular file, and has a supported tabular extension."""
        path = Path(local_file_path)
        if not path.is_absolute():
            path = PROJECT_ROOT / path

        if not path.exists():
            raise FileNotFoundError(f"Supplied local dataset does not exist: {path}")
        if not path.is_file():
            raise ValueError(f"Supplied local path is not a regular file: {path}")
        if path.suffix.lower() not in SUPPORTED_LOCAL_EXTENSIONS:
            raise ValueError(
                f"Unsupported local file format '{path.suffix}'. "
                f"Supported formats: {sorted(SUPPORTED_LOCAL_EXTENSIONS)}"
            )
        return path

    @staticmethod
    def _verify_research_alignment(
        plan: TaskPlan,
        quality_report: DataQualityReport,
    ) -> ResearchAlignmentCheck:
        """
        Verify post-audit variables, unit compatibility, and temporal coverage
        against the requested TaskPlan criteria.
        """
        available_cols = quality_report.usable_numeric_variables or quality_report.numeric_variables
        available_lower = {c.lower(): c for c in available_cols}

        requested_vars = list(plan.primary_variables) + list(plan.related_variables)
        matched: list[str] = []
        unmatched: list[str] = []

        for req in requested_vars:
            req_tokens = {tok for tok in req.lower().replace("_", " ").split() if len(tok) > 2}
            found = None
            for col_low, col_orig in available_lower.items():
                col_tokens = {tok for tok in col_low.replace("_", " ").split() if len(tok) > 2}
                if req.lower() in col_low or col_low in req.lower() or (req_tokens and req_tokens.intersection(col_tokens)):
                    found = col_orig
                    break
            if found:
                if found not in matched:
                    matched.append(found)
            else:
                unmatched.append(req)

        compat_notes: list[str] = []
        compat_ok = True

        if not matched and requested_vars:
            compat_notes.append(
                f"Requested variables {requested_vars} did not directly match column names {available_cols}; "
                "proceeding with available verified numeric series."
            )

        unit_map = {
            c.column_name: c.detected_unit
            for c in quality_report.column_audits
            if c.column_name in available_cols
        }
        distinct_units = set(unit_map.values())
        if len(distinct_units) > 1:
            compat_notes.append(
                f"Mixed measurement units detected across variables ({unit_map}); "
                "interpret cross-variable slopes and visual scales carefully."
            )

        if not quality_report.frequency_consistent:
            compat_ok = False
            compat_notes.append(
                f"Dataset frequency ('{quality_report.verified_granularity}') differs from "
                f"requested granularity ('{plan.granularity}')."
            )

        cov_pct = quality_report.requested_coverage_pct
        if cov_pct is None:
            cov_status: Literal["full_or_unconstrained", "partial_coverage", "out_of_range"] = "full_or_unconstrained"
        elif cov_pct == 0.0:
            cov_status = "out_of_range"
            compat_notes.append(
                f"Observed dates ({quality_report.verified_start_date} to {quality_report.verified_end_date}) "
                f"do not overlap requested years ({plan.start_year}–{plan.end_year})."
            )
        elif cov_pct < 100.0:
            cov_status = "partial_coverage"
            compat_notes.append(
                f"Partial temporal coverage: dataset covers {cov_pct:.1f}% of requested years "
                f"({plan.start_year}–{plan.end_year}), with {quality_report.temporal_gaps_detected} internal period gap(s)."
            )
        else:
            cov_status = "full_or_unconstrained"

        return ResearchAlignmentCheck(
            matched_variables=matched,
            unmatched_requested_variables=unmatched,
            variable_compatibility_ok=compat_ok,
            compatibility_notes=compat_notes,
            requested_start_year=plan.start_year,
            requested_end_year=plan.end_year,
            verified_start_date=quality_report.verified_start_date,
            verified_end_date=quality_report.verified_end_date,
            requested_coverage_pct=cov_pct,
            coverage_status=cov_status,
        )

    def _invoke_downloader(
        self,
        downloader: DatasetDownloader,
        candidates: list[DatasetCandidate],
    ) -> RetrievalResult | None:
        """Reconcile retrieve_best_candidate() vs download() method signatures."""
        if hasattr(downloader, "retrieve_best_candidate"):
            return downloader.retrieve_best_candidate(candidates, max_attempts=6)
        if hasattr(downloader, "download"):
            return downloader.download(candidates)  # type: ignore[call-arg]
        raise AttributeError("Downloader exposes neither 'retrieve_best_candidate' nor 'download'.")

    @staticmethod
    def _warehouse_option_to_candidate(opt: WarehouseDatasetOption) -> DatasetCandidate:
        """Bridge a verified WarehouseDatasetOption into the DatasetCandidate schema."""
        parsed_host = (urlparse(opt.source_url).hostname or opt.publisher).lower()
        cred_tier_map: dict[str, Literal["high", "medium", "low"]] = {
            "official_api": "high",
            "official_institutional_repository": "high",
            "academic_journal_repository": "medium",
            "open_dataset_repository": "medium",
        }
        cred_tier = cred_tier_map.get(opt.source_classification, "low")

        access_map: dict[str, Literal["direct_file", "data_portal", "document_or_article"]] = {
            "direct_api_endpoint": "direct_file",
            "direct_tabular_file": "direct_file",
            "verified_repository_endpoint": "data_portal",
        }
        access_type = access_map.get(opt.qualification, "document_or_article")

        granularity: Literal["daily", "monthly", "quarterly", "yearly", "unknown"] = (
            "daily" if opt.provider_key == "open_meteo_archive"
            else ("yearly" if opt.provider_key == "world_bank_api" else "unknown")
        )
        raw_score = opt.ranking.total_score if opt.ranking else 0.5
        int_relevance = max(1, min(10, int(round(raw_score * 10))))

        return DatasetCandidate(
            candidate_id=opt.candidate_id,
            title=opt.title,
            url=opt.source_url,
            domain=parsed_host,
            snippet=opt.description or opt.coverage_note,
            provider=opt.publisher,
            credibility_tier=cred_tier,
            access_type=access_type,
            detected_format=opt.detected_format,
            time_dimension_claimed=bool(opt.coverage_start_year or opt.coverage_end_year or granularity != "unknown"),
            claimed_granularity=granularity,
            relevance_score=int_relevance,
            composite_score=round(raw_score * 100, 2),
            rationale=opt.ranking.explanation if opt.ranking else opt.coverage_note,
        )

    def discover_warehouses(
        self,
        research_question: str,
        country_iso3: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> DiscoveryResponse:
        """Stage B helper: Run multi-warehouse discovery with geography & qualification checks."""
        return self.warehouse_connector.discover(
            topic=research_question,
            country_iso3=country_iso3,
            latitude=latitude,
            longitude=longitude,
        )

    def run_with_selected_candidates(
        self,
        research_question: str,
        selected_options: list[WarehouseDatasetOption],
    ) -> PipelineResult:
        """
        Stage B execution path: Fetch, SHA-256 verify, optionally merge selected warehouse
        candidates, and execute Stages 4–7 with full forensic provenance attached.
        """
        if not selected_options:
            now_ts = self._now_utc()
            return PipelineResult(
                status="failed",
                success=False,
                started_at_utc=now_ts,
                finished_at_utc=now_ts,
                total_duration_seconds=0.0,
                error_message="At least one WarehouseDatasetOption must be selected.",
            )

        if len(selected_options) == 1:
            art = self.warehouse_connector.fetch_and_verify(selected_options[0])
            if art.retrieval_status != "retrieved_ok" or art.data_validation_status != "validated_tabular_structure":
                now_ts = self._now_utc()
                return PipelineResult(
                    status="failed",
                    success=False,
                    started_at_utc=now_ts,
                    finished_at_utc=now_ts,
                    total_duration_seconds=0.0,
                    verified_artifacts=[art],
                    error_message=art.failure_reason or "Selected candidate failed retrieval or structural validation.",
                )
            artifacts = [art]
            target_csv = art.processed_table_path
        else:
            try:
                artifacts, merged_path = self.warehouse_connector.fetch_and_merge_indicators(selected_options)
                target_csv = str(merged_path.relative_to(PROJECT_ROOT))
            except Exception as exc:
                now_ts = self._now_utc()
                return PipelineResult(
                    status="failed",
                    success=False,
                    started_at_utc=now_ts,
                    finished_at_utc=now_ts,
                    total_duration_seconds=0.0,
                    error_message=f"Multi-indicator merge failed: {exc}",
                )

        res = self.run(
            research_question=research_question,
            local_file_path=target_csv,
        )
        res.verified_artifacts = artifacts
        res.candidates = [self._warehouse_option_to_candidate(o) for o in selected_options]
        return res

    def run(
        self,
        research_question: str,
        local_file_path: str | Path | None = None,
        max_results_per_query: int = 3,
        use_multi_warehouse: bool = False,
        country_iso3: str | None = None,
        latitude: float | None = None,
        longitude: float | None = None,
    ) -> PipelineResult:
        """Execute the end-to-end research pipeline with structured telemetry and fault recovery."""
        pipeline_t0 = time.perf_counter()
        pipeline_started = self._now_utc()
        execution_log: list[StageLogEntry] = []
        warnings: list[str] = []

        has_local = local_file_path is not None
        validated_local_path: Path | None = None

        # Pre-flight validation for local files
        if has_local:
            t0 = time.perf_counter()
            s_utc = self._now_utc()
            try:
                validated_local_path = self._validate_local_file(local_file_path)  # type: ignore[arg-type]
                execution_log.append(
                    StageLogEntry(
                        stage_name="local_file_validation",
                        status="completed",
                        started_at_utc=s_utc,
                        finished_at_utc=self._now_utc(),
                        duration_seconds=round(time.perf_counter() - t0, 4),
                        details=f"Validated local file '{validated_local_path.name}'.",
                    )
                )
            except Exception as exc:
                execution_log.append(
                    StageLogEntry(
                        stage_name="local_file_validation",
                        status="failed",
                        started_at_utc=s_utc,
                        finished_at_utc=self._now_utc(),
                        duration_seconds=round(time.perf_counter() - t0, 4),
                        details="Local file pre-flight check failed.",
                        error=str(exc),
                    )
                )
                return PipelineResult(
                    status="failed",
                    success=False,
                    started_at_utc=pipeline_started,
                    finished_at_utc=self._now_utc(),
                    total_duration_seconds=round(time.perf_counter() - pipeline_t0, 4),
                    execution_log=execution_log,
                    error_message=str(exc),
                )

        # ------------------------------------------------------------
        # Stage 1: Task Planning
        # ------------------------------------------------------------
        t0 = time.perf_counter()
        s_utc = self._now_utc()
        try:
            plan = self.planner.create_plan(
                user_query=research_question,
                has_local_file=has_local,
            )
            execution_log.append(
                StageLogEntry(
                    stage_name="task_planning",
                    status="completed",
                    started_at_utc=s_utc,
                    finished_at_utc=self._now_utc(),
                    duration_seconds=round(time.perf_counter() - t0, 4),
                    details=f"Generated {len(plan.steps)}-step plan for domain '{plan.research_domain}'.",
                )
            )
        except Exception as exc:
            execution_log.append(
                StageLogEntry(
                    stage_name="task_planning",
                    status="failed",
                    started_at_utc=s_utc,
                    finished_at_utc=self._now_utc(),
                    duration_seconds=round(time.perf_counter() - t0, 4),
                    details="Task planning failed.",
                    error=str(exc),
                )
            )
            return PipelineResult(
                status="failed",
                success=False,
                started_at_utc=pipeline_started,
                finished_at_utc=self._now_utc(),
                total_duration_seconds=round(time.perf_counter() - pipeline_t0, 4),
                execution_log=execution_log,
                error_message=f"Task planning failed: {exc}",
            )

        warehouse_discovery: DiscoveryResponse | None = None
        verified_artifacts: list[VerifiedDatasetArtifact] = []
        candidates: list[DatasetCandidate] = []
        retrieval_result: RetrievalResult | None = None
        target_dataset_path: Path

        # ------------------------------------------------------------
        # Stages 2 & 3: Online Discovery & Retrieval (or Skipped if Local)
        # ------------------------------------------------------------
        if has_local and validated_local_path is not None:
            target_dataset_path = validated_local_path
            search_step_num = self._find_step_number(plan, "search_dataset")
            dl_step_num = self._find_step_number(plan, "download_dataset")
            self._set_step_status(plan, "search_dataset", "skipped", step_number=search_step_num)
            self._set_step_status(plan, "download_dataset", "skipped", step_number=dl_step_num)

            now_ts = self._now_utc()
            execution_log.append(
                StageLogEntry(
                    stage_name="online_discovery",
                    step_number=search_step_num,
                    status="skipped",
                    started_at_utc=now_ts,
                    finished_at_utc=now_ts,
                    duration_seconds=0.0,
                    details="Skipped online discovery because a local dataset was supplied.",
                )
            )
            execution_log.append(
                StageLogEntry(
                    stage_name="dataset_retrieval",
                    step_number=dl_step_num,
                    status="skipped",
                    started_at_utc=now_ts,
                    finished_at_utc=now_ts,
                    duration_seconds=0.0,
                    details="Skipped online retrieval because a local dataset was supplied.",
                )
            )
        elif use_multi_warehouse and self._custom_searcher is None and self._custom_downloader is None:
            # Stage B Multi-Warehouse Discovery & Forensic Verification Path
            search_step_num = self._find_step_number(plan, "search_dataset")
            self._set_step_status(plan, "search_dataset", "in_progress", step_number=search_step_num)
            t0 = time.perf_counter()
            s_utc = self._now_utc()
            try:
                warehouse_discovery = self.warehouse_connector.discover(
                    topic=research_question,
                    country_iso3=country_iso3,
                    latitude=latitude,
                    longitude=longitude,
                )
            except Exception as exc:
                self._set_step_status(plan, "search_dataset", "failed", step_number=search_step_num)
                self._skip_remaining_pending_steps(plan)
                execution_log.append(
                    StageLogEntry(
                        stage_name="online_discovery",
                        step_number=search_step_num,
                        status="failed",
                        started_at_utc=s_utc,
                        finished_at_utc=self._now_utc(),
                        duration_seconds=round(time.perf_counter() - t0, 4),
                        details="Multi-warehouse discovery raised an exception.",
                        error=str(exc),
                    )
                )
                return PipelineResult(
                    status="failed",
                    success=False,
                    started_at_utc=pipeline_started,
                    finished_at_utc=self._now_utc(),
                    total_duration_seconds=round(time.perf_counter() - pipeline_t0, 4),
                    plan=plan,
                    execution_log=execution_log,
                    error_message=f"Multi-warehouse discovery failed: {exc}",
                )

            if warehouse_discovery.geography.clarification_needed and not warehouse_discovery.ranked_candidates:
                self._set_step_status(plan, "search_dataset", "skipped", step_number=search_step_num)
                self._skip_remaining_pending_steps(plan)
                prompt_msg = (
                    warehouse_discovery.geography.clarification_prompt
                    or "Clarification required on geographic scope before retrieving warehouse data."
                )
                execution_log.append(
                    StageLogEntry(
                        stage_name="online_discovery",
                        step_number=search_step_num,
                        status="skipped",
                        started_at_utc=s_utc,
                        finished_at_utc=self._now_utc(),
                        duration_seconds=round(time.perf_counter() - t0, 4),
                        details="Paused for geography disambiguation (C02).",
                        error=prompt_msg,
                    )
                )
                return PipelineResult(
                    status="clarification_needed",
                    success=False,
                    started_at_utc=pipeline_started,
                    finished_at_utc=self._now_utc(),
                    total_duration_seconds=round(time.perf_counter() - pipeline_t0, 4),
                    plan=plan,
                    warehouse_discovery=warehouse_discovery,
                    execution_log=execution_log,
                    error_message=prompt_msg,
                )

            ranked_opts = warehouse_discovery.ranked_candidates
            if not ranked_opts:
                self._set_step_status(plan, "search_dataset", "failed", step_number=search_step_num)
                self._skip_remaining_pending_steps(plan)
                execution_log.append(
                    StageLogEntry(
                        stage_name="online_discovery",
                        step_number=search_step_num,
                        status="failed",
                        started_at_utc=s_utc,
                        finished_at_utc=self._now_utc(),
                        duration_seconds=round(time.perf_counter() - t0, 4),
                        details="Multi-warehouse discovery returned 0 qualified candidates.",
                        error="No qualified warehouse dataset candidates found.",
                    )
                )
                return PipelineResult(
                    status="failed",
                    success=False,
                    started_at_utc=pipeline_started,
                    finished_at_utc=self._now_utc(),
                    total_duration_seconds=round(time.perf_counter() - pipeline_t0, 4),
                    plan=plan,
                    warehouse_discovery=warehouse_discovery,
                    execution_log=execution_log,
                    error_message="No qualified warehouse dataset candidates found.",
                )

            candidates = [self._warehouse_option_to_candidate(o) for o in ranked_opts]
            self._set_step_status(plan, "search_dataset", "completed", step_number=search_step_num)
            execution_log.append(
                StageLogEntry(
                    stage_name="online_discovery",
                    step_number=search_step_num,
                    status="completed",
                    started_at_utc=s_utc,
                    finished_at_utc=self._now_utc(),
                    duration_seconds=round(time.perf_counter() - t0, 4),
                    details=f"Qualified {len(ranked_opts)} warehouse candidate(s) across {len(warehouse_discovery.grouped_warehouses)} source(s).",
                )
            )

            # Stage 3: Forensic Fetch & SHA-256 Verification
            dl_step_num = self._find_step_number(plan, "download_dataset")
            self._set_step_status(plan, "download_dataset", "in_progress", step_number=dl_step_num)
            t0 = time.perf_counter()
            s_utc = self._now_utc()

            selected_art: VerifiedDatasetArtifact | None = None
            for opt in ranked_opts[:3]:
                art = self.warehouse_connector.fetch_and_verify(opt)
                verified_artifacts.append(art)
                if art.retrieval_status == "retrieved_ok" and art.data_validation_status == "validated_tabular_structure":
                    selected_art = art
                    break

            if selected_art is None or not selected_art.processed_table_path:
                err_detail = (
                    verified_artifacts[-1].failure_reason
                    if verified_artifacts and verified_artifacts[-1].failure_reason
                    else "Top warehouse candidates failed forensic download or structural validation."
                )
                self._set_step_status(plan, "download_dataset", "failed", step_number=dl_step_num)
                self._skip_remaining_pending_steps(plan)
                execution_log.append(
                    StageLogEntry(
                        stage_name="dataset_retrieval",
                        step_number=dl_step_num,
                        status="failed",
                        started_at_utc=s_utc,
                        finished_at_utc=self._now_utc(),
                        duration_seconds=round(time.perf_counter() - t0, 4),
                        details="Forensic warehouse retrieval failed.",
                        error=err_detail,
                    )
                )
                return PipelineResult(
                    status="failed",
                    success=False,
                    started_at_utc=pipeline_started,
                    finished_at_utc=self._now_utc(),
                    total_duration_seconds=round(time.perf_counter() - pipeline_t0, 4),
                    plan=plan,
                    warehouse_discovery=warehouse_discovery,
                    candidates=candidates,
                    verified_artifacts=verified_artifacts,
                    execution_log=execution_log,
                    error_message=f"Warehouse retrieval failed: {err_detail}",
                )

            target_dataset_path = PROJECT_ROOT / selected_art.processed_table_path
            cred_tier_map: dict[str, Literal["high", "medium", "low"]] = {
                "official_api": "high",
                "official_institutional_repository": "high",
                "academic_journal_repository": "medium",
                "open_dataset_repository": "medium",
            }
            retrieval_result = RetrievalResult(
                success=True,
                candidate_id=selected_art.dataset_id,
                source_url=selected_art.source_url,
                provider=selected_art.publisher,
                credibility_tier=cred_tier_map.get(selected_art.source_classification, "low"),
                retrieval_method=(
                    "html_table_extraction"
                    if selected_art.original_format == "html_table"
                    else "direct_file_download"
                ),
                saved_file_path=str(target_dataset_path),
                downloaded_at_utc=selected_art.retrieved_at_utc,
                file_size_bytes=selected_art.file_size_bytes,
                row_count_preview=selected_art.row_count,
                column_names_preview=selected_art.columns,
            )
            self._set_step_status(plan, "download_dataset", "completed", step_number=dl_step_num)
            execution_log.append(
                StageLogEntry(
                    stage_name="dataset_retrieval",
                    step_number=dl_step_num,
                    status="completed",
                    started_at_utc=s_utc,
                    finished_at_utc=self._now_utc(),
                    duration_seconds=round(time.perf_counter() - t0, 4),
                    details=(
                        f"Verified '{selected_art.original_filename}' (SHA-256: {selected_art.sha256_checksum[:12]}...) "
                        f"-> '{selected_art.processed_table_path}'."
                    ),
                )
            )
        else:
            # Standard / Custom Searcher & Downloader Path (Tests #24–#31)
            search_step_num = self._find_step_number(plan, "search_dataset")
            self._set_step_status(plan, "search_dataset", "in_progress", step_number=search_step_num)
            t0 = time.perf_counter()
            s_utc = self._now_utc()
            try:
                searcher = self._custom_searcher or DatasetSearcher(brain=self.brain)
                candidates, attempts = self._run_with_retry(
                    lambda: searcher.discover(plan=plan, max_results_per_query=max_results_per_query),
                    max_attempts=self.max_network_retries,
                )
            except Exception as exc:
                self._set_step_status(plan, "search_dataset", "failed", step_number=search_step_num)
                self._skip_remaining_pending_steps(plan)
                execution_log.append(
                    StageLogEntry(
                        stage_name="online_discovery",
                        step_number=search_step_num,
                        status="failed",
                        started_at_utc=s_utc,
                        finished_at_utc=self._now_utc(),
                        duration_seconds=round(time.perf_counter() - t0, 4),
                        attempts=self.max_network_retries,
                        details="Online dataset discovery raised an exception.",
                        error=str(exc),
                    )
                )
                return PipelineResult(
                    status="failed",
                    success=False,
                    started_at_utc=pipeline_started,
                    finished_at_utc=self._now_utc(),
                    total_duration_seconds=round(time.perf_counter() - pipeline_t0, 4),
                    plan=plan,
                    execution_log=execution_log,
                    error_message=f"Online dataset discovery failed: {exc}",
                )

            if not candidates:
                self._set_step_status(plan, "search_dataset", "failed", step_number=search_step_num)
                self._skip_remaining_pending_steps(plan)
                execution_log.append(
                    StageLogEntry(
                        stage_name="online_discovery",
                        step_number=search_step_num,
                        status="failed",
                        started_at_utc=s_utc,
                        finished_at_utc=self._now_utc(),
                        duration_seconds=round(time.perf_counter() - t0, 4),
                        attempts=attempts,
                        details="Discovery completed with 0 candidate URLs.",
                        error="No online dataset candidates found.",
                    )
                )
                return PipelineResult(
                    status="failed",
                    success=False,
                    started_at_utc=pipeline_started,
                    finished_at_utc=self._now_utc(),
                    total_duration_seconds=round(time.perf_counter() - pipeline_t0, 4),
                    plan=plan,
                    execution_log=execution_log,
                    error_message="No online dataset candidates found.",
                )

            self._set_step_status(plan, "search_dataset", "completed", step_number=search_step_num)
            execution_log.append(
                StageLogEntry(
                    stage_name="online_discovery",
                    step_number=search_step_num,
                    status="completed",
                    started_at_utc=s_utc,
                    finished_at_utc=self._now_utc(),
                    duration_seconds=round(time.perf_counter() - t0, 4),
                    attempts=attempts,
                    details=f"Discovered {len(candidates)} unverified candidate source(s).",
                )
            )

            # Stage 3: Dataset Retrieval
            dl_step_num = self._find_step_number(plan, "download_dataset")
            self._set_step_status(plan, "download_dataset", "in_progress", step_number=dl_step_num)
            t0 = time.perf_counter()
            s_utc = self._now_utc()
            try:
                downloader = self._custom_downloader or DatasetDownloader()
                retrieval_result, attempts = self._run_with_retry(
                    lambda: self._invoke_downloader(downloader, candidates),
                    max_attempts=self.max_network_retries,
                )
            except Exception as exc:
                self._set_step_status(plan, "download_dataset", "failed", step_number=dl_step_num)
                self._skip_remaining_pending_steps(plan)
                execution_log.append(
                    StageLogEntry(
                        stage_name="dataset_retrieval",
                        step_number=dl_step_num,
                        status="failed",
                        started_at_utc=s_utc,
                        finished_at_utc=self._now_utc(),
                        duration_seconds=round(time.perf_counter() - t0, 4),
                        attempts=self.max_network_retries,
                        details="Dataset retrieval raised an exception.",
                        error=str(exc),
                    )
                )
                return PipelineResult(
                    status="failed",
                    success=False,
                    started_at_utc=pipeline_started,
                    finished_at_utc=self._now_utc(),
                    total_duration_seconds=round(time.perf_counter() - pipeline_t0, 4),
                    plan=plan,
                    candidates=candidates,
                    execution_log=execution_log,
                    error_message=f"Dataset retrieval failed: {exc}",
                )

            if not retrieval_result or not retrieval_result.success or not retrieval_result.saved_file_path:
                err_detail = (
                    retrieval_result.error_message
                    if retrieval_result and retrieval_result.error_message
                    else "All candidate download attempts failed to yield a tabular dataset."
                )
                self._set_step_status(plan, "download_dataset", "failed", step_number=dl_step_num)
                self._skip_remaining_pending_steps(plan)
                execution_log.append(
                    StageLogEntry(
                        stage_name="dataset_retrieval",
                        step_number=dl_step_num,
                        status="failed",
                        started_at_utc=s_utc,
                        finished_at_utc=self._now_utc(),
                        duration_seconds=round(time.perf_counter() - t0, 4),
                        attempts=attempts,
                        details="Failed to retrieve a usable tabular file from ranked candidates.",
                        error=err_detail,
                    )
                )
                return PipelineResult(
                    status="failed",
                    success=False,
                    started_at_utc=pipeline_started,
                    finished_at_utc=self._now_utc(),
                    total_duration_seconds=round(time.perf_counter() - pipeline_t0, 4),
                    plan=plan,
                    candidates=candidates,
                    retrieval_result=retrieval_result,
                    execution_log=execution_log,
                    error_message=f"Dataset retrieval failed: {err_detail}",
                )

            self._set_step_status(plan, "download_dataset", "completed", step_number=dl_step_num)
            execution_log.append(
                StageLogEntry(
                    stage_name="dataset_retrieval",
                    step_number=dl_step_num,
                    status="completed",
                    started_at_utc=s_utc,
                    finished_at_utc=self._now_utc(),
                    duration_seconds=round(time.perf_counter() - t0, 4),
                    attempts=attempts,
                    details=(
                        f"Retrieved candidate '{retrieval_result.candidate_id}' via "
                        f"'{retrieval_result.retrieval_method}' -> '{retrieval_result.saved_file_path}'."
                    ),
                )
            )
            target_dataset_path = Path(retrieval_result.saved_file_path)

        # ------------------------------------------------------------
        # Stage 4: Data Quality & Timestamp Verification
        # ------------------------------------------------------------
        qa_step_num = self._find_step_number(plan, "validate_and_clean")
        self._set_step_status(plan, "validate_and_clean", "in_progress", step_number=qa_step_num)
        t0 = time.perf_counter()
        s_utc = self._now_utc()
        try:
            source_meta = (
                retrieval_result.model_dump()
                if retrieval_result
                else {"source": "local_file", "path": str(target_dataset_path)}
            )
            quality_report = self.auditor.audit_and_clean(
                file_path=target_dataset_path,
                expected_granularity=plan.granularity,
                target_start_year=plan.start_year,
                target_end_year=plan.end_year,
                source_metadata=source_meta,
            )
        except Exception as exc:
            self._set_step_status(plan, "validate_and_clean", "failed", step_number=qa_step_num)
            self._skip_remaining_pending_steps(plan)
            execution_log.append(
                StageLogEntry(
                    stage_name="data_quality_audit",
                    step_number=qa_step_num,
                    status="failed",
                    started_at_utc=s_utc,
                    finished_at_utc=self._now_utc(),
                    duration_seconds=round(time.perf_counter() - t0, 4),
                    details="Data quality auditor raised an exception.",
                    error=str(exc),
                )
            )
            return PipelineResult(
                status="failed",
                success=False,
                started_at_utc=pipeline_started,
                finished_at_utc=self._now_utc(),
                total_duration_seconds=round(time.perf_counter() - pipeline_t0, 4),
                plan=plan,
                warehouse_discovery=warehouse_discovery,
                candidates=candidates,
                verified_artifacts=verified_artifacts,
                retrieval_result=retrieval_result,
                execution_log=execution_log,
                error_message=f"Data quality audit failed: {exc}",
            )

        if not quality_report.passed:
            self._set_step_status(plan, "validate_and_clean", "failed", step_number=qa_step_num)
            self._skip_remaining_pending_steps(plan)
            execution_log.append(
                StageLogEntry(
                    stage_name="data_quality_audit",
                    step_number=qa_step_num,
                    status="failed",
                    started_at_utc=s_utc,
                    finished_at_utc=self._now_utc(),
                    duration_seconds=round(time.perf_counter() - t0, 4),
                    details="Dataset rejected by temporal/structural quality audit.",
                    error=quality_report.rejection_reason,
                )
            )
            return PipelineResult(
                status="failed",
                success=False,
                started_at_utc=pipeline_started,
                finished_at_utc=self._now_utc(),
                total_duration_seconds=round(time.perf_counter() - pipeline_t0, 4),
                plan=plan,
                warehouse_discovery=warehouse_discovery,
                candidates=candidates,
                verified_artifacts=verified_artifacts,
                retrieval_result=retrieval_result,
                quality_report=quality_report,
                execution_log=execution_log,
                warnings=quality_report.warnings,
                error_message=f"Dataset rejected by quality audit: {quality_report.rejection_reason}",
            )

        alignment_check = self._verify_research_alignment(plan, quality_report)
        warnings.extend(quality_report.warnings)
        warnings.extend(alignment_check.compatibility_notes)

        self._set_step_status(plan, "validate_and_clean", "completed", step_number=qa_step_num)
        execution_log.append(
            StageLogEntry(
                stage_name="data_quality_audit",
                step_number=qa_step_num,
                status="completed",
                started_at_utc=s_utc,
                finished_at_utc=self._now_utc(),
                duration_seconds=round(time.perf_counter() - t0, 4),
                details=(
                    f"Verified {quality_report.verified_granularity} time series "
                    f"({quality_report.verified_start_date} to {quality_report.verified_end_date}, "
                    f"rows={quality_report.verified_row_count})."
                ),
            )
        )

        # ------------------------------------------------------------
        # Stage 5: Statistical & Econometric Analysis
        # ------------------------------------------------------------
        stats_step_num = self._find_step_number(plan, "statistical_analysis")
        self._set_step_status(plan, "statistical_analysis", "in_progress", step_number=stats_step_num)
        t0 = time.perf_counter()
        s_utc = self._now_utc()
        try:
            stats_report = self.analyzer.analyze(quality_report)
            warnings.extend(stats_report.analytical_notes)
            self._set_step_status(plan, "statistical_analysis", "completed", step_number=stats_step_num)
            execution_log.append(
                StageLogEntry(
                    stage_name="statistical_analysis",
                    step_number=stats_step_num,
                    status="completed",
                    started_at_utc=s_utc,
                    finished_at_utc=self._now_utc(),
                    duration_seconds=round(time.perf_counter() - t0, 4),
                    details=f"Analyzed {len(stats_report.analyzed_variables)} variable(s) across {stats_report.unique_periods} period(s).",
                )
            )
        except Exception as exc:
            self._set_step_status(plan, "statistical_analysis", "failed", step_number=stats_step_num)
            self._skip_remaining_pending_steps(plan)
            execution_log.append(
                StageLogEntry(
                    stage_name="statistical_analysis",
                    step_number=stats_step_num,
                    status="failed",
                    started_at_utc=s_utc,
                    finished_at_utc=self._now_utc(),
                    duration_seconds=round(time.perf_counter() - t0, 4),
                    details="Statistical analysis failed; earlier quality artifacts preserved.",
                    error=str(exc),
                )
            )
            return PipelineResult(
                status="failed",
                success=False,
                started_at_utc=pipeline_started,
                finished_at_utc=self._now_utc(),
                total_duration_seconds=round(time.perf_counter() - pipeline_t0, 4),
                plan=plan,
                warehouse_discovery=warehouse_discovery,
                candidates=candidates,
                verified_artifacts=verified_artifacts,
                retrieval_result=retrieval_result,
                quality_report=quality_report,
                alignment_check=alignment_check,
                execution_log=execution_log,
                warnings=warnings,
                error_message=f"Statistical analysis failed: {exc}",
            )

        # ------------------------------------------------------------
        # Stage 6: Visualization (Non-Fatal Degradation Policy)
        # ------------------------------------------------------------
        viz_step_num = self._find_step_number(plan, "visualize")
        self._set_step_status(plan, "visualize", "in_progress", step_number=viz_step_num)
        t0 = time.perf_counter()
        s_utc = self._now_utc()
        viz_report: VisualizationReport | None = None
        viz_failed = False
        try:
            viz_report = self.visualizer.generate_charts(
                quality_report=quality_report,
                stats_report=stats_report,
                title_prefix=plan.geographical_coverage or plan.research_domain,
            )
            self._set_step_status(plan, "visualize", "completed", step_number=viz_step_num)
            execution_log.append(
                StageLogEntry(
                    stage_name="visualization",
                    step_number=viz_step_num,
                    status="completed",
                    started_at_utc=s_utc,
                    finished_at_utc=self._now_utc(),
                    duration_seconds=round(time.perf_counter() - t0, 4),
                    details=f"Generated {len(viz_report.charts_generated)} chart artifact(s).",
                )
            )
        except Exception as exc:
            viz_failed = True
            viz_report = VisualizationReport(charts_generated=[])
            self._set_step_status(plan, "visualize", "failed", step_number=viz_step_num)
            warnings.append(f"Chart generation failed (statistics preserved): {exc}")
            execution_log.append(
                StageLogEntry(
                    stage_name="visualization",
                    step_number=viz_step_num,
                    status="failed",
                    started_at_utc=s_utc,
                    finished_at_utc=self._now_utc(),
                    duration_seconds=round(time.perf_counter() - t0, 4),
                    details="Chart generation failed; proceeding with statistical outputs.",
                    error=str(exc),
                )
            )

        # ------------------------------------------------------------
        # Stage 7: Grounded Report Synthesis (Non-Fatal Degradation Policy)
        # ------------------------------------------------------------
        rep_step_num = self._find_step_number(plan, "generate_report")
        self._set_step_status(plan, "generate_report", "in_progress", step_number=rep_step_num)
        t0 = time.perf_counter()
        s_utc = self._now_utc()
        final_report: GeneratedReport | None = None
        report_failed = False
        try:
            final_report = self.reporter.generate_report(
                plan=plan,
                quality_report=quality_report,
                stats_report=stats_report,
                viz_report=viz_report,
                retrieval_result=retrieval_result,
            )
            self._set_step_status(plan, "generate_report", "completed", step_number=rep_step_num)
            execution_log.append(
                StageLogEntry(
                    stage_name="report_generation",
                    step_number=rep_step_num,
                    status="completed",
                    started_at_utc=s_utc,
                    finished_at_utc=self._now_utc(),
                    duration_seconds=round(time.perf_counter() - t0, 4),
                    details=f"Compiled research report at '{final_report.report_file_path}'.",
                )
            )
        except Exception as exc:
            report_failed = True
            self._set_step_status(plan, "generate_report", "failed", step_number=rep_step_num)
            warnings.append(f"Report generation failed (statistics and charts preserved): {exc}")
            execution_log.append(
                StageLogEntry(
                    stage_name="report_generation",
                    step_number=rep_step_num,
                    status="failed",
                    started_at_utc=s_utc,
                    finished_at_utc=self._now_utc(),
                    duration_seconds=round(time.perf_counter() - t0, 4),
                    details="Report synthesis failed; statistical and visual artifacts preserved.",
                    error=str(exc),
                )
            )

        final_status: Literal["completed", "partial_success", "failed"] = (
            "partial_success" if (viz_failed or report_failed) else "completed"
        )
        err_msg = None
        if final_status == "partial_success":
            failed_parts = [p for p, flag in (("visualization", viz_failed), ("report_generation", report_failed)) if flag]
            err_msg = f"Pipeline completed with partial degradation in: {', '.join(failed_parts)}."

        return PipelineResult(
            status=final_status,
            success=True,
            started_at_utc=pipeline_started,
            finished_at_utc=self._now_utc(),
            total_duration_seconds=round(time.perf_counter() - pipeline_t0, 4),
            plan=plan,
            warehouse_discovery=warehouse_discovery,
            candidates=candidates,
            verified_artifacts=verified_artifacts,
            retrieval_result=retrieval_result,
            quality_report=quality_report,
            alignment_check=alignment_check,
            stats_report=stats_report,
            viz_report=viz_report,
            final_report=final_report,
            execution_log=execution_log,
            warnings=warnings,
            error_message=err_msg,
        )