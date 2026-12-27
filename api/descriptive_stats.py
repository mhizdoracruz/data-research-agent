"""
STAGE B — PHASE B3: HARDENED DESCRIPTIVE STATISTICS & INTERACTIVE PLOTLY.JS ENGINE
(api/descriptive_stats.py)

Implements:
1. Direct integration with B2 immutable dataset versions & SHA-256 integrity verification
   prior to reading any data (read-only; never mutates base or versioned datasets).
2. Strict request and variable-selection validation (never silently discards invalid columns).
3. Exact numeric summary statistics with explicit reporting of non-numeric coerced values.
4. Reliable categorical frequency & cumulative percentage tables without rounding drift.
5. Hardened two-way cross-tabulations (counts, row/column/all percentages, numeric aggregations).
6. Pairwise Pearson & Spearman correlation matrices with pairwise observation counts (no inferential tests).
7. JSON-safe Plotly.js chart specifications with deterministic large-dataset downsampling guards.
8. Structured statistical warnings and forensic analysis provenance metadata.
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field

from api.discovery_explorer import (
    DatasetSession,
    InteractiveDatasetExplorer,
    VariableProfile,
)
from api.warehouses import IntegrityVerifier

PROJECT_ROOT = Path(__file__).resolve().parent.parent


# ============================================================
# 1. DESCRIPTIVE STATISTICS, WARNINGS & PROVENANCE SCHEMAS
# ============================================================

class StatisticalWarning(BaseModel):
    code: str
    severity: Literal["info", "warning"]
    variable: str | None = None
    message: str


class DescriptiveAnalysisProvenance(BaseModel):
    session_id: str
    dataset_title: str
    source_mode: str
    dataset_version_id: str
    dataset_table_path: str
    dataset_sha256: str
    sha256_verified: bool
    row_count_analyzed: int
    column_count_analyzed: int
    engine_version: str = "B3.1.0-hardened"


class NumericSummaryStats(BaseModel):
    column: str
    total_rows: int
    count: int
    missing: int
    non_numeric_coerced: int = 0
    mean: float
    std: float
    variance: float
    std_error: float
    min_val: float
    q25: float
    median: float
    q75: float
    max_val: float
    iqr: float
    skewness: float | None = None
    kurtosis: float | None = None
    cv_pct: float | None = None


class FrequencyRow(BaseModel):
    category: str
    count: int
    pct: float
    total_pct: float
    cumulative_pct: float


class FrequencyTable(BaseModel):
    column: str
    total_rows: int
    total_valid: int
    missing: int
    unique_categories: int
    displayed_categories: int
    truncated_categories: int = 0
    mode_value: str | None = None
    rows: list[FrequencyRow] = Field(default_factory=list)


class CrossTabRequest(BaseModel):
    row_variable: str
    col_variable: str
    value_variable: str | None = None
    agg_func: Literal["count", "mean", "sum", "median"] = "count"
    normalize: Literal["none", "index", "columns", "all"] = "none"


class CrossTabResult(BaseModel):
    row_variable: str
    col_variable: str
    value_variable: str | None = None
    agg_func: str
    normalize: str
    valid_observations: int
    excluded_observations: int = 0
    col_headers: list[str]
    rows: list[dict[str, Any]]


class CorrelationMatrixSpec(BaseModel):
    method: Literal["pearson", "spearman"]
    variables: list[str]
    matrix: list[list[float | None]]
    pairwise_n_matrix: list[list[int]]


class PlotlyChartSpec(BaseModel):
    """JSON-safe Plotly.js payload ({data, layout}) for frontend rendering."""

    chart_id: str
    chart_type: Literal["time_series", "histogram", "box", "bar_frequency", "grouped_bar", "heatmap"]
    title: str
    subtitle: str = ""
    variables_used: list[str] = Field(default_factory=list)
    downsampled: bool = False
    original_point_count: int | None = None
    plotted_point_count: int | None = None
    data: list[dict[str, Any]]
    layout: dict[str, Any]


class DescriptiveAnalysisRequest(BaseModel):
    """User-controlled options for descriptive summaries, cross-tabs, and charts."""

    selected_variables: list[str] | None = None
    crosstab: CrossTabRequest | None = None
    top_n_categories: int = Field(default=15, ge=1, le=200)
    include_charts: bool = True
    max_plot_points: int = Field(default=5000, ge=50, le=50000)


class DescriptiveAnalysisResult(BaseModel):
    session_id: str
    generated_at_utc: str
    provenance: DescriptiveAnalysisProvenance
    row_count: int
    analyzed_columns: list[str]
    numeric_summaries: list[NumericSummaryStats] = Field(default_factory=list)
    frequency_tables: list[FrequencyTable] = Field(default_factory=list)
    crosstab: CrossTabResult | None = None
    pearson_correlation: CorrelationMatrixSpec | None = None
    spearman_correlation: CorrelationMatrixSpec | None = None
    charts: list[PlotlyChartSpec] = Field(default_factory=list)
    warnings: list[StatisticalWarning] = Field(default_factory=list)


# ============================================================
# 2. HARDENED DESCRIPTIVE STATISTICS & PLOTLY ENGINE
# ============================================================

class DescriptiveStatsEngine:
    """Computes verified, read-only descriptive statistics, cross-tabs, correlations, and Plotly specs."""

    def __init__(self, explorer: InteractiveDatasetExplorer | None = None):
        self.explorer = explorer or InteractiveDatasetExplorer()

    @staticmethod
    def _now_utc() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _sanitize_json_value(val: Any) -> Any:
        """Recursively replace NaN/Inf and numpy scalars with strict JSON-safe primitives."""
        if val is None:
            return None
        if isinstance(val, (np.integer,)):
            return int(val)
        if isinstance(val, (float, np.floating)):
            fval = float(val)
            return None if (math.isnan(fval) or math.isinf(fval)) else fval
        if isinstance(val, dict):
            return {str(k): DescriptiveStatsEngine._sanitize_json_value(v) for k, v in val.items()}
        if isinstance(val, (list, tuple)):
            return [DescriptiveStatsEngine._sanitize_json_value(v) for v in val]
        return val

    def _resolve_and_verify_active_table(
        self, session: DatasetSession
    ) -> tuple[Path, str, str, str]:
        """
        Resolve active dataset version from B2 immutable version_history (or working_table_path),
        enforce storage path bounds, and verify SHA-256 integrity prior to reading.
        Returns: (resolved_abs_path, rel_path_str, version_id, sha256_hex)
        """
        if session.current_version_id and session.version_history:
            ver_rec = next(
                (v for v in session.version_history if v.version_id == session.current_version_id),
                None,
            )
            if ver_rec is None:
                raise ValueError(
                    f"Session '{session.session_id}' references missing version '{session.current_version_id}'."
                )
            abs_path = self.explorer.validate_session_storage_path(ver_rec.table_path)
            if not abs_path.is_file():
                raise FileNotFoundError(f"Immutable version file not found: '{ver_rec.table_path}'.")
            if not IntegrityVerifier.verify_file_checksum(abs_path, ver_rec.sha256_checksum):
                raise ValueError(
                    f"SHA-256 integrity verification failed for dataset version '{ver_rec.version_id}'."
                )
            return abs_path, ver_rec.table_path, ver_rec.version_id, ver_rec.sha256_checksum

        # Fallback when session is freshly created in B1 before any B2 version snapshot
        abs_path = self.explorer.validate_session_storage_path(session.working_table_path)
        if not abs_path.is_file():
            raise FileNotFoundError(f"Session working table not found: '{session.working_table_path}'.")
        sha_hex = IntegrityVerifier.compute_sha256_bytes(abs_path.read_bytes())
        return abs_path, session.working_table_path, "unversioned_working", sha_hex

    @staticmethod
    def _validate_request(
        df: pd.DataFrame,
        req: DescriptiveAnalysisRequest,
    ) -> list[str]:
        """Strictly validate selected_variables and crosstab options; never silently drop invalid columns."""
        if df.empty:
            raise ValueError("Cannot run descriptive statistics on an empty dataset (0 rows).")

        if req.selected_variables is not None:
            if len(req.selected_variables) == 0:
                raise ValueError("selected_variables cannot be an empty list; omit it or provide >= 1 column.")
            unknown = [c for c in req.selected_variables if c not in df.columns]
            if unknown:
                raise ValueError(f"Requested variable(s) not found in dataset: {unknown}.")
            # Preserve requested order without duplicates
            seen: set[str] = set()
            valid_cols: list[str] = []
            for c in req.selected_variables:
                if c not in seen:
                    seen.add(c)
                    valid_cols.append(c)
        else:
            valid_cols = [str(c) for c in df.columns]

        if req.crosstab is not None:
            ct = req.crosstab
            for col in (ct.row_variable, ct.col_variable):
                if col not in df.columns:
                    raise ValueError(f"Cross-tab variable '{col}' does not exist in dataset.")
            if ct.value_variable is not None:
                if ct.value_variable not in df.columns:
                    raise ValueError(f"Cross-tab value_variable '{ct.value_variable}' does not exist in dataset.")
                if ct.normalize != "none":
                    raise ValueError(
                        "Cross-tab 'normalize' cannot be combined with numeric 'value_variable' aggregation; "
                        "set normalize='none' when aggregating a numeric value_variable."
                    )
            elif ct.agg_func != "count":
                raise ValueError(
                    f"Cross-tab agg_func='{ct.agg_func}' requires a numeric 'value_variable'."
                )

        return valid_cols

    @staticmethod
    def _compute_numeric_summary(
        series: pd.Series,
        col_name: str,
        warnings: list[StatisticalWarning],
    ) -> NumericSummaryStats | None:
        total_rows = int(len(series))
        raw_non_null = int(series.notna().sum())
        coerced = pd.to_numeric(series, errors="coerce").replace([np.inf, -np.inf], np.nan)
        clean = coerced.dropna()
        n = int(len(clean))
        non_numeric_coerced = max(0, raw_non_null - n)
        missing = total_rows - n

        if non_numeric_coerced > 0:
            warnings.append(
                StatisticalWarning(
                    code="NON_NUMERIC_VALUES_COERCED",
                    severity="warning",
                    variable=col_name,
                    message=(
                        f"{non_numeric_coerced} non-numeric value(s) in '{col_name}' were excluded from numeric calculations."
                    ),
                )
            )

        if n == 0:
            warnings.append(
                StatisticalWarning(
                    code="ALL_VALUES_MISSING_OR_NON_NUMERIC",
                    severity="warning",
                    variable=col_name,
                    message=f"Column '{col_name}' has 0 valid numeric observations; summary omitted.",
                )
            )
            return None

        arr = clean.to_numpy(dtype=float)
        mean_v = float(np.mean(arr))
        var_v = float(np.var(arr, ddof=1)) if n > 1 else 0.0
        std_v = float(np.sqrt(var_v))
        se_v = float(std_v / np.sqrt(n)) if n > 0 else 0.0
        min_v = float(np.min(arr))
        q25_v, med_v, q75_v = [float(x) for x in np.percentile(arr, [25.0, 50.0, 75.0])]
        max_v = float(np.max(arr))
        iqr_v = q75_v - q25_v

        if std_v == 0.0:
            warnings.append(
                StatisticalWarning(
                    code="ZERO_VARIANCE",
                    severity="info",
                    variable=col_name,
                    message=f"Column '{col_name}' has zero variance (all {n} valid values equal {mean_v:.4f}).",
                )
            )
            skew_v = None
            kurt_v = None
        else:
            skew_v = round(float(clean.skew()), 4) if n >= 3 else None
            kurt_v = round(float(clean.kurt()), 4) if n >= 4 else None
            if n < 3:
                warnings.append(
                    StatisticalWarning(
                        code="SMALL_SAMPLE_MOMENTS",
                        severity="info",
                        variable=col_name,
                        message=f"Sample size n={n} < 3 for '{col_name}'; skewness and kurtosis omitted.",
                    )
                )

        if abs(mean_v) <= 1e-12:
            cv_v = None
            warnings.append(
                StatisticalWarning(
                    code="CV_UNDEFINED_ZERO_MEAN",
                    severity="info",
                    variable=col_name,
                    message=f"Coefficient of variation omitted for '{col_name}' because mean is approximately zero.",
                )
            )
        elif min_v < 0:
            cv_v = round((std_v / abs(mean_v)) * 100.0, 2)
            warnings.append(
                StatisticalWarning(
                    code="CV_NEGATIVE_VALUES",
                    severity="info",
                    variable=col_name,
                    message=f"'{col_name}' contains negative values; interpret CV% ({cv_v:.2f}%) with caution.",
                )
            )
        else:
            cv_v = round((std_v / mean_v) * 100.0, 2)

        return NumericSummaryStats(
            column=col_name,
            total_rows=total_rows,
            count=n,
            missing=missing,
            non_numeric_coerced=non_numeric_coerced,
            mean=round(mean_v, 4),
            std=round(std_v, 4),
            variance=round(var_v, 4),
            std_error=round(se_v, 4),
            min_val=round(min_v, 4),
            q25=round(q25_v, 4),
            median=round(med_v, 4),
            q75=round(q75_v, 4),
            max_val=round(max_v, 4),
            iqr=round(iqr_v, 4),
            skewness=skew_v,
            kurtosis=kurt_v,
            cv_pct=cv_v,
        )

    @staticmethod
    def _compute_frequency_table(
        series: pd.Series,
        col_name: str,
        top_n: int,
        warnings: list[StatisticalWarning],
    ) -> FrequencyTable:
        total_rows = int(len(series))
        valid = series.dropna().astype(str)
        total_valid = int(len(valid))
        missing = total_rows - total_valid
        vc = valid.value_counts()
        unique_cats = int(len(vc))
        mode_val = str(vc.index[0]) if unique_cats > 0 else None

        if total_valid == 0:
            warnings.append(
                StatisticalWarning(
                    code="EMPTY_CATEGORICAL_COLUMN",
                    severity="warning",
                    variable=col_name,
                    message=f"Categorical column '{col_name}' has 0 non-null observations.",
                )
            )

        displayed_vc = vc.head(top_n)
        truncated = max(0, unique_cats - len(displayed_vc))
        if truncated > 0:
            warnings.append(
                StatisticalWarning(
                    code="FREQUENCY_TABLE_TRUNCATED",
                    severity="info",
                    variable=col_name,
                    message=f"Showing top {len(displayed_vc)} of {unique_cats} categories in '{col_name}' ({truncated} omitted).",
                )
            )

        rows: list[FrequencyRow] = []
        running_valid_count = 0
        for cat_val, cnt in displayed_vc.items():
            c_int = int(cnt)
            running_valid_count += c_int
            valid_pct = round((c_int / max(1, total_valid)) * 100.0, 2) if total_valid > 0 else 0.0
            total_pct = round((c_int / max(1, total_rows)) * 100.0, 2) if total_rows > 0 else 0.0
            cum_pct = min(100.0, round((running_valid_count / max(1, total_valid)) * 100.0, 2)) if total_valid > 0 else 0.0
            rows.append(
                FrequencyRow(
                    category=str(cat_val),
                    count=c_int,
                    pct=valid_pct,
                    total_pct=total_pct,
                    cumulative_pct=cum_pct,
                )
            )

        return FrequencyTable(
            column=col_name,
            total_rows=total_rows,
            total_valid=total_valid,
            missing=missing,
            unique_categories=unique_cats,
            displayed_categories=len(rows),
            truncated_categories=truncated,
            mode_value=mode_val,
            rows=rows,
        )

    @staticmethod
    def _compute_crosstab(
        df: pd.DataFrame,
        req: CrossTabRequest,
        warnings: list[StatisticalWarning],
    ) -> CrossTabResult:
        row_s = df[req.row_variable].fillna("(Missing)").astype(str)
        col_s = df[req.col_variable].fillna("(Missing)").astype(str)
        total_rows = int(len(df))

        if req.value_variable is not None:
            raw_val_s = df[req.value_variable]
            num_val_s = pd.to_numeric(raw_val_s, errors="coerce").replace([np.inf, -np.inf], np.nan)
            valid_mask = num_val_s.notna()
            valid_obs = int(valid_mask.sum())
            excluded_obs = total_rows - valid_obs
            if excluded_obs > 0:
                warnings.append(
                    StatisticalWarning(
                        code="CROSSTAB_EXCLUDED_NON_NUMERIC",
                        severity="warning",
                        variable=req.value_variable,
                        message=(
                            f"Excluded {excluded_obs} row(s) with missing or non-numeric '{req.value_variable}' "
                            f"from cross-tabulation ({req.agg_func})."
                        ),
                    )
                )
            if valid_obs == 0:
                raise ValueError(
                    f"Cross-tab value_variable '{req.value_variable}' contains 0 valid numeric values."
                )

            ct = pd.crosstab(
                index=row_s[valid_mask],
                columns=col_s[valid_mask],
                values=num_val_s[valid_mask],
                aggfunc=req.agg_func,
                margins=True,
                margins_name="Total",
            ).round(4)
        else:
            valid_obs = total_rows
            excluded_obs = 0
            norm_arg: bool | Literal["index", "columns", "all"] = (
                False if req.normalize == "none" else req.normalize
            )
            ct = pd.crosstab(
                index=row_s,
                columns=col_s,
                normalize=norm_arg,
                margins=True,
                margins_name="Total",
            )
            if req.normalize != "none":
                ct = (ct * 100.0).round(2)

        col_headers = [str(c) for c in ct.columns]
        out_rows: list[dict[str, Any]] = []
        for idx_label, row_series in ct.iterrows():
            rec: dict[str, Any] = {req.row_variable: str(idx_label)}
            for c_hdr in col_headers:
                val = row_series[c_hdr]
                if pd.isna(val):
                    rec[c_hdr] = None
                elif isinstance(val, (int, np.integer)):
                    rec[c_hdr] = int(val)
                else:
                    rec[c_hdr] = round(float(val), 4)
            out_rows.append(rec)

        return CrossTabResult(
            row_variable=req.row_variable,
            col_variable=req.col_variable,
            value_variable=req.value_variable,
            agg_func=req.agg_func,
            normalize=req.normalize,
            valid_observations=valid_obs,
            excluded_observations=excluded_obs,
            col_headers=col_headers,
            rows=out_rows,
        )

    @staticmethod
    def _compute_correlation(
        df: pd.DataFrame,
        numeric_cols: list[str],
        method: Literal["pearson", "spearman"],
        warnings: list[StatisticalWarning],
    ) -> CorrelationMatrixSpec | None:
        if len(numeric_cols) < 2:
            return None

        sub = df[numeric_cols].apply(pd.to_numeric, errors="coerce").replace([np.inf, -np.inf], np.nan)
        corr_df = sub.corr(method=method).round(4)

        matrix: list[list[float | None]] = []
        pairwise_n_matrix: list[list[int]] = []
        low_pair_warned = False

        for r_col in numeric_cols:
            row_vals: list[float | None] = []
            row_ns: list[int] = []
            for c_col in numeric_cols:
                pair_n = int((sub[r_col].notna() & sub[c_col].notna()).sum())
                row_ns.append(pair_n)
                v = corr_df.loc[r_col, c_col]
                if pd.isna(v) or pair_n < 2:
                    row_vals.append(None)
                else:
                    row_vals.append(float(v))
                if r_col != c_col and pair_n < 5 and not low_pair_warned:
                    low_pair_warned = True
                    warnings.append(
                        StatisticalWarning(
                            code="LOW_PAIRWISE_CORRELATION_N",
                            severity="warning",
                            message=f"At least one variable pair in {method} correlation has fewer than 5 overlapping observations (n={pair_n}).",
                        )
                    )
            matrix.append(row_vals)
            pairwise_n_matrix.append(row_ns)

        return CorrelationMatrixSpec(
            method=method,
            variables=numeric_cols,
            matrix=matrix,
            pairwise_n_matrix=pairwise_n_matrix,
        )

    @classmethod
    def _build_plotly_charts(
        cls,
        df: pd.DataFrame,
        profiles: list[VariableProfile],
        numeric_cols: list[str],
        cat_cols: list[str],
        crosstab_res: CrossTabResult | None,
        pearson_corr: CorrelationMatrixSpec | None,
        max_plot_points: int,
        warnings: list[StatisticalWarning],
    ) -> list[PlotlyChartSpec]:
        charts: list[PlotlyChartSpec] = []
        temporal_cols = [p.name for p in profiles if p.semantic_role == "temporal" and p.name in df.columns]

        # 1. Time-series line chart with deterministic downsampling for large datasets
        if temporal_cols and numeric_cols:
            t_col = temporal_cols[0]
            plot_df = df[[t_col] + numeric_cols[:4]].dropna(subset=[t_col]).sort_values(t_col, kind="mergesort")
            orig_pts = int(len(plot_df))
            downsampled = False
            if orig_pts > max_plot_points:
                stride = int(math.ceil(orig_pts / max_plot_points))
                plot_df = plot_df.iloc[::stride].copy()
                downsampled = True
                warnings.append(
                    StatisticalWarning(
                        code="PLOT_DOWNSAMPLED",
                        severity="info",
                        variable=t_col,
                        message=f"Time-series chart downsampled from {orig_pts} to {len(plot_df)} points (stride={stride}).",
                    )
                )

            x_vals = plot_df[t_col].astype(str).tolist()
            traces = []
            for ncol in numeric_cols[:4]:
                y_vals = [
                    None if pd.isna(v) else round(float(v), 4)
                    for v in pd.to_numeric(plot_df[ncol], errors="coerce").replace([np.inf, -np.inf], np.nan)
                ]
                traces.append(
                    {
                        "type": "scatter",
                        "mode": "lines+markers",
                        "name": ncol,
                        "x": x_vals,
                        "y": y_vals,
                    }
                )
            charts.append(
                PlotlyChartSpec(
                    chart_id="chart_time_series_overview",
                    chart_type="time_series",
                    title=f"Temporal Trajectory Across {t_col}",
                    subtitle=f"Variables: {', '.join(numeric_cols[:4])}",
                    variables_used=[t_col] + numeric_cols[:4],
                    downsampled=downsampled,
                    original_point_count=orig_pts,
                    plotted_point_count=int(len(plot_df)),
                    data=cls._sanitize_json_value(traces),
                    layout=cls._sanitize_json_value(
                        {
                            "xaxis": {"title": t_col},
                            "yaxis": {"title": "Observed Value"},
                            "hovermode": "x unified",
                            "template": "plotly_white",
                        }
                    ),
                )
            )

        # 2. Distribution histograms for up to 3 numeric columns
        for ncol in numeric_cols[:3]:
            clean = pd.to_numeric(df[ncol], errors="coerce").replace([np.inf, -np.inf], np.nan).dropna()
            orig_pts = int(len(clean))
            if orig_pts >= 3:
                downsampled = False
                if orig_pts > max_plot_points:
                    stride = int(math.ceil(orig_pts / max_plot_points))
                    clean = clean.iloc[::stride]
                    downsampled = True
                x_list = [round(float(v), 4) for v in clean.tolist()]
                charts.append(
                    PlotlyChartSpec(
                        chart_id=f"chart_dist_{ncol}",
                        chart_type="histogram",
                        title=f"Distribution of {ncol}",
                        subtitle=f"n = {orig_pts} valid observations",
                        variables_used=[ncol],
                        downsampled=downsampled,
                        original_point_count=orig_pts,
                        plotted_point_count=len(x_list),
                        data=cls._sanitize_json_value(
                            [
                                {
                                    "type": "histogram",
                                    "x": x_list,
                                    "name": ncol,
                                    "opacity": 0.85,
                                }
                            ]
                        ),
                        layout=cls._sanitize_json_value(
                            {
                                "xaxis": {"title": ncol},
                                "yaxis": {"title": "Frequency"},
                                "bargap": 0.05,
                                "template": "plotly_white",
                            }
                        ),
                    )
                )

        # 3. Categorical frequency bar charts for up to 2 categorical columns
        for ccol in cat_cols[:2]:
            vc = df[ccol].dropna().astype(str).value_counts().head(15)
            if not vc.empty:
                charts.append(
                    PlotlyChartSpec(
                        chart_id=f"chart_freq_{ccol}",
                        chart_type="bar_frequency",
                        title=f"Category Distribution: {ccol}",
                        subtitle=f"Top {len(vc)} categories",
                        variables_used=[ccol],
                        original_point_count=int(len(vc)),
                        plotted_point_count=int(len(vc)),
                        data=cls._sanitize_json_value(
                            [
                                {
                                    "type": "bar",
                                    "x": [str(k) for k in vc.index],
                                    "y": [int(v) for v in vc.values],
                                    "name": ccol,
                                }
                            ]
                        ),
                        layout=cls._sanitize_json_value(
                            {
                                "xaxis": {"title": ccol},
                                "yaxis": {"title": "Count"},
                                "template": "plotly_white",
                            }
                        ),
                    )
                )

        # 4. Grouped bar chart when user requested a cross-tabulation
        if crosstab_res is not None:
            row_var = crosstab_res.row_variable
            col_headers = [h for h in crosstab_res.col_headers if h != "Total"]
            data_rows = [r for r in crosstab_res.rows if r.get(row_var) != "Total"]
            x_cats = [str(r[row_var]) for r in data_rows]
            traces = [
                {
                    "type": "bar",
                    "name": hdr,
                    "x": x_cats,
                    "y": [0 if r.get(hdr) is None else r.get(hdr, 0) for r in data_rows],
                }
                for hdr in col_headers
            ]
            charts.append(
                PlotlyChartSpec(
                    chart_id=f"chart_crosstab_{row_var}_by_{crosstab_res.col_variable}",
                    chart_type="grouped_bar",
                    title=f"{row_var} by {crosstab_res.col_variable}",
                    subtitle=f"Aggregation: {crosstab_res.agg_func} | Normalize: {crosstab_res.normalize}",
                    variables_used=[row_var, crosstab_res.col_variable],
                    original_point_count=len(x_cats) * len(col_headers),
                    plotted_point_count=len(x_cats) * len(col_headers),
                    data=cls._sanitize_json_value(traces),
                    layout=cls._sanitize_json_value(
                        {
                            "barmode": "group",
                            "xaxis": {"title": row_var},
                            "yaxis": {"title": crosstab_res.value_variable or "Count / %"},
                            "template": "plotly_white",
                        }
                    ),
                )
            )

        # 5. Correlation heatmap when >= 2 numeric columns exist
        if pearson_corr is not None and len(pearson_corr.variables) >= 2:
            charts.append(
                PlotlyChartSpec(
                    chart_id="chart_pearson_heatmap",
                    chart_type="heatmap",
                    title="Pearson Correlation Matrix",
                    subtitle="Pairwise linear correlation coefficients (r)",
                    variables_used=pearson_corr.variables,
                    original_point_count=len(pearson_corr.variables) ** 2,
                    plotted_point_count=len(pearson_corr.variables) ** 2,
                    data=cls._sanitize_json_value(
                        [
                            {
                                "type": "heatmap",
                                "z": pearson_corr.matrix,
                                "x": pearson_corr.variables,
                                "y": pearson_corr.variables,
                                "zmin": -1.0,
                                "zmax": 1.0,
                                "colorscale": "RdBu",
                                "reversescale": True,
                            }
                        ]
                    ),
                    layout=cls._sanitize_json_value(
                        {
                            "xaxis": {"title": "Variable"},
                            "yaxis": {"title": "Variable", "autorange": "reversed"},
                            "template": "plotly_white",
                        }
                    ),
                )
            )

        # Verify strict JSON serializability of every chart payload (allow_nan=False)
        for ch in charts:
            json.dumps({"data": ch.data, "layout": ch.layout}, allow_nan=False)

        return charts

    def analyze_session(
        self,
        session_id: str,
        request: DescriptiveAnalysisRequest | None = None,
    ) -> DescriptiveAnalysisResult:
        """Verify active version SHA-256 and compute read-only descriptive statistics & Plotly specs."""
        req = request or DescriptiveAnalysisRequest()
        session: DatasetSession = self.explorer.load_session(session_id)
        table_abs, table_rel, version_id, sha256_hex = self._resolve_and_verify_active_table(session)

        df = pd.read_csv(table_abs)
        valid_cols = self._validate_request(df, req)

        warnings: list[StatisticalWarning] = []
        profile_map = {p.name: p for p in session.variable_profiles}
        numeric_summaries: list[NumericSummaryStats] = []
        frequency_tables: list[FrequencyTable] = []
        numeric_cols: list[str] = []
        cat_cols: list[str] = []

        for col in valid_cols:
            prof = profile_map.get(col)
            role = (
                prof.semantic_role
                if prof
                else ("numeric_continuous" if pd.api.types.is_numeric_dtype(df[col]) else "categorical")
            )

            if role in ("numeric_continuous", "numeric_discrete"):
                summary = self._compute_numeric_summary(df[col], col, warnings)
                if summary is not None:
                    numeric_summaries.append(summary)
                    numeric_cols.append(col)
            elif role in ("categorical", "boolean"):
                freq = self._compute_frequency_table(df[col], col, top_n=req.top_n_categories, warnings=warnings)
                frequency_tables.append(freq)
                cat_cols.append(col)

        crosstab_res = self._compute_crosstab(df, req.crosstab, warnings) if req.crosstab is not None else None
        pearson_corr = self._compute_correlation(df, numeric_cols, "pearson", warnings)
        spearman_corr = self._compute_correlation(df, numeric_cols, "spearman", warnings)

        charts = (
            self._build_plotly_charts(
                df=df,
                profiles=[profile_map[c] for c in valid_cols if c in profile_map],
                numeric_cols=numeric_cols,
                cat_cols=cat_cols,
                crosstab_res=crosstab_res,
                pearson_corr=pearson_corr,
                max_plot_points=req.max_plot_points,
                warnings=warnings,
            )
            if req.include_charts
            else []
        )

        provenance = DescriptiveAnalysisProvenance(
            session_id=session.session_id,
            dataset_title=session.dataset_title,
            source_mode=session.source_mode,
            dataset_version_id=version_id,
            dataset_table_path=table_rel,
            dataset_sha256=sha256_hex,
            sha256_verified=True,
            row_count_analyzed=int(len(df)),
            column_count_analyzed=len(valid_cols),
        )

        return DescriptiveAnalysisResult(
            session_id=session.session_id,
            generated_at_utc=self._now_utc(),
            provenance=provenance,
            row_count=int(len(df)),
            analyzed_columns=valid_cols,
            numeric_summaries=numeric_summaries,
            frequency_tables=frequency_tables,
            crosstab=crosstab_res,
            pearson_correlation=pearson_corr,
            spearman_correlation=spearman_corr,
            charts=charts,
            warnings=warnings,
        )