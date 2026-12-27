"""
DATA RESEARCH AND ANALYSIS AGENT
Time-Series Visualization Engine (agent/tools/viz_tools.py)

Responsibilities:
1. Render publication-ready, high-DPI (300 DPI) time-series charts using Matplotlib (Agg backend).
2. Preserve percentage-point (pp) vs. raw unit labels on axes and legends.
3. Explicitly label OLS regression lines as in-sample descriptive fits (not forecasts) and display n.
4. Save all chart PNGs to outputs/charts/ and return structured ChartArtifact metadata.
"""

import re
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.dates as mdates
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from agent.tools.data_quality import DataQualityReport
from agent.tools.stats_tools import StatisticalAnalysisReport

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
CHARTS_OUTPUT_DIR = PROJECT_ROOT / "outputs" / "charts"

PALETTE = ["#1f4e78", "#c00000", "#2e75b6", "#548235", "#bf8f00", "#7030a0"]


class ChartArtifact(BaseModel):
    """Metadata describing a generated visualization file."""

    chart_id: str
    chart_type: str
    title: str
    file_path: str
    variables_plotted: list[str]
    caption: str


class VisualizationReport(BaseModel):
    """Collection of generated charts for a research run."""

    charts_generated: list[ChartArtifact] = Field(default_factory=list)


class ChartGenerator:
    """Generates clean, annotated time-series visualizations in outputs/charts/."""

    def __init__(self, charts_dir: Path = CHARTS_OUTPUT_DIR, dpi: int = 300):
        self.charts_dir = Path(charts_dir)
        self.charts_dir.mkdir(parents=True, exist_ok=True)
        self.dpi = dpi

    @staticmethod
    def _configure_style() -> None:
        plt.rcParams.update({
            "font.family": "sans-serif",
            "font.sans-serif": ["DejaVu Sans", "Arial", "Helvetica"],
            "axes.edgecolor": "#cccccc",
            "axes.linewidth": 0.8,
            "axes.titlesize": 11.5,
            "axes.titleweight": "bold",
            "axes.labelsize": 10,
            "xtick.labelsize": 9,
            "ytick.labelsize": 9,
            "legend.fontsize": 9,
            "figure.facecolor": "white",
            "axes.facecolor": "#fafafa",
        })

    @staticmethod
    def _format_date_axis(ax: plt.Axes, granularity: str) -> None:
        if granularity == "yearly":
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y"))
        elif granularity in ("monthly", "quarterly"):
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m"))
        else:
            ax.xaxis.set_major_formatter(mdates.DateFormatter("%Y-%m-%d"))
        plt.setp(ax.get_xticklabels(), rotation=30, ha="right")

    @staticmethod
    def _delta_unit_label(unit: str) -> str:
        if unit == "percentage":
            return "Percentage Points (pp)"
        if unit.startswith("currency_"):
            return unit.split("_", 1)[1]
        if unit == "index":
            return "Index Points"
        return "Units"

    def generate_charts(
        self,
        quality_report: DataQualityReport,
        stats_report: StatisticalAnalysisReport,
        title_prefix: str = "",
    ) -> VisualizationReport:
        """Generate annotated time-series charts preserving unit distinctions."""
        if not quality_report.passed or not quality_report.cleaned_file_path:
            raise ValueError("Cannot generate charts from an unverified dataset.")

        clean_path = Path(quality_report.cleaned_file_path)
        if not clean_path.is_absolute():
            clean_path = PROJECT_ROOT / clean_path

        df = pd.read_csv(clean_path)
        df["_dt"] = pd.to_datetime(df["timestamp_iso"])
        df = df.sort_values("_dt").reset_index(drop=True)

        vars_to_plot = stats_report.analyzed_variables[:4]
        if not vars_to_plot:
            return VisualizationReport(charts_generated=[])

        if quality_report.is_panel_data:
            plot_df = (
                df.groupby("_dt", as_index=False)[vars_to_plot]
                .mean(numeric_only=True)
                .sort_values("_dt")
                .reset_index(drop=True)
            )
            panel_note = f" (Mean across {quality_report.entity_count} entities)"
        else:
            plot_df = df
            panel_note = ""

        unit_map = {c.column_name: c.detected_unit for c in quality_report.column_audits}
        stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", clean_path.stem.replace("_clean", "")).strip("_")
        prefix = f"{title_prefix.strip()}: " if title_prefix.strip() else ""

        self._configure_style()
        artifacts: list[ChartArtifact] = []

        # Chart 1: Primary Time-Series Trajectory Line Chart
        fig, ax = plt.subplots(figsize=(9.5, 4.8))
        for idx, var in enumerate(vars_to_plot):
            color = PALETTE[idx % len(PALETTE)]
            unit = unit_map.get(var, "")
            label = f"{var} (%)" if unit == "percentage" else (f"{var} ({unit})" if unit and unit != "numeric" else var)
            ax.plot(
                plot_df["_dt"],
                plot_df[var],
                marker="o",
                markersize=4.5,
                linewidth=2.0,
                color=color,
                label=label,
            )

        chart1_title = (
            f"{prefix}Observed Time-Series Trajectory "
            f"({stats_report.start_date} to {stats_report.end_date}, n={stats_report.unique_periods}){panel_note}"
        )
        ax.set_title(chart1_title, pad=12)
        ax.set_xlabel("Date / Period")
        ax.set_ylabel("Observed Level")
        ax.grid(True, linestyle="--", alpha=0.45, color="#cccccc")
        ax.legend(loc="best", frameon=True, facecolor="white")
        self._format_date_axis(ax, stats_report.granularity)
        fig.tight_layout()

        c1_path = self.charts_dir / f"{stem}_timeseries.png"
        fig.savefig(c1_path, dpi=self.dpi)
        plt.close(fig)

        rel_c1 = str(c1_path.relative_to(PROJECT_ROOT)) if c1_path.is_relative_to(PROJECT_ROOT) else str(c1_path)
        artifacts.append(
            ChartArtifact(
                chart_id="C1",
                chart_type="time_series_line",
                title=chart1_title,
                file_path=rel_c1,
                variables_plotted=vars_to_plot,
                caption=f"Observed {stats_report.granularity} levels of {', '.join(vars_to_plot)} (n={stats_report.unique_periods}).",
            )
        )

        # Chart 2: Period-over-Period Change Bar Chart (explicitly labeled in pp for rates)
        lead_var = vars_to_plot[0]
        lead_unit = unit_map.get(lead_var, "numeric")
        delta_unit = self._delta_unit_label(lead_unit)
        diffs = plot_df[lead_var].diff()
        valid_diff_mask = diffs.notna()

        if valid_diff_mask.sum() >= 3:
            fig, ax = plt.subplots(figsize=(9.5, 4.2))
            dt_vals = plot_df.loc[valid_diff_mask, "_dt"]
            diff_vals = diffs.loc[valid_diff_mask]
            colors = ["#2e75b6" if v >= 0 else "#c00000" for v in diff_vals]

            bar_width = {"yearly": 220, "quarterly": 55, "monthly": 18, "daily": 0.7}.get(
                stats_report.granularity, 15
            )
            ax.bar(dt_vals, diff_vals, width=bar_width, color=colors, alpha=0.85, edgecolor="none")
            ax.axhline(0, color="#444444", linewidth=0.9)

            chart2_title = f"{prefix}Period-over-Period Change in {lead_var} [{delta_unit}]{panel_note}"
            ax.set_title(chart2_title, pad=12)
            ax.set_xlabel("Date / Period")
            ax.set_ylabel(f"Change ({delta_unit})")
            ax.grid(True, axis="y", linestyle="--", alpha=0.45, color="#cccccc")
            self._format_date_axis(ax, stats_report.granularity)
            fig.tight_layout()

            c2_path = self.charts_dir / f"{stem}_period_change.png"
            fig.savefig(c2_path, dpi=self.dpi)
            plt.close(fig)

            rel_c2 = str(c2_path.relative_to(PROJECT_ROOT)) if c2_path.is_relative_to(PROJECT_ROOT) else str(c2_path)
            artifacts.append(
                ChartArtifact(
                    chart_id="C2",
                    chart_type="period_change_bar",
                    title=chart2_title,
                    file_path=rel_c2,
                    variables_plotted=[lead_var],
                    caption=f"Period-to-period change in {lead_var} measured in {delta_unit}.",
                )
            )

        # Chart 3: Cross-Variable Correlation Scatter + In-Sample OLS Linear Fit
        if len(vars_to_plot) >= 2 and stats_report.correlations:
            top_corr = stats_report.correlations[0]
            vx, vy = top_corr.variable_x, top_corr.variable_y
            pair_df = plot_df[[vx, vy]].dropna()

            if len(pair_df) >= 3:
                fig, ax = plt.subplots(figsize=(7.0, 5.2))
                ax.scatter(
                    pair_df[vx],
                    pair_df[vy],
                    color="#1f4e78",
                    alpha=0.82,
                    s=45,
                    edgecolors="white",
                    linewidth=0.6,
                )

                x_vals = pair_df[vx].to_numpy(dtype=float)
                y_vals = pair_df[vy].to_numpy(dtype=float)
                m, b = np.polyfit(x_vals, y_vals, 1)
                x_line = np.linspace(x_vals.min(), x_vals.max(), 100)
                ax.plot(
                    x_line,
                    m * x_line + b,
                    color="#c00000",
                    linestyle="--",
                    linewidth=1.6,
                    label="In-Sample OLS Linear Fit (Not a Forecast)",
                )

                sample_tag = "" if top_corr.inference_reliable else " [Exploratory Small Sample]"
                detrend_str = (
                    f" | Detrended r = {top_corr.detrended_pearson_r:.3f}"
                    if top_corr.detrended_pearson_r is not None
                    else ""
                )
                chart3_title = (
                    f"{prefix}{vx} vs. {vy}{sample_tag}\n"
                    f"(n={top_corr.overlapping_n}, Raw r = {top_corr.raw_pearson_r:.3f}, p = {top_corr.raw_p_value:.4f}{detrend_str})"
                )
                ax.set_title(chart3_title, pad=12)
                ax.set_xlabel(vx)
                ax.set_ylabel(vy)
                ax.grid(True, linestyle="--", alpha=0.45, color="#cccccc")
                ax.legend(loc="best", frameon=True, facecolor="white")
                fig.tight_layout()

                c3_path = self.charts_dir / f"{stem}_correlation.png"
                fig.savefig(c3_path, dpi=self.dpi)
                plt.close(fig)

                rel_c3 = str(c3_path.relative_to(PROJECT_ROOT)) if c3_path.is_relative_to(PROJECT_ROOT) else str(c3_path)
                artifacts.append(
                    ChartArtifact(
                        chart_id="C3",
                        chart_type="correlation_scatter",
                        title=f"{vx} vs. {vy} Correlation (n={top_corr.overlapping_n})",
                        file_path=rel_c3,
                        variables_plotted=[vx, vy],
                        caption=(
                            f"Scatter plot and in-sample OLS fit (n={top_corr.overlapping_n}, "
                            f"raw r={top_corr.raw_pearson_r}, p={top_corr.raw_p_value}{detrend_str})."
                        ),
                    )
                )

        return VisualizationReport(charts_generated=artifacts)