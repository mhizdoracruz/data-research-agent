"""
DATA RESEARCH AND ANALYSIS AGENT
Research Report Synthesis Engine (agent/tools/report_tools.py)

Responsibilities:
1. Compile TaskPlan, provenance, DataQualityReport, StatisticalAnalysisReport,
   and VisualizationReport into a cohesive, publication-grade Markdown report.
2. Preserve strict econometric distinctions:
   - Percentage-point (pp) changes vs. relative percentage (%) changes.
   - In-sample OLS linear trend slopes (with explicit time units) vs. forecasts.
   - Small-sample statistical power warnings when n < min_inference_sample_size.
   - Transparent explanations when Year-over-Year (YoY) comparisons are unavailable.
   - Autocorrelation and non-stationarity caveats for time-series regressions.
3. Verify chart file paths on disk and save reports to outputs/reports/ with readable slugs.
"""

import re
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel

from agent.brain import AgentBrain
from agent.planner import TaskPlan
from agent.tools.data_quality import DataQualityReport
from agent.tools.dataset_download import RetrievalResult
from agent.tools.stats_tools import StatisticalAnalysisReport
from agent.tools.viz_tools import VisualizationReport

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
REPORTS_OUTPUT_DIR = PROJECT_ROOT / "outputs" / "reports"

REPORT_WRITER_INSTRUCTION = """
You are a Principal Quantitative Research Analyst writing an executive research report.

STRICT ECONOMETRIC & GROUNDING RULES:
1. Rely EXCLUSIVELY on the verified statistical metrics, temporal coverage, and data quality
   diagnostics provided in the prompt. Never invent external numbers or events.
2. For rate variables (such as inflation rates), ALWAYS distinguish percentage-point changes (pp)
   from relative percentage changes (%).
3. Explicitly treat OLS slopes as in-sample linear trend fits over the observed window—NEVER
   present them as out-of-sample forecasts.
4. When `inference_reliable` is false (small sample size), explicitly caution that p-values and
   correlations have low statistical power and represent exploratory findings only.
5. Note potential time-series autocorrelation and non-stationarity limitations where appropriate.
6. If Year-over-Year (YoY) comparisons are unavailable due to insufficient history (< 13 monthly
   periods), state that limitation clearly rather than treating it as an anomaly.
"""


class GeneratedReport(BaseModel):
    """Metadata for a compiled research report."""

    report_file_path: str
    generated_at_utc: str
    research_question: str
    title: str
    markdown_content: str


class ReportGenerator:
    """Compiles deterministic econometric tables and grounded AI synthesis into Markdown."""

    def __init__(
        self,
        brain: AgentBrain | None = None,
        reports_dir: Path = REPORTS_OUTPUT_DIR,
    ):
        self.brain = brain or AgentBrain()
        self.reports_dir = Path(reports_dir)
        self.reports_dir.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def _sanitize_stem(text: str, max_len: int = 90) -> str:
        """Generate a clean, readable word-boundary slug without mid-word truncation."""
        cleaned = re.sub(r"[^a-zA-Z0-9]+", "_", text.strip().lower()).strip("_")
        if not cleaned:
            return "research_report"
        if len(cleaned) <= max_len:
            return cleaned
        truncated = cleaned[:max_len]
        if "_" in truncated:
            truncated = truncated.rsplit("_", 1)[0]
        return truncated or cleaned[:max_len]

    def _resolve_report_path(self, stem: str) -> Path:
        candidate = self.reports_dir / f"{stem}_report.md"
        if not candidate.exists():
            return candidate
        version = 2
        while True:
            versioned = self.reports_dir / f"{stem}_report_v{version}.md"
            if not versioned.exists():
                return versioned
            version += 1

    @staticmethod
    def _build_descriptive_table(stats_report: StatisticalAnalysisReport) -> str:
        lines = [
            "| Variable | Unit | N | Mean | Std. Dev. | Median | IQR | Min (Date) | Max (Date) |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :--- | :--- |",
        ]
        for s in stats_report.descriptive_summaries:
            lines.append(
                f"| **{s.variable}** | {s.unit} | {s.valid_observations} | "
                f"{s.mean:,.4f} | {s.std_dev:,.4f} | {s.median:,.4f} | {s.iqr:,.4f} | "
                f"{s.min_value:,.4f} ({s.min_timestamp}) | {s.max_value:,.4f} ({s.max_timestamp}) |"
            )
        return "\n".join(lines)

    @staticmethod
    def _build_trend_table(stats_report: StatisticalAnalysisReport) -> str:
        lines = [
            "| Variable | Start | End | Net Change | Relative % Change | In-Sample OLS Slope (Time Unit) | R² | p-value (df) | Inference Status |",
            "| :--- | :---: | :---: | :---: | :---: | :--- | :---: | :---: | :--- |",
        ]
        for t in stats_report.trend_analyses:
            unit_short = "pp" if t.unit == "percentage" else t.net_change_unit
            rel_str = f"{t.relative_pct_change:+.2f}%" if t.relative_pct_change is not None else "N/A"
            lines.append(
                f"| **{t.variable}** | {t.start_value:,.4f} | {t.end_value:,.4f} | "
                f"{t.net_change:+,.4f} {unit_short} | {rel_str} | "
                f"{t.ols_slope_per_period:+,.4f} (`{t.slope_unit}`) | "
                f"{t.r_squared:.4f} | {t.p_value:.4f} (df={t.degrees_of_freedom}) | `{t.trend_direction}` |"
            )
        return "\n".join(lines)

    @staticmethod
    def _build_yoy_notes(stats_report: StatisticalAnalysisReport) -> str:
        lines = []
        for t in stats_report.trend_analyses:
            if t.yoy_status == "computed" and t.latest_yoy_diff is not None:
                unit_short = "pp" if t.unit == "percentage" else t.net_change_unit
                lines.append(
                    f"- **{t.variable} Latest YoY Change:** {t.latest_yoy_diff:+,.4f} {unit_short} ({t.yoy_note})"
                )
            else:
                lines.append(f"- **{t.variable} YoY Comparison:** {t.yoy_note}")
        return "\n".join(lines)

    @staticmethod
    def _build_econometric_diagnostics_table(stats_report: StatisticalAnalysisReport) -> str:
        lines = [
            "| Variable | Durbin-Watson (r₁) | Breusch-Pagan p | Jarque-Bera p | Stationarity Status | Seasonality | Structural Break |",
            "| :--- | :---: | :---: | :---: | :--- | :--- | :--- |",
        ]
        for t in stats_report.trend_analyses:
            dw_str = f"{t.ols_diagnostics.durbin_watson:.2f} (r₁={t.ols_diagnostics.lag1_residual_autocorr:+.2f})"
            seas_str = (
                f"Yes (p={t.seasonality.p_value:.3f})"
                if t.seasonality.seasonality_detected
                else ("No" if t.seasonality.f_statistic is not None else "N/A")
            )
            brk_str = (
                f"Break @ {t.structural_break.candidate_break_timestamp} (p={t.structural_break.p_value:.3f})"
                if t.structural_break.break_detected
                else ("None" if t.structural_break.tested else "N/A")
            )
            lines.append(
                f"| **{t.variable}** | {dw_str} | {t.ols_diagnostics.breusch_pagan_p_value:.4f} | "
                f"{t.ols_diagnostics.jarque_bera_p_value:.4f} | `{t.stationarity.status}` | {seas_str} | {brk_str} |"
            )
        return "\n".join(lines)

    @staticmethod
    def _build_correlation_table(stats_report: StatisticalAnalysisReport) -> str:
        if not stats_report.correlations:
            return "_Fewer than two numeric series with sufficient variance were available for pairwise correlation._"

        lines = [
            "| Variable X | Variable Y | N | Raw Pearson r (95% CI) | Raw p | Detrended r (p-value) | Spurious Trend Risk |",
            "| :--- | :--- | :---: | :---: | :---: | :---: | :---: |",
        ]
        for c in stats_report.correlations:
            ci_str = (
                f" [{c.raw_ci_95_lower:+.2f}, {c.raw_ci_95_upper:+.2f}]"
                if c.raw_ci_95_lower is not None and c.raw_ci_95_upper is not None
                else ""
            )
            det_str = (
                f"{c.detrended_pearson_r:+.4f} (p={c.detrended_p_value:.4f})"
                if c.detrended_pearson_r is not None and c.detrended_p_value is not None
                else "N/A"
            )
            risk_str = "**HIGH (Co-trending)**" if c.spurious_trend_risk else "Low"
            lines.append(
                f"| **{c.variable_x}** | **{c.variable_y}** | {c.overlapping_n} | "
                f"{c.raw_pearson_r:+.4f}{ci_str} | {c.raw_p_value:.4f} | {det_str} | {risk_str} |"
            )
        return "\n".join(lines)

    def generate_report(
        self,
        plan: TaskPlan,
        quality_report: DataQualityReport,
        stats_report: StatisticalAnalysisReport,
        viz_report: VisualizationReport,
        retrieval_result: RetrievalResult | None = None,
    ) -> GeneratedReport:
        """Synthesize narrative insights and compile the full Markdown research report."""
        generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
        title = f"Empirical Time-Series Research Report: {plan.research_question}"

        grounding_payload = f"""
RESEARCH QUESTION: {plan.research_question}
DOMAIN: {plan.research_domain}
OBJECTIVE: {plan.research_objective}
GEOGRAPHY: {plan.geographical_coverage or "Unspecified"}

VERIFIED DATA COVERAGE:
- Granularity: {quality_report.verified_granularity}
- Verified Period: {quality_report.verified_start_date} to {quality_report.verified_end_date}
- Verified Rows: {quality_report.verified_row_count} (Unique Timestamps: {quality_report.unique_timestamps_count})
- Panel Data: {quality_report.is_panel_data} (Entities: {quality_report.entity_count})
- Missingness: {quality_report.overall_missing_pct}%

STATISTICAL ANALYSIS JSON:
{stats_report.model_dump_json(indent=2)}

WRITE THREE CONCISE SECTIONS IN MARKDOWN:
### Executive Summary
(2-3 sentences summarizing the core empirical answer, verified date window, and whether inference is exploratory due to sample size.)

### Key Analytical Findings
(Bullet points interpreting descriptive levels, net changes in percentage points vs. relative % change, in-sample OLS trend slopes with explicit time units, and pairwise correlations.)

### Methodological Notes & Limitations
(Bullet points noting sample size / degrees of freedom, why Year-over-Year comparisons are available or unavailable, potential serial autocorrelation / non-stationarity in time-series OLS regressions, and that OLS slopes represent in-sample linear fits rather than forecasts.)
""".strip()

        narrative = self.brain.think(
            prompt=grounding_payload,
            system_instruction=REPORT_WRITER_INSTRUCTION,
            temperature=0.2,
        )

        if retrieval_result is not None:
            provenance_section = (
                f"- **Source Provider:** {retrieval_result.provider} (`{retrieval_result.credibility_tier}` credibility tier)\n"
                f"- **Source URL:** {retrieval_result.source_url}\n"
                f"- **Retrieval Method:** `{retrieval_result.retrieval_method}`\n"
                f"- **Raw File:** `{retrieval_result.saved_file_path}`\n"
                f"- **Cleaned File:** `{quality_report.cleaned_file_path}`"
            )
        else:
            provenance_section = (
                f"- **Data Source:** Local / User-Supplied Dataset (`{quality_report.original_filename}`)\n"
                f"- **Raw File:** `{quality_report.source_file_path}`\n"
                f"- **Cleaned File:** `{quality_report.cleaned_file_path}`"
            )

        # Resolve report path first so chart relative paths are guaranteed accurate
        stem = self._sanitize_stem(plan.research_question)
        report_path = self._resolve_report_path(stem)

        if viz_report.charts_generated:
            chart_lines = []
            for chart in viz_report.charts_generated:
                abs_chart = Path(chart.file_path)
                if not abs_chart.is_absolute():
                    abs_chart = PROJECT_ROOT / abs_chart
                if abs_chart.is_file():
                    try:
                        rel_img = abs_chart.relative_to(report_path.parent).as_posix()
                    except ValueError:
                        rel_img = f"../../{Path(chart.file_path).as_posix()}"
                    chart_lines.append(
                        f"#### {chart.chart_id}: {chart.title}\n"
                        f"![{chart.title}]({rel_img})\n"
                        f"*{chart.caption}*\n"
                    )
            charts_section = (
                "\n".join(chart_lines)
                if chart_lines
                else "_Charts were recorded, but image files could not be resolved on disk._"
            )
        else:
            charts_section = "_No visual charts were generated for this run._"

        all_diagnostics = list(quality_report.warnings) + list(stats_report.analytical_notes)
        warnings_section = (
            "\n".join(f"- {w}" for w in all_diagnostics)
            if all_diagnostics
            else "- No data quality anomalies or statistical power warnings detected."
        )

        full_markdown = f"""# {title}

**Generated:** {generated_at}  
**Research Domain:** {plan.research_domain}  
**Verified Frequency:** `{quality_report.verified_granularity}` ({quality_report.verified_start_date} to {quality_report.verified_end_date})

---

{narrative.strip()}

---

## 1. Data Provenance, Quality & Statistical Guardrails

{provenance_section}
- **Temporal Verification Status:** `{quality_report.temporal_verification_status}` (Detected Time Columns: `{", ".join(quality_report.detected_time_columns)}`)
- **Sample Dimensions:** {quality_report.verified_row_count} verified observations across {quality_report.unique_timestamps_count} unique time periods
- **Overall Numeric Missingness:** {quality_report.overall_missing_pct:.2f}%

**Diagnostic & Statistical Inference Notes:**
{warnings_section}

---

## 2. Descriptive Summary Statistics

{self._build_descriptive_table(stats_report)}

---

## 3. In-Sample OLS Trend, Rate Change & Year-over-Year Diagnostics

> **Econometric Caveat:** All OLS slopes below represent **in-sample descriptive linear fits** over the observed window (`{stats_report.start_date}` to `{stats_report.end_date}`), not out-of-sample forecasts. Macroeconomic time series frequently exhibit serial autocorrelation and non-stationarity; interpret p-values accordingly. For rate variables, net changes are reported in **percentage points (`pp`)** separately from **relative percentage changes (`%`)**.

trend_section = (
            f"{self._build_trend_table(stats_report)}\n\n"
            f"#### Residual & Time-Series Diagnostic Tests\n\n"
            f"{self._build_econometric_diagnostics_table(stats_report)}"
        )

**Year-over-Year (YoY) Diagnostic Status:**
{self._build_yoy_notes(stats_report)}

---

## 4. Cross-Variable Correlation Analysis

{self._build_correlation_table(stats_report)}

---

## 5. Visual Diagnostics

{charts_section}
"""

        report_path.write_text(full_markdown, encoding="utf-8")

        rel_report = (
            str(report_path.relative_to(PROJECT_ROOT))
            if report_path.is_relative_to(PROJECT_ROOT)
            else str(report_path)
        )

        return GeneratedReport(
            report_file_path=rel_report,
            generated_at_utc=generated_at,
            research_question=plan.research_question,
            title=title,
            markdown_content=full_markdown,
        )