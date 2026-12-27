"""
STAGE B — PHASE B4.1: HARDENED AI-ASSISTED METHOD RECOMMENDATION & USER-SELECTED ANALYSIS
(api/method_recommender.py)

Provides:
1. Diagnostic method recommendation based on research question, sample size, and VariableProfiles
   (advisory only; requires explicit user selection and parameterization).
2. Strict B2 immutable active-version enforcement and SHA-256 integrity verification prior to
   running any inferential analysis (never reads mutable working_table_path directly).
3. Hardened execution of:
   - time_series_trend_and_breaks (chronological sorting, duplicate_policy, OLS + Newey-West HAC,
     Mann-Kendall, rank-validated ADF with result_object=True, Bonferroni-adjusted Chow break scan)
   - ols_multiple_regression (HC3 robust SEs, rank-deficiency & constant-predictor guards, VIF)
   - correlation_analysis (Pearson r & Spearman rho with constant-series & low-n handling)
   - group_comparison_parametric (Welch's t-test / Welch's heteroscedastic ANOVA / One-Way ANOVA)
   - group_comparison_nonparametric (Mann-Whitney U / Kruskal-Wallis H + singleton reporting)
   - categorical_association (Chi-Square test of independence + Cramer's V)
4. Full-response strict RFC-8259 JSON serialization (allow_nan=False).
"""

from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

import numpy as np
import pandas as pd
import statsmodels.api as sm
from pydantic import BaseModel, Field
from scipy import stats
from statsmodels.stats.diagnostic import het_breuschpagan
from statsmodels.stats.oneway import anova_oneway
from statsmodels.stats.outliers_influence import variance_inflation_factor
from statsmodels.stats.stattools import durbin_watson
from statsmodels.tsa.stattools import adfuller

from api.data_preparation import InteractiveDataPreparer
from api.descriptive_stats import PlotlyChartSpec
from api.discovery_explorer import (
    DatasetSession,
    InteractiveDatasetExplorer,
    VariableProfile,
)
from api.warehouses import IntegrityVerifier

PROJECT_ROOT = Path(__file__).resolve().parent.parent


# ============================================================
# 1. METHOD RECOMMENDATION & EXECUTION SCHEMAS
# ============================================================

StatisticalMethodId = Literal[
    "time_series_trend_and_breaks",
    "ols_multiple_regression",
    "correlation_analysis",
    "group_comparison_parametric",
    "group_comparison_nonparametric",
    "categorical_association",
]


class InferentialAnalysisProvenance(BaseModel):
    session_id: str
    dataset_title: str
    source_mode: str
    dataset_version_id: str
    dataset_table_path: str
    dataset_sha256: str
    sha256_verified: bool
    row_count_loaded: int
    engine_version: str = "B4.1.0-hardened"


class MethodRecommendation(BaseModel):
    """Advisory method card presented to the user before they select what to run."""

    method_id: StatisticalMethodId
    title: str
    category: Literal["Time Series & Econometrics", "Regression", "Bivariate Association", "Group Comparison"]
    suitability: Literal["recommended", "applicable", "caution"]
    suggested_parameters: dict[str, Any] = Field(default_factory=dict)
    rationale: str
    assumptions: list[str] = Field(default_factory=list)
    limitations: str


class MethodRecommendationResponse(BaseModel):
    session_id: str
    evaluated_version_id: str
    research_question: str = ""
    requires_user_selection: bool = True
    recommendations: list[MethodRecommendation] = Field(default_factory=list)


class MethodExecutionSpec(BaseModel):
    """User-approved statistical test configuration."""

    method_id: StatisticalMethodId
    parameters: dict[str, Any] = Field(default_factory=dict)


class StatisticalExecutionRequest(BaseModel):
    selected_methods: list[MethodExecutionSpec] = Field(min_length=1)
    alpha: float = Field(default=0.05, gt=0.0, lt=1.0)


class MethodResult(BaseModel):
    """Structured output, diagnostics, interpretation, and Plotly chart for a user-selected test."""

    method_id: StatisticalMethodId
    title: str
    parameters_used: dict[str, Any]
    sample_size_used: int
    alpha: float
    headline_finding: str
    summary_metrics: dict[str, Any] = Field(default_factory=dict)
    result_table: list[dict[str, Any]] = Field(default_factory=list)
    assumption_warnings: list[str] = Field(default_factory=list)
    interpretation: str
    chart: PlotlyChartSpec | None = None


class StatisticalExecutionResponse(BaseModel):
    session_id: str
    provenance: InferentialAnalysisProvenance
    executed_at_utc: str
    alpha: float
    results: list[MethodResult] = Field(default_factory=list)


# ============================================================
# 2. METHOD RECOMMENDER & EXECUTION ENGINE
# ============================================================

class UserControlledAnalysisEngine:
    """Recommends appropriate statistical methods and executes strictly user-chosen analyses."""

    def __init__(
        self,
        explorer: InteractiveDatasetExplorer | None = None,
        preparer: InteractiveDataPreparer | None = None,
    ):
        self.explorer = explorer or InteractiveDatasetExplorer()
        self.preparer = preparer or InteractiveDataPreparer(explorer=self.explorer)

    @staticmethod
    def _now_utc() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _sanitize_json_value(val: Any) -> Any:
        if val is None:
            return None
        if isinstance(val, (np.integer,)):
            return int(val)
        if isinstance(val, (np.bool_, bool)):
            return bool(val)
        if isinstance(val, (float, np.floating)):
            fval = float(val)
            return None if (math.isnan(fval) or math.isinf(fval)) else fval
        if isinstance(val, dict):
            return {str(k): UserControlledAnalysisEngine._sanitize_json_value(v) for k, v in val.items()}
        if isinstance(val, (list, tuple)):
            return [UserControlledAnalysisEngine._sanitize_json_value(v) for v in val]
        return val

    def _resolve_and_verify_active_table(
        self, session: DatasetSession
    ) -> tuple[DatasetSession, Path, str, str, str]:
        """
        Enforce B2 immutable active-version usage for inferential analysis.
        If the session has not yet materialized an immutable B2 baseline version, materialize v001
        via InteractiveDataPreparer._ensure_baseline_version(session). Never falls back to
        reading mutable working_table_path directly.
        """
        if not session.current_version_id or not session.version_history:
            session, _ = self.preparer._ensure_baseline_version(session)

        ver_rec = next(
            (v for v in session.version_history if v.version_id == session.current_version_id),
            None,
        )
        if ver_rec is None:
            raise ValueError(
                f"Session '{session.session_id}' references missing immutable version '{session.current_version_id}'."
            )

        abs_path = self.explorer.validate_session_storage_path(ver_rec.table_path)
        if not abs_path.is_file():
            raise FileNotFoundError(f"Immutable dataset version file not found: '{ver_rec.table_path}'.")
        if not IntegrityVerifier.verify_file_checksum(abs_path, ver_rec.sha256_checksum):
            raise ValueError(
                f"SHA-256 integrity verification failed for immutable dataset version '{ver_rec.version_id}'."
            )
        return session, abs_path, ver_rec.table_path, ver_rec.version_id, ver_rec.sha256_checksum

    @staticmethod
    def _coerce_numeric_with_audit(series: pd.Series, col_name: str) -> tuple[pd.Series, int, int]:
        """
        Convert series to numeric while explicitly counting:
        - raw_missing_count: original NaNs/None
        - coerced_invalid_count: non-null strings/tokens coerced to NaN
        """
        raw_non_null = int(series.notna().sum())
        raw_missing = int(len(series) - raw_non_null)
        num_s = pd.to_numeric(series, errors="coerce").replace([np.inf, -np.inf], np.nan)
        valid_non_null = int(num_s.notna().sum())
        coerced_invalid = max(0, raw_non_null - valid_non_null)
        if valid_non_null == 0:
            raise ValueError(
                f"Column '{col_name}' contains 0 valid numeric observations ({coerced_invalid} non-numeric, {raw_missing} missing)."
            )
        return num_s, raw_missing, coerced_invalid

    def recommend_methods(
        self,
        session_id: str,
        research_question: str = "",
    ) -> MethodRecommendationResponse:
        """Inspect active session VariableProfiles & research question to recommend suitable methods."""
        session: DatasetSession = self.explorer.load_session(session_id)
        session, _, _, version_id, _ = self._resolve_and_verify_active_table(session)
        profiles: list[VariableProfile] = session.variable_profiles
        n = session.row_count
        q_low = research_question.lower()

        temporal_cols = [p.name for p in profiles if p.semantic_role == "temporal"]
        numeric_cols = [p.name for p in profiles if p.semantic_role in ("numeric_continuous", "numeric_discrete")]
        cat_cols = [p.name for p in profiles if p.semantic_role in ("categorical", "boolean") and 2 <= p.unique_count <= 20]

        recs: list[MethodRecommendation] = []

        if temporal_cols and numeric_cols:
            is_trend_query = any(w in q_low for w in ("trend", "over time", "growth", "trajectory", "forecast", "break", "change"))
            recs.append(
                MethodRecommendation(
                    method_id="time_series_trend_and_breaks",
                    title="Time-Series Trend, HAC Regression & Structural Break Analysis",
                    category="Time Series & Econometrics",
                    suitability="recommended" if (is_trend_query or n >= 10) else "applicable",
                    suggested_parameters={
                        "time_column": temporal_cols[0],
                        "target_column": numeric_cols[0],
                        "duplicate_policy": "error",
                    },
                    rationale=(
                        f"Dataset includes temporal index '{temporal_cols[0]}' and numeric outcome '{numeric_cols[0]}' "
                        f"across {n} observations; combines Newey-West HAC slope, Mann-Kendall trend, rank-checked ADF unit-root test, and Bonferroni-adjusted Chow break scan."
                    ),
                    assumptions=[
                        "Observations are ordered chronologically without unaggregated duplicate timestamps.",
                        "Newey-West HAC standard errors account for serial autocorrelation.",
                    ],
                    limitations="Chow single-break scan is exploratory and tests interior regime shifts; multiple breaks require segmented models.",
                )
            )

        if len(numeric_cols) >= 2:
            is_corr_query = any(w in q_low for w in ("correlat", "associat", "relationship", "link", "between"))
            recs.append(
                MethodRecommendation(
                    method_id="correlation_analysis",
                    title="Bivariate Correlation Analysis (Pearson r & Spearman rho)",
                    category="Bivariate Association",
                    suitability="recommended" if is_corr_query else "applicable",
                    suggested_parameters={"variables": numeric_cols[:6]},
                    rationale=(
                        f"Detected {len(numeric_cols)} numeric variables ({', '.join(numeric_cols[:4])}); "
                        "reports both parametric Pearson r and rank-based Spearman rho with exact two-tailed p-values."
                    ),
                    assumptions=[
                        "Pearson r assumes linear association and non-zero variance.",
                        "Spearman rho requires monotonic ordinal ranking and non-zero variance.",
                    ],
                    limitations="Bivariate correlation does not establish causal direction or control for confounders.",
                )
            )

        if len(numeric_cols) >= 2 and n >= 15:
            is_reg_query = any(w in q_low for w in ("predict", "driver", "effect", "impact", "determinant", "regress", "explain"))
            recs.append(
                MethodRecommendation(
                    method_id="ols_multiple_regression",
                    title="Multivariable OLS Regression (HC3 Heteroscedasticity-Robust)",
                    category="Regression",
                    suitability="recommended" if is_reg_query else "applicable",
                    suggested_parameters={
                        "dependent_variable": numeric_cols[0],
                        "independent_variables": numeric_cols[1:4],
                    },
                    rationale=(
                        f"Models '{numeric_cols[0]}' as a linear function of {numeric_cols[1:4]} "
                        "using HC3 robust standard errors, design-matrix rank checks, and VIF diagnostics."
                    ),
                    assumptions=[
                        "Linearity in parameters, full design-matrix column rank, and exogeneity of predictors.",
                        "No severe multicollinearity (VIF < 10).",
                    ],
                    limitations="In time-series data with unit roots, level OLS may exhibit spurious correlation unless differenced.",
                )
            )

        if cat_cols and numeric_cols:
            is_group_query = any(w in q_low for w in ("compare", "difference", "across", "between", "group", "region", "sector"))
            recs.append(
                MethodRecommendation(
                    method_id="group_comparison_parametric",
                    title="Parametric Group Comparison (Welch's t-Test / Welch's & Classical ANOVA)",
                    category="Group Comparison",
                    suitability="recommended" if is_group_query else "applicable",
                    suggested_parameters={
                        "group_variable": cat_cols[0],
                        "outcome_variable": numeric_cols[0],
                    },
                    rationale=(
                        f"Compares mean '{numeric_cols[0]}' across levels of '{cat_cols[0]}' "
                        "with Levene variance diagnostics, automatic Welch's unequal-variance ANOVA when variance homogeneity fails, and effect size."
                    ),
                    assumptions=[
                        "Independent observations within and across groups.",
                        "Approximate normality of group sampling distributions.",
                    ],
                    limitations="Sensitive to heavy tails or outliers in small subgroups; pair with non-parametric test if skewed.",
                )
            )
            recs.append(
                MethodRecommendation(
                    method_id="group_comparison_nonparametric",
                    title="Non-Parametric Group Comparison (Mann-Whitney U / Kruskal-Wallis H)",
                    category="Group Comparison",
                    suitability="applicable",
                    suggested_parameters={
                        "group_variable": cat_cols[0],
                        "outcome_variable": numeric_cols[0],
                    },
                    rationale=(
                        f"Distribution-free comparison of '{numeric_cols[0]}' medians and IQRs across '{cat_cols[0]}' groups."
                    ),
                    assumptions=["Independent observations and similar distribution shapes for strict median inference."],
                    limitations="Lower statistical power than parametric tests when normality holds.",
                )
            )

        if len(cat_cols) >= 2:
            recs.append(
                MethodRecommendation(
                    method_id="categorical_association",
                    title="Categorical Independence Test (Pearson Chi-Square & Cramér's V)",
                    category="Bivariate Association",
                    suitability="applicable",
                    suggested_parameters={
                        "row_variable": cat_cols[0],
                        "col_variable": cat_cols[1],
                    },
                    rationale=(
                        f"Tests statistical independence between categorical variables '{cat_cols[0]}' and '{cat_cols[1]}'."
                    ),
                    assumptions=["Independent observations; expected cell counts >= 5 in at least 80% of contingency cells."],
                    limitations="Chi-square p-values scale with sample size; inspect Cramér's V for practical association strength.",
                )
            )

        return MethodRecommendationResponse(
            session_id=session.session_id,
            evaluated_version_id=version_id,
            research_question=research_question,
            requires_user_selection=True,
            recommendations=recs,
        )

    # ------------------------------------------------------------
    # USER-SELECTED METHOD EXECUTION ROUTER
    # ------------------------------------------------------------

    def execute_selected_methods(
        self,
        session_id: str,
        request: StatisticalExecutionRequest,
    ) -> StatisticalExecutionResponse:
        """Verify B2 active version SHA-256 and execute strictly the user-selected statistical methods."""
        session: DatasetSession = self.explorer.load_session(session_id)
        session, table_abs, table_rel, version_id, sha256_hex = self._resolve_and_verify_active_table(session)
        df = pd.read_csv(table_abs)
        if df.empty:
            raise ValueError("Cannot execute inferential analysis on an empty dataset (0 rows).")

        alpha = request.alpha
        results: list[MethodResult] = []
        for spec in request.selected_methods:
            if spec.method_id == "time_series_trend_and_breaks":
                results.append(self._run_time_series_analysis(df, spec.parameters, alpha))
            elif spec.method_id == "ols_multiple_regression":
                results.append(self._run_ols_regression(df, spec.parameters, alpha))
            elif spec.method_id == "correlation_analysis":
                results.append(self._run_correlation_analysis(df, spec.parameters, alpha))
            elif spec.method_id == "group_comparison_parametric":
                results.append(self._run_parametric_group_comparison(df, spec.parameters, alpha))
            elif spec.method_id == "group_comparison_nonparametric":
                results.append(self._run_nonparametric_group_comparison(df, spec.parameters, alpha))
            elif spec.method_id == "categorical_association":
                results.append(self._run_categorical_association(df, spec.parameters, alpha))
            else:
                raise ValueError(f"Unsupported statistical method_id: '{spec.method_id}'.")

        for r in results:
            r.summary_metrics = self._sanitize_json_value(r.summary_metrics)
            r.result_table = self._sanitize_json_value(r.result_table)
            if r.chart is not None:
                r.chart.data = self._sanitize_json_value(r.chart.data)
                r.chart.layout = self._sanitize_json_value(r.chart.layout)

        provenance = InferentialAnalysisProvenance(
            session_id=session.session_id,
            dataset_title=session.dataset_title,
            source_mode=session.source_mode,
            dataset_version_id=version_id,
            dataset_table_path=table_rel,
            dataset_sha256=sha256_hex,
            sha256_verified=True,
            row_count_loaded=int(len(df)),
        )

        response = StatisticalExecutionResponse(
            session_id=session.session_id,
            provenance=provenance,
            executed_at_utc=self._now_utc(),
            alpha=alpha,
            results=results,
        )
        json.dumps(response.model_dump(), allow_nan=False)
        return response

    # ------------------------------------------------------------
    # INDIVIDUAL STATISTICAL IMPLEMENTATIONS
    # ------------------------------------------------------------

    @classmethod
    def _evaluate_adf_safely(
        cls,
        y: np.ndarray,
        alpha: float,
        warnings: list[str],
    ) -> tuple[float | None, float | None, int | None, str]:
        """
        Pre-validate sample size, series variation, and differenced lag design-matrix rank
        before calling statsmodels.tsa.stattools.adfuller(..., result_object=True).
        Never suppresses SingularMatrixWarning or fabricates test statistics.
        """
        n = len(y)
        if n < 12:
            warnings.append(
                f"ADF unit-root test omitted: sample size n={n} is below minimum n=12 required for reliable critical values."
            )
            return None, None, None, "omitted_insufficient_sample_size"

        if np.ptp(y) <= 1e-12 or np.std(y, ddof=1) <= 1e-12:
            warnings.append(
                "ADF unit-root test omitted: target series has zero variance (constant series)."
            )
            return None, None, None, "omitted_constant_series"

        dy = np.diff(y)
        if np.ptp(dy) <= 1e-12:
            warnings.append(
                "ADF unit-root test omitted: first differences are constant (exact deterministic linear trend with zero residual innovation)."
            )
            return None, None, None, "omitted_constant_first_differences"

        max_candidate_lag = min(int(np.floor(12.0 * (n / 100.0) ** 0.25)), max(0, (n - 5) // 2))
        safe_maxlag: int | None = None
        for lag in range(max_candidate_lag, -1, -1):
            rows_avail = len(dy) - lag
            if rows_avail < lag + 4:
                continue
            cols_list = [np.ones(rows_avail), y[lag : lag + rows_avail]]
            for j in range(1, lag + 1):
                cols_list.append(dy[lag - j : lag - j + rows_avail])
            X_design = np.column_stack(cols_list)
            if np.linalg.matrix_rank(X_design) == X_design.shape[1]:
                safe_maxlag = lag
                break

        if safe_maxlag is None:
            warnings.append(
                "ADF unit-root test omitted: augmented Dickey-Fuller design matrix is rank-deficient even at lag 0."
            )
            return None, None, None, "omitted_rank_deficient_design"

        if safe_maxlag < max_candidate_lag:
            warnings.append(
                f"ADF maximum lag capped at {safe_maxlag} (from {max_candidate_lag}) to avoid rank-deficient differenced lag combinations."
            )

        adf_res = adfuller(
            y,
            maxlag=safe_maxlag,
            autolag="AIC",
            store=False,
            regresults=False,
            result_object=True,
        )
        raw_stat = getattr(adf_res, "statistic", getattr(adf_res, "adfstat", None))
        raw_lag = getattr(adf_res, "lags", getattr(adf_res, "usedlag", safe_maxlag))
        adf_stat = float(raw_stat)
        adf_p = float(adf_res.pvalue)
        used_lag = int(raw_lag) if raw_lag is not None else int(safe_maxlag)

        if not (np.isfinite(adf_stat) and np.isfinite(adf_p)):
            warnings.append("ADF unit-root test produced non-finite output; result marked undefined.")
            return None, None, used_lag, "undefined_non_finite"

        adf_stat_r = round(adf_stat, 4)
        adf_p_r = round(adf_p, 4)
        if adf_p_r >= alpha:
            warnings.append(
                f"ADF unit-root test cannot reject non-stationarity (stat={adf_stat_r}, p={adf_p_r} >= {alpha}, used_lag={used_lag})."
            )
        return adf_stat_r, adf_p_r, used_lag, "computed"

    @classmethod
    def _run_time_series_analysis(cls, df: pd.DataFrame, params: dict[str, Any], alpha: float) -> MethodResult:
        t_col = params.get("time_column")
        y_col = params.get("target_column")
        dup_policy: str = params.get("duplicate_policy", "error")

        if not t_col or t_col not in df.columns or not y_col or y_col not in df.columns:
            raise ValueError("time_series_trend_and_breaks requires valid 'time_column' and 'target_column'.")
        if t_col == y_col:
            raise ValueError("'time_column' and 'target_column' must be distinct columns.")
        if dup_policy not in ("error", "mean", "first", "last"):
            raise ValueError(f"Invalid duplicate_policy '{dup_policy}'; expected one of 'error', 'mean', 'first', 'last'.")

        total_rows = int(len(df))
        y_num, _, coerced_y = cls._coerce_numeric_with_audit(df[y_col], y_col)

        t_raw = df[t_col]
        t_num = pd.to_numeric(t_raw, errors="coerce")
        if t_num.notna().sum() == t_raw.notna().sum() and t_raw.notna().sum() > 0:
            t_sort_key = t_num
            t_display = t_raw.astype(str)
        else:
            t_dt = pd.to_datetime(t_raw, errors="coerce", format="mixed")
            t_sort_key = t_dt
            t_display = t_dt.dt.strftime("%Y-%m-%d").where(t_dt.notna(), None)

        work = pd.DataFrame({"_t_key": t_sort_key, "_t_label": t_display, "_y": y_num})
        invalid_time_rows = int(work["_t_key"].isna().sum())
        valid_mask = work["_t_key"].notna() & work["_y"].notna()
        dropped_rows = total_rows - int(valid_mask.sum())
        work = work.loc[valid_mask].sort_values("_t_key", kind="mergesort").reset_index(drop=True)

        warnings: list[str] = []
        if coerced_y > 0:
            warnings.append(f"Excluded {coerced_y} non-numeric coerced value(s) in '{y_col}'.")
        if invalid_time_rows > 0:
            warnings.append(f"Excluded {invalid_time_rows} row(s) with missing or unparseable timestamps in '{t_col}'.")

        dup_count = int(work["_t_key"].duplicated().sum())
        if dup_count > 0:
            if dup_policy == "error":
                raise ValueError(
                    f"Duplicate timestamps ({dup_count} duplicate row(s)) found in '{t_col}'. "
                    "Pass duplicate_policy='mean' | 'first' | 'last' or filter panel entities before running time-series analysis."
                )
            if dup_policy == "mean":
                work = (
                    work.groupby("_t_key", as_index=False, sort=True)
                    .agg({"_t_label": "first", "_y": "mean"})
                )
            elif dup_policy == "first":
                work = work.drop_duplicates(subset=["_t_key"], keep="first").reset_index(drop=True)
            elif dup_policy == "last":
                work = work.drop_duplicates(subset=["_t_key"], keep="last").reset_index(drop=True)
            warnings.append(
                f"Aggregated {dup_count} duplicate timestamp row(s) in '{t_col}' using duplicate_policy='{dup_policy}'."
            )

        n = int(len(work))
        if n < 6:
            raise ValueError(f"Time-series analysis requires at least 6 valid chronological observations (got {n}).")

        y = work["_y"].to_numpy(dtype=float)
        t_idx = np.arange(n, dtype=float)
        X = sm.add_constant(t_idx)

        is_constant_y = bool(np.ptp(y) <= 1e-12)
        if is_constant_y:
            warnings.append(f"Target '{y_col}' is constant across all {n} periods; slope is 0.0 and R² is undefined.")
            intercept = float(y[0])
            intercept_se = 0.0
            intercept_p: float | None = None
            slope = 0.0
            se_hac = 0.0
            p_hac = 1.0
            r2 = 0.0
            dw: float | None = None
            resid_sq_sum = 0.0
            fitted_vals = [round(float(v), 4) for v in y]
        else:
            maxlags = max(1, min(int(np.floor(4 * (n / 100) ** (2 / 9))), n // 3))
            ols_hac = sm.OLS(y, X).fit(cov_type="HAC", cov_kwds={"maxlags": maxlags})
            intercept = float(ols_hac.params[0])
            intercept_se = float(ols_hac.bse[0])
            intercept_p = round(float(ols_hac.pvalues[0]), 4) if np.isfinite(ols_hac.pvalues[0]) else None
            slope = float(ols_hac.params[1])
            se_hac = float(ols_hac.bse[1])
            p_hac = float(ols_hac.pvalues[1]) if np.isfinite(ols_hac.pvalues[1]) else 1.0
            r2 = float(ols_hac.rsquared) if np.isfinite(ols_hac.rsquared) else 0.0
            resid_sq_sum = float(np.sum(ols_hac.resid ** 2))
            dw = float(durbin_watson(ols_hac.resid)) if resid_sq_sum > 0 else None
            fitted_vals = [round(float(v), 4) for v in ols_hac.fittedvalues]

        tau, mk_p = stats.kendalltau(t_idx, y)
        tau = float(tau) if not np.isnan(tau) else 0.0
        mk_p = float(mk_p) if not np.isnan(mk_p) else 1.0

        adf_stat, adf_p, adf_used_lag, adf_status = cls._evaluate_adf_safely(y, alpha, warnings)

        if resid_sq_sum > 1e-12:
            _, bp_p, _, _ = het_breuschpagan(ols_hac.resid, X)
            if np.isfinite(bp_p) and float(bp_p) < alpha:
                warnings.append(f"Breusch-Pagan test indicates heteroscedasticity (p={float(bp_p):.4f}); HAC SEs applied.")
        if dw is not None and (dw < 1.5 or dw > 2.5):
            warnings.append(f"Durbin-Watson={dw:.2f} indicates serial autocorrelation; Newey-West HAC SEs applied.")

        best_f = 0.0
        best_p_raw = 1.0
        best_p_adj = 1.0
        best_break_label: str | None = None
        trim = max(3, int(0.15 * n))
        candidate_indices = list(range(trim, n - trim))
        num_candidates = len(candidate_indices)
        if num_candidates >= 1 and resid_sq_sum > 1e-12:
            for k in candidate_indices:
                r1 = sm.OLS(y[:k], X[:k]).fit().resid
                r2_res = sm.OLS(y[k:], X[k:]).fit().resid
                rss_split = float(np.sum(r1 ** 2) + np.sum(r2_res ** 2))
                denom = rss_split / max(1, n - 4)
                if denom > 1e-12:
                    f_val = ((resid_sq_sum - rss_split) / 2.0) / denom
                    p_val = float(1.0 - stats.f.cdf(f_val, 2, n - 4))
                    if f_val > best_f:
                        best_f = float(f_val)
                        best_p_raw = p_val
                        best_break_label = str(work["_t_label"].iloc[k])
            if best_break_label is not None:
                best_p_adj = min(1.0, best_p_raw * num_candidates)
                if best_p_adj < alpha:
                    warnings.append(
                        f"Exploratory Chow break scan suggests a structural shift around '{best_break_label}' "
                        f"(Chow F={best_f:.2f}, Bonferroni-adjusted p={best_p_adj:.4f}, raw p={best_p_raw:.4f} across {num_candidates} candidate points)."
                    )

        direction = "upward" if slope > 1e-12 else ("downward" if slope < -1e-12 else "flat")
        sig_label = "statistically significant" if p_hac < alpha else "not statistically significant"
        headline = f"{y_col} exhibits a {sig_label} {direction} linear trend ({slope:+.4f}/period, HAC p={p_hac:.4f})."

        x_labels = work["_t_label"].astype(str).tolist()
        chart = PlotlyChartSpec(
            chart_id=f"ts_trend_{y_col}",
            chart_type="time_series",
            title=f"Trend & Fitted Trajectory: {y_col}",
            subtitle=f"Slope = {slope:+.4f}/period (HAC p = {p_hac:.4f}) | R² = {r2:.3f}",
            variables_used=[t_col, y_col],
            original_point_count=n,
            plotted_point_count=n,
            data=[
                {"type": "scatter", "mode": "lines+markers", "name": f"Observed {y_col}", "x": x_labels, "y": y.round(4).tolist()},
                {"type": "scatter", "mode": "lines", "name": "OLS Linear Fit", "x": x_labels, "y": fitted_vals, "line": {"dash": "dash"}},
            ],
            layout={"xaxis": {"title": t_col}, "yaxis": {"title": y_col}, "template": "plotly_white"},
        )

        return MethodResult(
            method_id="time_series_trend_and_breaks",
            title="Time-Series Trend, HAC Regression & Structural Break Analysis",
            parameters_used={"time_column": t_col, "target_column": y_col, "duplicate_policy": dup_policy},
            sample_size_used=n,
            alpha=alpha,
            headline_finding=headline,
            summary_metrics={
                "ols_slope_per_period": round(slope, 4),
                "hac_std_error": round(se_hac, 4),
                "hac_p_value": round(p_hac, 4),
                "r_squared": round(r2, 4),
                "mann_kendall_tau": round(tau, 4),
                "mann_kendall_p_value": round(mk_p, 4),
                "durbin_watson": round(dw, 4) if dw is not None else None,
                "adf_status": adf_status,
                "adf_statistic": adf_stat,
                "adf_p_value": adf_p,
                "adf_used_lag": adf_used_lag,
                "chow_exploratory_break_period": best_break_label,
                "chow_f_stat": round(best_f, 4) if best_break_label else None,
                "chow_raw_p_value": round(best_p_raw, 4) if best_break_label else None,
                "chow_bonferroni_p_value": round(best_p_adj, 4) if best_break_label else None,
                "chow_candidates_tested": num_candidates,
                "coerced_non_numeric_rows": coerced_y,
                "dropped_missing_or_invalid_rows": dropped_rows,
            },
            result_table=[
                {"Term": "Intercept", "Estimate": round(intercept, 4), "HAC_SE": round(intercept_se, 4), "p_value": intercept_p},
                {"Term": f"Trend ({t_col})", "Estimate": round(slope, 4), "HAC_SE": round(se_hac, 4), "p_value": round(p_hac, 4)},
            ],
            assumption_warnings=warnings,
            interpretation=(
                f"Across {n} chronological periods ({x_labels[0]} to {x_labels[-1]}), {y_col} changed by an average of {slope:+.4f} units per period "
                f"(Newey-West HAC p={p_hac:.4f}; non-parametric Mann-Kendall tau={tau:.3f}, p={mk_p:.4f})."
            ),
            chart=chart,
        )

    @classmethod
    def _run_ols_regression(cls, df: pd.DataFrame, params: dict[str, Any], alpha: float) -> MethodResult:
        y_col = params.get("dependent_variable")
        x_cols_raw = params.get("independent_variables") or []
        if not y_col or y_col not in df.columns or not x_cols_raw:
            raise ValueError("ols_multiple_regression requires 'dependent_variable' and non-empty 'independent_variables'.")
        if len(set(x_cols_raw)) != len(x_cols_raw):
            raise ValueError("Duplicate predictor column names are not allowed in 'independent_variables'.")
        x_cols = list(x_cols_raw)
        if y_col in x_cols:
            raise ValueError(f"Dependent variable '{y_col}' cannot also appear in 'independent_variables'.")
        missing_x = [c for c in x_cols if c not in df.columns]
        if missing_x:
            raise ValueError(f"Predictor column(s) not found: {missing_x}.")

        cols = [y_col] + x_cols
        total_rows = int(len(df))
        coerced_counts: dict[str, int] = {}
        num_cols: dict[str, pd.Series] = {}
        for c in cols:
            s_num, _, c_invalid = cls._coerce_numeric_with_audit(df[c], c)
            num_cols[c] = s_num
            if c_invalid > 0:
                coerced_counts[c] = c_invalid

        sub = pd.DataFrame(num_cols).dropna()
        n = int(len(sub))
        dropped_rows = total_rows - n
        if n <= len(x_cols) + 2:
            raise ValueError(f"Insufficient complete observations (n={n}) for {len(x_cols)} predictor(s).")

        if sub[y_col].std(ddof=1) <= 1e-12:
            raise ValueError(f"Dependent variable '{y_col}' has zero variance across complete cases (n={n}).")
        const_preds = [c for c in x_cols if sub[c].std(ddof=1) <= 1e-12]
        if const_preds:
            raise ValueError(
                f"Constant / zero-variance predictor(s) cannot be estimated with an intercept: {const_preds}."
            )

        y = sub[y_col].to_numpy(dtype=float)
        X_raw = sub[x_cols].to_numpy(dtype=float)
        X = sm.add_constant(X_raw, has_constant="add")

        rank = int(np.linalg.matrix_rank(X))
        if rank < X.shape[1]:
            raise ValueError(
                f"OLS design matrix is rank-deficient (rank={rank} < {X.shape[1]} columns); "
                "remove perfectly collinear predictor(s) before fitting."
            )

        model = sm.OLS(y, X).fit(cov_type="HC3")
        if not (np.all(np.isfinite(model.params)) and np.all(np.isfinite(model.bse))):
            raise ValueError("OLS estimation produced non-finite parameter estimates or standard errors.")

        warnings: list[str] = []
        if coerced_counts:
            warnings.append(f"Coerced non-numeric values to missing before listwise deletion: {coerced_counts}.")
        if dropped_rows > 0:
            warnings.append(f"Excluded {dropped_rows} incomplete row(s) via listwise deletion (n={n} of {total_rows} used).")

        vifs: dict[str, float | None] = {}
        if len(x_cols) >= 2:
            for idx, xname in enumerate(x_cols):
                vif_val = float(variance_inflation_factor(X, idx + 1))
                vifs[xname] = round(vif_val, 3) if np.isfinite(vif_val) else None
                if np.isfinite(vif_val) and vif_val >= 10.0:
                    warnings.append(f"High multicollinearity on '{xname}' (VIF={vif_val:.2f} >= 10).")

        term_names = ["Intercept"] + x_cols
        coef_rows: list[dict[str, Any]] = []
        ci = model.conf_int(alpha=alpha)
        for i, term in enumerate(term_names):
            coef_rows.append(
                {
                    "Term": term,
                    "Coefficient": round(float(model.params[i]), 4),
                    "Robust_SE_HC3": round(float(model.bse[i]), 4),
                    "t_stat": round(float(model.tvalues[i]), 4),
                    "p_value": round(float(model.pvalues[i]), 4),
                    "CI_Lower": round(float(ci[i, 0]), 4),
                    "CI_Upper": round(float(ci[i, 1]), 4),
                    "VIF": vifs.get(term),
                }
            )

        r2 = float(model.rsquared)
        adj_r2 = float(model.rsquared_adj)
        f_pval = float(model.f_pvalue) if model.f_pvalue is not None else 1.0
        headline = f"OLS model explains {r2 * 100:.1f}% of variance in {y_col} (Adj. R²={adj_r2:.3f}, F p={f_pval:.4f})."

        chart = PlotlyChartSpec(
            chart_id=f"ols_actual_vs_fitted_{y_col}",
            chart_type="time_series",
            title=f"Observed vs. Fitted: {y_col}",
            subtitle=f"R² = {r2:.3f} | Adjusted R² = {adj_r2:.3f}",
            variables_used=cols,
            original_point_count=n,
            plotted_point_count=n,
            data=[
                {
                    "type": "scatter",
                    "mode": "markers",
                    "name": "Observed vs Fitted",
                    "x": [round(float(v), 4) for v in model.fittedvalues],
                    "y": y.round(4).tolist(),
                }
            ],
            layout={"xaxis": {"title": f"Fitted {y_col}"}, "yaxis": {"title": f"Observed {y_col}"}, "template": "plotly_white"},
        )

        return MethodResult(
            method_id="ols_multiple_regression",
            title="Multivariable OLS Regression (HC3 Robust Standard Errors)",
            parameters_used={"dependent_variable": y_col, "independent_variables": x_cols},
            sample_size_used=n,
            alpha=alpha,
            headline_finding=headline,
            summary_metrics={
                "r_squared": round(r2, 4),
                "adjusted_r_squared": round(adj_r2, 4),
                "f_statistic": round(float(model.fvalue), 4) if model.fvalue is not None else None,
                "f_p_value": round(f_pval, 4),
                "aic": round(float(model.aic), 2),
                "bic": round(float(model.bic), 2),
                "dropped_incomplete_rows": dropped_rows,
                "coerced_non_numeric_by_col": coerced_counts,
            },
            result_table=coef_rows,
            assumption_warnings=warnings,
            interpretation=(
                f"Estimated multivariable OLS with HC3 heteroscedasticity-robust standard errors across n={n} complete observations. "
                f"Overall model fit is R²={r2:.3f} (Adjusted R²={adj_r2:.3f})."
            ),
            chart=chart,
        )

    @classmethod
    def _run_correlation_analysis(cls, df: pd.DataFrame, params: dict[str, Any], alpha: float) -> MethodResult:
        requested_vars = params.get("variables")
        if requested_vars is not None:
            if len(set(requested_vars)) != len(requested_vars):
                raise ValueError("Duplicate variable names are not allowed in correlation 'variables'.")
            unknown = [c for c in requested_vars if c not in df.columns]
            if unknown:
                raise ValueError(f"Correlation variable(s) not found in dataset: {unknown}.")
            valid_vars = list(requested_vars)
        else:
            valid_vars = [str(c) for c in df.columns if pd.api.types.is_numeric_dtype(df[c])]

        if len(valid_vars) < 2:
            raise ValueError("correlation_analysis requires at least 2 valid numeric variables.")

        num_dict: dict[str, pd.Series] = {}
        coerced_counts: dict[str, int] = {}
        for c in valid_vars:
            s_num, _, c_invalid = cls._coerce_numeric_with_audit(df[c], c)
            num_dict[c] = s_num
            if c_invalid > 0:
                coerced_counts[c] = c_invalid

        sub = pd.DataFrame(num_dict)
        warnings: list[str] = []
        if coerced_counts:
            warnings.append(f"Coerced non-numeric values to missing prior to pairwise correlation: {coerced_counts}.")

        pair_rows: list[dict[str, Any]] = []
        for i in range(len(valid_vars)):
            for j in range(i + 1, len(valid_vars)):
                v1, v2 = valid_vars[i], valid_vars[j]
                pair_df = sub[[v1, v2]].dropna()
                n_pair = int(len(pair_df))
                if n_pair < 3:
                    warnings.append(
                        f"Pair ({v1}, {v2}) has insufficient overlapping observations (n={n_pair} < 3); correlation undefined."
                    )
                    pair_rows.append(
                        {
                            "Variable_1": v1,
                            "Variable_2": v2,
                            "n": n_pair,
                            "Pearson_r": None,
                            "Pearson_p": None,
                            "Spearman_rho": None,
                            "Spearman_p": None,
                            "Significant_at_alpha": False,
                        }
                    )
                    continue

                if pair_df[v1].std(ddof=1) <= 1e-12 or pair_df[v2].std(ddof=1) <= 1e-12:
                    warnings.append(
                        f"Pair ({v1}, {v2}) contains a constant variable across overlapping rows (n={n_pair}); correlation undefined."
                    )
                    pair_rows.append(
                        {
                            "Variable_1": v1,
                            "Variable_2": v2,
                            "n": n_pair,
                            "Pearson_r": None,
                            "Pearson_p": None,
                            "Spearman_rho": None,
                            "Spearman_p": None,
                            "Significant_at_alpha": False,
                        }
                    )
                    continue

                r_val, r_p = stats.pearsonr(pair_df[v1], pair_df[v2])
                rho_val, rho_p = stats.spearmanr(pair_df[v1], pair_df[v2])
                pair_rows.append(
                    {
                        "Variable_1": v1,
                        "Variable_2": v2,
                        "n": n_pair,
                        "Pearson_r": round(float(r_val), 4),
                        "Pearson_p": round(float(r_p), 4),
                        "Spearman_rho": round(float(rho_val), 4),
                        "Spearman_p": round(float(rho_p), 4),
                        "Significant_at_alpha": bool(float(r_p) < alpha or float(rho_p) < alpha),
                    }
                )

        defined_pairs = [r for r in pair_rows if r["Pearson_r"] is not None]
        if defined_pairs:
            strongest = max(defined_pairs, key=lambda r: abs(r["Pearson_r"]))
            headline = (
                f"Strongest linear correlation: {strongest['Variable_1']} vs {strongest['Variable_2']} "
                f"(r={strongest['Pearson_r']:+.3f}, p={strongest['Pearson_p']:.4f})."
            )
        else:
            headline = "No defined pairwise correlations (all pairs had zero variance or fewer than 3 overlapping observations)."

        corr_mat = [
            [
                None if pd.isna(v) else round(float(v), 4)
                for v in row
            ]
            for row in sub.corr(method="pearson").to_numpy()
        ]
        chart = PlotlyChartSpec(
            chart_id="inferential_corr_heatmap",
            chart_type="heatmap",
            title="Pairwise Pearson Correlation Heatmap",
            subtitle=f"Variables analyzed: {', '.join(valid_vars)}",
            variables_used=valid_vars,
            original_point_count=len(valid_vars) ** 2,
            plotted_point_count=len(valid_vars) ** 2,
            data=[
                {
                    "type": "heatmap",
                    "z": corr_mat,
                    "x": valid_vars,
                    "y": valid_vars,
                    "zmin": -1.0,
                    "zmax": 1.0,
                    "colorscale": "RdBu",
                    "reversescale": True,
                }
            ],
            layout={"yaxis": {"autorange": "reversed"}, "template": "plotly_white"},
        )

        return MethodResult(
            method_id="correlation_analysis",
            title="Bivariate Correlation Analysis (Pearson r & Spearman rho)",
            parameters_used={"variables": valid_vars},
            sample_size_used=int(len(sub.dropna(how="all"))),
            alpha=alpha,
            headline_finding=headline,
            summary_metrics={
                "pairs_evaluated": len(pair_rows),
                "pairs_defined": len(defined_pairs),
                "coerced_non_numeric_by_col": coerced_counts,
            },
            result_table=pair_rows,
            assumption_warnings=warnings,
            interpretation=(
                f"Evaluated {len(pair_rows)} variable pair(s) ({len(defined_pairs)} defined). "
                "Comparing Pearson r and Spearman rho verifies whether associations are linear or monotonic."
            ),
            chart=chart,
        )

    @classmethod
    def _run_parametric_group_comparison(cls, df: pd.DataFrame, params: dict[str, Any], alpha: float) -> MethodResult:
        g_col = params.get("group_variable")
        y_col = params.get("outcome_variable")
        if not g_col or g_col not in df.columns or not y_col or y_col not in df.columns:
            raise ValueError("group_comparison_parametric requires valid 'group_variable' and 'outcome_variable'.")
        if g_col == y_col:
            raise ValueError("'group_variable' and 'outcome_variable' must be distinct columns.")

        total_rows = int(len(df))
        y_num, _, coerced_y = cls._coerce_numeric_with_audit(df[y_col], y_col)
        sub = pd.DataFrame({g_col: df[g_col], y_col: y_num}).dropna(subset=[g_col, y_col])
        dropped_rows = total_rows - int(len(sub))
        sub[g_col] = sub[g_col].astype(str)

        warnings: list[str] = []
        if coerced_y > 0:
            warnings.append(f"Coerced {coerced_y} non-numeric value(s) in '{y_col}' to missing.")
        if dropped_rows > 0:
            warnings.append(f"Excluded {dropped_rows} row(s) with missing group or outcome values.")

        groups: list[np.ndarray] = []
        group_names: list[str] = []
        excluded_singletons: list[str] = []
        for name, grp_df in sub.groupby(g_col, sort=True):
            if len(grp_df) < 2:
                excluded_singletons.append(str(name))
            else:
                group_names.append(str(name))
                groups.append(grp_df[y_col].to_numpy(dtype=float))

        if excluded_singletons:
            warnings.append(
                f"Excluded {len(excluded_singletons)} singleton group(s) with n < 2: {excluded_singletons}."
            )
        if len(groups) < 2:
            raise ValueError("Parametric group comparison requires at least 2 groups with >= 2 observations each.")

        if all(np.std(g, ddof=1) <= 1e-12 for g in groups):
            raise ValueError(f"Outcome '{y_col}' has zero within-group variance across all groups.")

        _, lev_p = stats.levene(*groups)
        unequal_var = bool(np.isfinite(lev_p) and float(lev_p) < alpha)
        if unequal_var:
            warnings.append(
                f"Levene's test indicates unequal group variances (p={float(lev_p):.4f}); Welch's heteroscedastic test applied."
            )

        group_rows: list[dict[str, Any]] = []
        for name, arr in zip(group_names, groups):
            group_rows.append(
                {
                    "Group": name,
                    "n": int(len(arr)),
                    "Mean": round(float(np.mean(arr)), 4),
                    "SD": round(float(np.std(arr, ddof=1)), 4),
                    "SE": round(float(np.std(arr, ddof=1) / np.sqrt(len(arr))), 4),
                }
            )

        n_analyzed = int(sum(len(g) for g in groups))
        if len(groups) == 2:
            t_stat, p_val = stats.ttest_ind(groups[0], groups[1], equal_var=False)
            pooled_sd = np.sqrt(
                ((len(groups[0]) - 1) * np.var(groups[0], ddof=1) + (len(groups[1]) - 1) * np.var(groups[1], ddof=1))
                / (len(groups[0]) + len(groups[1]) - 2)
            )
            cohen_d = float((np.mean(groups[0]) - np.mean(groups[1])) / pooled_sd) if pooled_sd > 1e-12 else 0.0
            test_name = "Welch's Two-Sample t-Test"
            stat_val = float(t_stat)
            p_float = float(p_val)
            effect_metrics: dict[str, Any] = {"cohens_d": round(cohen_d, 4)}
        else:
            all_y = np.concatenate(groups)
            grand_mean = np.mean(all_y)
            ss_between = sum(len(g) * (np.mean(g) - grand_mean) ** 2 for g in groups)
            ss_total = np.sum((all_y - grand_mean) ** 2)
            eta_sq = float(ss_between / ss_total) if ss_total > 1e-12 else 0.0

            if unequal_var:
                welch_res = anova_oneway(groups, use_var="unequal", welch_correction=True)
                test_name = "Welch's Heteroscedastic One-Way ANOVA"
                stat_val = float(welch_res.statistic)
                p_float = float(welch_res.pvalue)
            else:
                f_stat, p_val = stats.f_oneway(*groups)
                test_name = "One-Way ANOVA"
                stat_val = float(f_stat)
                p_float = float(p_val)
            effect_metrics = {"eta_squared": round(eta_sq, 4)}

        sig_txt = "statistically significant" if p_float < alpha else "no statistically significant"
        headline = f"{test_name} shows {sig_txt} difference in {y_col} across {g_col} (stat={stat_val:.3f}, p={p_float:.4f})."

        chart = PlotlyChartSpec(
            chart_id=f"parametric_group_{y_col}_by_{g_col}",
            chart_type="bar_frequency",
            title=f"Group Means: {y_col} by {g_col}",
            subtitle=f"{test_name}: stat = {stat_val:.3f}, p = {p_float:.4f}",
            variables_used=[g_col, y_col],
            original_point_count=len(group_rows),
            plotted_point_count=len(group_rows),
            data=[
                {
                    "type": "bar",
                    "x": [r["Group"] for r in group_rows],
                    "y": [r["Mean"] for r in group_rows],
                    "error_y": {"type": "data", "array": [r["SE"] for r in group_rows], "visible": True},
                    "name": f"Mean {y_col}",
                }
            ],
            layout={"xaxis": {"title": g_col}, "yaxis": {"title": f"Mean {y_col} (±1 SE)"}, "template": "plotly_white"},
        )

        return MethodResult(
            method_id="group_comparison_parametric",
            title=f"Parametric Group Comparison ({test_name})",
            parameters_used={"group_variable": g_col, "outcome_variable": y_col},
            sample_size_used=n_analyzed,
            alpha=alpha,
            headline_finding=headline,
            summary_metrics={
                "test_used": test_name,
                "test_statistic": round(stat_val, 4),
                "p_value": round(p_float, 4),
                "levene_p_value": round(float(lev_p), 4) if np.isfinite(lev_p) else None,
                "unequal_variance_detected": unequal_var,
                "excluded_singleton_groups": excluded_singletons,
                "dropped_missing_or_invalid_rows": dropped_rows,
                **effect_metrics,
            },
            result_table=group_rows,
            assumption_warnings=warnings,
            interpretation=f"Compared {len(groups)} groups of '{g_col}' on '{y_col}' using {test_name} (p={p_float:.4f}).",
            chart=chart,
        )

    @classmethod
    def _run_nonparametric_group_comparison(cls, df: pd.DataFrame, params: dict[str, Any], alpha: float) -> MethodResult:
        g_col = params.get("group_variable")
        y_col = params.get("outcome_variable")
        if not g_col or g_col not in df.columns or not y_col or y_col not in df.columns:
            raise ValueError("group_comparison_nonparametric requires valid 'group_variable' and 'outcome_variable'.")
        if g_col == y_col:
            raise ValueError("'group_variable' and 'outcome_variable' must be distinct columns.")

        total_rows = int(len(df))
        y_num, _, coerced_y = cls._coerce_numeric_with_audit(df[y_col], y_col)
        sub = pd.DataFrame({g_col: df[g_col], y_col: y_num}).dropna(subset=[g_col, y_col])
        dropped_rows = total_rows - int(len(sub))
        sub[g_col] = sub[g_col].astype(str)

        warnings: list[str] = []
        if coerced_y > 0:
            warnings.append(f"Coerced {coerced_y} non-numeric value(s) in '{y_col}' to missing.")
        if dropped_rows > 0:
            warnings.append(f"Excluded {dropped_rows} row(s) with missing group or outcome values.")

        groups: list[np.ndarray] = []
        group_names: list[str] = []
        excluded_singletons: list[str] = []
        for name, grp_df in sub.groupby(g_col, sort=True):
            if len(grp_df) < 2:
                excluded_singletons.append(str(name))
            else:
                group_names.append(str(name))
                groups.append(grp_df[y_col].to_numpy(dtype=float))

        if excluded_singletons:
            warnings.append(
                f"Excluded {len(excluded_singletons)} singleton group(s) with n < 2: {excluded_singletons}."
            )
        if len(groups) < 2:
            raise ValueError("Non-parametric group comparison requires at least 2 groups with >= 2 observations each.")

        all_vals = np.concatenate(groups)
        if np.ptp(all_vals) <= 1e-12:
            raise ValueError(f"Outcome '{y_col}' is constant across all compared groups; rank test undefined.")

        group_rows: list[dict[str, Any]] = []
        box_traces: list[dict[str, Any]] = []
        for name, arr in zip(group_names, groups):
            q25, med, q75 = np.percentile(arr, [25, 50, 75])
            group_rows.append(
                {
                    "Group": name,
                    "n": int(len(arr)),
                    "Median": round(float(med), 4),
                    "Q25": round(float(q25), 4),
                    "Q75": round(float(q75), 4),
                    "IQR": round(float(q75 - q25), 4),
                }
            )
            box_traces.append({"type": "box", "name": name, "y": arr.round(4).tolist()})

        n_analyzed = int(len(all_vals))
        if len(groups) == 2:
            stat_val, p_val = stats.mannwhitneyu(groups[0], groups[1], alternative="two-sided")
            test_name = "Mann-Whitney U Test"
        else:
            stat_val, p_val = stats.kruskal(*groups)
            test_name = "Kruskal-Wallis H Test"

        stat_float = float(stat_val)
        p_float = float(p_val)
        sig_txt = "statistically significant" if p_float < alpha else "no statistically significant"
        headline = f"{test_name} shows {sig_txt} rank-distribution difference in {y_col} across {g_col} (stat={stat_float:.3f}, p={p_float:.4f})."

        chart = PlotlyChartSpec(
            chart_id=f"nonparam_box_{y_col}_by_{g_col}",
            chart_type="box",
            title=f"Distribution by Group: {y_col} across {g_col}",
            subtitle=f"{test_name}: stat = {stat_float:.3f}, p = {p_float:.4f}",
            variables_used=[g_col, y_col],
            original_point_count=n_analyzed,
            plotted_point_count=n_analyzed,
            data=box_traces,
            layout={"xaxis": {"title": g_col}, "yaxis": {"title": y_col}, "template": "plotly_white"},
        )

        return MethodResult(
            method_id="group_comparison_nonparametric",
            title=f"Non-Parametric Group Comparison ({test_name})",
            parameters_used={"group_variable": g_col, "outcome_variable": y_col},
            sample_size_used=n_analyzed,
            alpha=alpha,
            headline_finding=headline,
            summary_metrics={
                "test_used": test_name,
                "test_statistic": round(stat_float, 4),
                "p_value": round(p_float, 4),
                "excluded_singleton_groups": excluded_singletons,
                "dropped_missing_or_invalid_rows": dropped_rows,
            },
            result_table=group_rows,
            assumption_warnings=warnings,
            interpretation=f"Evaluated rank distributions across {len(groups)} groups using {test_name} (p={p_float:.4f}).",
            chart=chart,
        )

    @staticmethod
    def _run_categorical_association(df: pd.DataFrame, params: dict[str, Any], alpha: float) -> MethodResult:
        r_col = params.get("row_variable")
        c_col = params.get("col_variable")
        if not r_col or r_col not in df.columns or not c_col or c_col not in df.columns:
            raise ValueError("categorical_association requires valid 'row_variable' and 'col_variable'.")
        if r_col == c_col:
            raise ValueError("'row_variable' and 'col_variable' must be distinct categorical columns.")

        total_rows = int(len(df))
        sub = df[[r_col, c_col]].dropna()
        dropped_rows = total_rows - int(len(sub))
        if sub.empty:
            raise ValueError("No complete pairs remain after dropping missing values in categorical variables.")

        ct = pd.crosstab(sub[r_col].astype(str), sub[c_col].astype(str))
        if ct.shape[0] < 2 or ct.shape[1] < 2:
            raise ValueError(
                f"Chi-square test requires at least 2 distinct categories in both variables (got {ct.shape[0]} x {ct.shape[1]})."
            )

        chi2, p_val, dof, expected = stats.chi2_contingency(ct.to_numpy())
        n_total = int(ct.to_numpy().sum())
        min_dim = min(ct.shape[0] - 1, ct.shape[1] - 1)
        cramers_v = float(np.sqrt(chi2 / (n_total * max(1, min_dim))))

        warnings: list[str] = []
        if dropped_rows > 0:
            warnings.append(f"Excluded {dropped_rows} row(s) with missing category labels.")
        low_exp_pct = float((expected < 5).mean() * 100.0)
        if low_exp_pct > 20.0:
            warnings.append(
                f"{low_exp_pct:.1f}% of contingency cells have expected count < 5; asymptotic Chi-square p-value may be approximate."
            )

        table_rows: list[dict[str, Any]] = []
        for r_label, row_s in ct.iterrows():
            rec: dict[str, Any] = {r_col: str(r_label)}
            for c_label in ct.columns:
                rec[str(c_label)] = int(row_s[c_label])
            table_rows.append(rec)

        sig_txt = "statistically significant" if float(p_val) < alpha else "no statistically significant"
        headline = (
            f"Chi-square test shows {sig_txt} association between {r_col} and {c_col} "
            f"(χ²={float(chi2):.3f}, df={int(dof)}, p={float(p_val):.4f}, Cramér's V={cramers_v:.3f})."
        )

        return MethodResult(
            method_id="categorical_association",
            title="Categorical Independence Test (Pearson Chi-Square & Cramér's V)",
            parameters_used={"row_variable": r_col, "col_variable": c_col},
            sample_size_used=n_total,
            alpha=alpha,
            headline_finding=headline,
            summary_metrics={
                "chi2_statistic": round(float(chi2), 4),
                "degrees_of_freedom": int(dof),
                "p_value": round(float(p_val), 4),
                "cramers_v": round(cramers_v, 4),
                "dropped_missing_rows": dropped_rows,
            },
            result_table=table_rows,
            assumption_warnings=warnings,
            interpretation=(
                f"Evaluated independence across {ct.shape[0]} × {ct.shape[1]} contingency table (n={n_total}). "
                f"Cramér's V={cramers_v:.3f} quantifies association magnitude."
            ),
            chart=None,
        )