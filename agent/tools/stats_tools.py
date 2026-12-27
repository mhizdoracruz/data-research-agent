"""
DATA RESEARCH AND ANALYSIS AGENT
Econometric & Time-Series Statistical Analysis Engine (agent/tools/stats_tools.py)

Implements full econometric rigor without external black-box dependencies:
1. True calendar-elapsed time coordinates (eliminating equal-spacing distortion from gaps).
2. Calendar-exact Year-over-Year (YoY) timestamp matching (immune to missing-row shifts).
3. Formal OLS residual diagnostics:
   - Durbin-Watson (DW) & Lag-1 residual autocorrelation test
   - Breusch-Pagan Lagrange Multiplier test for heteroscedasticity
   - Jarque-Bera test for residual normality
4. Stationarity diagnostics (ADF-style unit-root t-ratio & first-difference variance check).
5. Seasonality diagnostics (calendar month/quarter ANOVA F-test).
6. Structural-break diagnostics (supremum Chow F-test across interior candidate breakpoints).
7. Spurious-correlation protection: raw AND detrended Pearson r with Fisher-z 95% CIs.
8. Panel-data entity-level statistics & dispersion (preserving cross-entity variation).
9. Granular per-variable, per-test DiagnosticWarning records.
"""

import math
import re
from pathlib import Path
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, Field
from scipy import stats

from agent.tools.data_quality import DataQualityReport

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
TABLES_OUTPUT_DIR = PROJECT_ROOT / "outputs" / "tables"

DEFAULT_MIN_INFERENCE_N = 12


# ============================================================
# 1. GRANULAR ECONOMETRIC SCHEMAS
# ============================================================

class DiagnosticWarning(BaseModel):
    """Granular, test-specific warning tied to an exact variable and econometric test."""

    variable: str
    test_name: str
    severity: Literal["info", "caution", "critical"]
    statistic_value: float | None = None
    p_value: float | None = None
    message: str


class VariableSummary(BaseModel):
    """Descriptive statistics and temporal extremes for a numeric variable."""

    variable: str
    unit: str = "numeric"
    valid_observations: int
    mean: float
    std_dev: float
    median: float
    iqr: float
    min_value: float
    min_timestamp: str
    max_value: float
    max_timestamp: str


class OLSAssumptionDiagnostics(BaseModel):
    """Formal residual diagnostics verifying whether classical OLS p-values are trustworthy."""

    durbin_watson: float
    lag1_residual_autocorr: float
    autocorr_p_value: float
    autocorrelation_detected: bool

    breusch_pagan_lm: float
    breusch_pagan_p_value: float
    heteroscedasticity_detected: bool

    jarque_bera_stat: float
    jarque_bera_p_value: float
    non_normality_detected: bool

    all_assumptions_passed: bool
    summary_verdict: str


class StationarityDiagnostic(BaseModel):
    """Unit-root / stationarity assessment for a time series."""

    adf_tau_statistic: float | None = None
    approx_critical_5pct: float = -3.50
    level_to_diff_std_ratio: float | None = None
    status: Literal[
        "stationary",
        "trend_stationary",
        "nonstationary_unit_root_suspected",
        "insufficient_sample",
    ]
    note: str


class SeasonalityDiagnostic(BaseModel):
    """Calendar-cycle seasonality assessment (monthly or quarterly ANOVA F-test)."""

    applicable: bool
    f_statistic: float | None = None
    p_value: float | None = None
    seasonality_detected: bool = False
    peak_period_label: str | None = None
    trough_period_label: str | None = None
    note: str


class StructuralBreakDiagnostic(BaseModel):
    """Supremum Chow F-test diagnostic for regime change in level or linear trend."""

    tested: bool
    candidate_break_timestamp: str | None = None
    chow_f_statistic: float | None = None
    p_value: float | None = None
    break_detected: bool = False
    note: str


class EntityPanelSummary(BaseModel):
    """Entity-level summary preserving cross-sectional variation in panel datasets."""

    entity_column: str
    entity_value: str
    observations: int
    mean: float
    std_dev: float
    start_value: float
    end_value: float
    net_change: float
    ols_slope_per_unit_time: float


class TimeSeriesTrend(BaseModel):
    """Calendar-elapsed OLS trend, rate change, YoY lookup, and full econometric diagnostics."""

    variable: str
    unit: str = "numeric"
    net_change_unit: str = "units"
    slope_unit: str = "units_per_period"
    time_coordinate_basis: str = "calendar_elapsed_periods"
    model_specification: Literal["in_sample_ols_linear_fit"] = "in_sample_ols_linear_fit"
    is_forecast: bool = False

    aggregation_basis: Literal["single_series", "panel_period_mean"] = "single_series"
    periods_analyzed: int
    missing_interior_periods: int = 0
    degrees_of_freedom: int
    inference_reliable: bool

    start_timestamp: str
    start_value: float
    end_timestamp: str
    end_value: float
    net_change: float
    relative_pct_change: float | None = None

    mean_period_diff: float
    latest_period_diff: float | None = None

    yoy_status: Literal[
        "computed_exact_calendar_lag",
        "unavailable_missing_exact_prior_year_date",
        "unavailable_insufficient_history",
        "not_applicable_granularity",
    ]
    latest_yoy_diff: float | None = None
    yoy_reference_timestamp: str | None = None
    yoy_note: str

    ols_slope_per_period: float
    ols_std_error: float
    r_squared: float
    p_value: float
    ols_inference_valid: bool
    trend_direction: Literal[
        "upward",
        "downward",
        "flat_or_not_significant",
        "inconclusive_small_sample",
        "caution_assumption_violation",
    ]

    ols_diagnostics: OLSAssumptionDiagnostics
    stationarity: StationarityDiagnostic
    seasonality: SeasonalityDiagnostic
    structural_break: StructuralBreakDiagnostic


class CorrelationPair(BaseModel):
    """Raw and detrended pairwise Pearson correlations with Fisher-z 95% confidence intervals."""

    variable_x: str
    variable_y: str
    overlapping_n: int
    degrees_of_freedom: int
    inference_reliable: bool

    raw_pearson_r: float
    raw_ci_95_lower: float | None = None
    raw_ci_95_upper: float | None = None
    raw_p_value: float
    raw_strength_label: str

    detrended_pearson_r: float | None = None
    detrended_ci_95_lower: float | None = None
    detrended_ci_95_upper: float | None = None
    detrended_p_value: float | None = None
    detrended_strength_label: str | None = None

    spurious_trend_risk: bool = False
    interpretation_note: str


class StatisticalAnalysisReport(BaseModel):
    """Complete econometric output artifact passed to visualization and reporting."""

    source_cleaned_file: str
    stats_json_path: str
    granularity: str
    alpha_level: float = 0.05
    min_inference_sample_size: int = DEFAULT_MIN_INFERENCE_N
    is_panel_data: bool = False
    entity_count: int = 1
    entity_column: str | None = None
    start_date: str
    end_date: str
    total_rows: int
    unique_periods: int
    analyzed_variables: list[str]
    descriptive_summaries: list[VariableSummary]
    trend_analyses: list[TimeSeriesTrend]
    correlations: list[CorrelationPair] = Field(default_factory=list)
    panel_entity_summaries: dict[str, list[EntityPanelSummary]] = Field(default_factory=dict)
    granular_warnings: list[DiagnosticWarning] = Field(default_factory=list)
    analytical_notes: list[str] = Field(default_factory=list)


# ============================================================
# 2. ECONOMETRIC & STATISTICAL ANALYZER ENGINE
# ============================================================

class StatisticalAnalyzer:
    """Executes calendar-aware, assumption-checked econometric analysis."""

    def __init__(
        self,
        tables_dir: Path = TABLES_OUTPUT_DIR,
        alpha: float = 0.05,
        min_inference_n: int = DEFAULT_MIN_INFERENCE_N,
    ):
        self.tables_dir = Path(tables_dir)
        self.tables_dir.mkdir(parents=True, exist_ok=True)
        self.alpha = alpha
        self.min_inference_n = min_inference_n

    # --------------------------------------------------------
    # Calendar & Unit Helpers
    # --------------------------------------------------------

    @staticmethod
    def _calendar_elapsed_units(dt_series: pd.Series, granularity: str) -> tuple[np.ndarray, int]:
        """
        Convert ISO timestamps into true elapsed calendar units from t_0 so missing
        months/quarters/years are spaced accurately in OLS regressions.
        Returns (elapsed_array, interior_missing_periods_count).
        """
        dt = pd.to_datetime(dt_series)
        t0 = dt.iloc[0]

        if granularity == "yearly":
            elapsed = (dt.dt.year - t0.year).to_numpy(dtype=float)
        elif granularity == "quarterly":
            q0 = t0.year * 4 + (t0.quarter - 1)
            q = dt.dt.year * 4 + (dt.dt.quarter - 1)
            elapsed = (q - q0).to_numpy(dtype=float)
        elif granularity == "monthly":
            m0 = t0.year * 12 + (t0.month - 1)
            m = dt.dt.year * 12 + (dt.dt.month - 1)
            elapsed = (m - m0).to_numpy(dtype=float)
        else:
            elapsed = ((dt - t0).dt.total_seconds() / 86400.0).to_numpy(dtype=float)

        if len(elapsed) >= 2:
            step_diffs = np.diff(elapsed)
            missing_interior = int(np.sum(np.maximum(0, np.round(step_diffs) - 1)))
        else:
            missing_interior = 0

        return elapsed, missing_interior

    @staticmethod
    def _exact_yoy_lookup(
        ts_series: pd.Series,
        val_series: pd.Series,
        granularity: str,
        unit_short: str,
    ) -> tuple[
        Literal[
            "computed_exact_calendar_lag",
            "unavailable_missing_exact_prior_year_date",
            "unavailable_insufficient_history",
            "not_applicable_granularity",
        ],
        float | None,
        str | None,
        str,
    ]:
        """Compute Year-over-Year difference using exact calendar date lookup (never row position)."""
        if granularity not in ("yearly", "quarterly", "monthly"):
            return (
                "not_applicable_granularity",
                None,
                None,
                f"Year-over-Year comparison is not defined for '{granularity}' frequency.",
            )

        dt = pd.to_datetime(ts_series)
        latest_dt = dt.iloc[-1]
        earliest_dt = dt.iloc[0]
        target_prior_dt = latest_dt - pd.DateOffset(years=1)

        if earliest_dt > target_prior_dt:
            return (
                "unavailable_insufficient_history",
                None,
                None,
                f"Unavailable: series begins on {earliest_dt.strftime('%Y-%m-%d')}, which is less than "
                f"1 full year before the latest observation ({latest_dt.strftime('%Y-%m-%d')}).",
            )

        # Match exact year-month (or year for annual)
        if granularity == "yearly":
            matches = dt.dt.year == target_prior_dt.year
        else:
            matches = (dt.dt.year == target_prior_dt.year) & (dt.dt.month == target_prior_dt.month)

        if not matches.any():
            return (
                "unavailable_missing_exact_prior_year_date",
                None,
                target_prior_dt.strftime("%Y-%m-%d"),
                f"Unavailable: observation for exact 12-month prior period ({target_prior_dt.strftime('%Y-%m')}) "
                "is missing from the dataset; row-shift lag avoided to prevent distortion.",
            )

        prior_idx = int(np.where(matches)[0][-1])
        prior_ts = str(ts_series.iloc[prior_idx])
        prior_val = float(val_series.iloc[prior_idx])
        latest_val = float(val_series.iloc[-1])
        yoy_diff = round(latest_val - prior_val, 4)

        return (
            "computed_exact_calendar_lag",
            yoy_diff,
            prior_ts,
            f"Exact 12-month calendar change from {prior_ts} ({prior_val:,.4f}) to "
            f"{ts_series.iloc[-1]} ({latest_val:,.4f}): {yoy_diff:+,.4f} {unit_short}.",
        )

    @staticmethod
    def _classify_correlation(r: float) -> str:
        abs_r = abs(r)
        direction = "positive" if r >= 0 else "negative"
        if abs_r >= 0.8:
            return f"very strong {direction}"
        if abs_r >= 0.6:
            return f"strong {direction}"
        if abs_r >= 0.4:
            return f"moderate {direction}"
        if abs_r >= 0.2:
            return f"weak {direction}"
        return "negligible"

    @staticmethod
    def _fisher_z_ci(r: float, n: int, alpha: float = 0.05) -> tuple[float | None, float | None]:
        """Compute exact Fisher-z 95% confidence interval for Pearson r."""
        if n <= 3 or abs(r) >= 0.999999:
            return None, None
        z = math.atanh(r)
        se = 1.0 / math.sqrt(n - 3)
        z_crit = float(stats.norm.ppf(1.0 - alpha / 2.0))
        low = round(math.tanh(z - z_crit * se), 4)
        high = round(math.tanh(z + z_crit * se), 4)
        return low, high

    @staticmethod
    def _format_units(unit: str, granularity: str) -> tuple[str, str]:
        period_noun = {
            "yearly": "year",
            "quarterly": "quarter",
            "monthly": "month",
            "daily": "day",
        }.get(granularity, "period")

        if unit == "percentage":
            return "percentage_points (pp)", f"percentage_points_per_{period_noun}"
        if unit.startswith("currency_"):
            ccy = unit.split("_", 1)[1]
            return ccy, f"{ccy}_per_{period_noun}"
        if unit == "index":
            return "index_points", f"index_points_per_{period_noun}"
        return "units", f"units_per_{period_noun}"

    # --------------------------------------------------------
    # Econometric Diagnostic Tests
    # --------------------------------------------------------

    def _diagnose_ols_residuals(
        self,
        x: np.ndarray,
        y: np.ndarray,
        residuals: np.ndarray,
    ) -> OLSAssumptionDiagnostics:
        """
        Run Durbin-Watson (autocorrelation), Breusch-Pagan (heteroscedasticity),
        and Jarque-Bera (normality) diagnostics on OLS residuals.
        """
        n = len(residuals)
        rss = float(np.sum(residuals ** 2))

        # 1. Durbin-Watson & Lag-1 Residual Autocorrelation
        if n >= 3 and rss > 1e-12:
            dw = float(np.sum(np.diff(residuals) ** 2) / rss)
            r1_stat, r1_p = stats.pearsonr(residuals[:-1], residuals[1:])
            r1 = float(r1_stat)
            r1_pval = float(r1_p)
        else:
            dw, r1, r1_pval = 2.0, 0.0, 1.0

        autocorr_flag = bool((n >= 5 and (dw < 1.35 or dw > 2.65)) or (n >= 6 and r1_pval < self.alpha))

        # 2. Breusch-Pagan LM Test (regress e_t^2 on [1, x_t])
        if n >= 5 and rss > 1e-12:
            sigma2 = rss / n
            g = (residuals ** 2) / sigma2
            X_bp = np.column_stack([np.ones(n), x])
            beta_bp, _, _, _ = np.linalg.lstsq(X_bp, g, rcond=None)
            g_hat = X_bp @ beta_bp
            bp_lm = float(0.5 * np.sum((g_hat - np.mean(g)) ** 2))
            bp_pval = float(1.0 - stats.chi2.cdf(max(0.0, bp_lm), df=1))
        else:
            bp_lm, bp_pval = 0.0, 1.0

        hetero_flag = bool(n >= 5 and bp_pval < self.alpha)

        # 3. Jarque-Bera Normality Test
        if n >= 4 and rss > 1e-12:
            jb_res = stats.jarque_bera(residuals)
            jb_stat = float(jb_res.statistic)
            jb_pval = float(jb_res.pvalue)
        else:
            jb_stat, jb_pval = 0.0, 1.0

        non_norm_flag = bool(n >= 5 and jb_pval < self.alpha)

        all_ok = not (autocorr_flag or hetero_flag or non_norm_flag)
        issues = []
        if autocorr_flag:
            issues.append(f"serial autocorrelation (DW={dw:.2f}, r1={r1:.2f})")
        if hetero_flag:
            issues.append(f"heteroscedasticity (BP p={bp_pval:.4f})")
        if non_norm_flag:
            issues.append(f"non-normal residuals (JB p={jb_pval:.4f})")

        verdict = (
            "Classical OLS residual assumptions satisfied."
            if all_ok
            else "OLS standard errors compromised by " + ", ".join(issues) + "."
        )

        return OLSAssumptionDiagnostics(
            durbin_watson=round(dw, 4),
            lag1_residual_autocorr=round(r1, 4),
            autocorr_p_value=round(r1_pval, 6),
            autocorrelation_detected=autocorr_flag,
            breusch_pagan_lm=round(bp_lm, 4),
            breusch_pagan_p_value=round(bp_pval, 6),
            heteroscedasticity_detected=hetero_flag,
            jarque_bera_stat=round(jb_stat, 4),
            jarque_bera_p_value=round(jb_pval, 6),
            non_normality_detected=non_norm_flag,
            all_assumptions_passed=all_ok,
            summary_verdict=verdict,
        )

    @staticmethod
    def _diagnose_stationarity(y: np.ndarray) -> StationarityDiagnostic:
        """
        Perform an ADF-style unit-root regression:
        Delta y_t = alpha + gamma * y_{t-1} + delta * t + e_t
        Compare t-stat on gamma against MacKinnon 5% critical value (~ -3.50 with trend).
        """
        n = len(y)
        if n < 8:
            return StationarityDiagnostic(
                status="insufficient_sample",
                note=f"Stationarity test requires >= 8 periods (available n={n}); treat levels as potentially non-stationary.",
            )

        dy = np.diff(y)
        y_lag = y[:-1]
        t_idx = np.arange(1, n, dtype=float)
        X = np.column_stack([np.ones(len(dy)), y_lag, t_idx])

        try:
            beta, _, _, _ = np.linalg.lstsq(X, dy, rcond=None)
            resid = dy - X @ beta
            dof = len(dy) - 3
            if dof <= 1:
                raise ValueError("Insufficient degrees of freedom")
            s2 = float(np.sum(resid ** 2) / dof)
            cov_beta = s2 * np.linalg.inv(X.T @ X)
            se_gamma = math.sqrt(max(1e-15, float(cov_beta[1, 1])))
            tau_gamma = float(beta[1] / se_gamma)

            std_level = float(np.std(y, ddof=1))
            std_diff = float(np.std(dy, ddof=1))
            ratio = round(std_level / std_diff, 4) if std_diff > 1e-12 else None

            crit_5pct = -3.50
            if tau_gamma < crit_5pct:
                # Check if trend term delta is significant
                se_delta = math.sqrt(max(1e-15, float(cov_beta[2, 2])))
                t_delta = abs(float(beta[2] / se_delta))
                if t_delta > 2.0:
                    return StationarityDiagnostic(
                        adf_tau_statistic=round(tau_gamma, 4),
                        approx_critical_5pct=crit_5pct,
                        level_to_diff_std_ratio=ratio,
                        status="trend_stationary",
                        note=f"Rejects unit root around deterministic trend (ADF tau={tau_gamma:.2f} < {crit_5pct}).",
                    )
                return StationarityDiagnostic(
                    adf_tau_statistic=round(tau_gamma, 4),
                    approx_critical_5pct=crit_5pct,
                    level_to_diff_std_ratio=ratio,
                    status="stationary",
                    note=f"Rejects unit root (ADF tau={tau_gamma:.2f} < {crit_5pct}); series is level-stationary.",
                )

            return StationarityDiagnostic(
                adf_tau_statistic=round(tau_gamma, 4),
                approx_critical_5pct=crit_5pct,
                level_to_diff_std_ratio=ratio,
                status="nonstationary_unit_root_suspected",
                note=(
                    f"Cannot reject unit root (ADF tau={tau_gamma:.2f} >= {crit_5pct}); "
                    "series exhibits stochastic trend / non-stationarity (spurious regression risk)."
                ),
            )
        except Exception as exc:
            return StationarityDiagnostic(
                status="insufficient_sample",
                note=f"Unit-root test inconclusive ({exc}); treat series cautiously for non-stationarity.",
            )

    def _diagnose_seasonality(
        self,
        ts_series: pd.Series,
        val_series: pd.Series,
        granularity: str,
    ) -> SeasonalityDiagnostic:
        """One-way ANOVA F-test across calendar months or quarters."""
        if granularity not in ("monthly", "quarterly"):
            return SeasonalityDiagnostic(
                applicable=False,
                note=f"Calendar seasonality ANOVA applies to monthly/quarterly data (current: '{granularity}').",
            )

        dt = pd.to_datetime(ts_series)
        if granularity == "monthly":
            period_codes = dt.dt.month
            period_names = {
                1: "Jan", 2: "Feb", 3: "Mar", 4: "Apr", 5: "May", 6: "Jun",
                7: "Jul", 8: "Aug", 9: "Sep", 10: "Oct", 11: "Nov", 12: "Dec",
            }
            min_obs = 16
        else:
            period_codes = dt.dt.quarter
            period_names = {1: "Q1", 2: "Q2", 3: "Q3", 4: "Q4"}
            min_obs = 8

        if len(val_series) < min_obs:
            return SeasonalityDiagnostic(
                applicable=True,
                note=f"Insufficient seasonal cycles for ANOVA test (n={len(val_series)} < {min_obs} required).",
            )

        grouped = [
            grp.to_numpy(dtype=float)
            for _, grp in val_series.groupby(period_codes)
            if len(grp) >= 2
        ]
        if len(grouped) < 2:
            return SeasonalityDiagnostic(
                applicable=True,
                note="Fewer than 2 repeated calendar seasons available for seasonality F-test.",
            )

        f_stat, p_val = stats.f_oneway(*grouped)
        period_means = val_series.groupby(period_codes).mean()
        peak_code = int(period_means.idxmax())
        trough_code = int(period_means.idxmin())
        detected = bool(not np.isnan(p_val) and p_val < self.alpha)

        note = (
            f"Significant calendar seasonality detected (ANOVA F={f_stat:.2f}, p={p_val:.4f}; "
            f"peak={period_names.get(peak_code)}, trough={period_names.get(trough_code)})."
            if detected
            else f"No statistically significant deterministic seasonality (ANOVA F={f_stat:.2f}, p={p_val:.4f})."
        )

        return SeasonalityDiagnostic(
            applicable=True,
            f_statistic=round(float(f_stat), 4),
            p_value=round(float(p_val), 6),
            seasonality_detected=detected,
            peak_period_label=period_names.get(peak_code),
            trough_period_label=period_names.get(trough_code),
            note=note,
        )

    def _diagnose_structural_break(
        self,
        ts_series: pd.Series,
        x: np.ndarray,
        y: np.ndarray,
    ) -> StructuralBreakDiagnostic:
        """
        Supremum Chow F-test across interior candidate split points [25% .. 75%]
        testing whether intercept + slope shift significantly across regimes.
        """
        n = len(y)
        if n < 10:
            return StructuralBreakDiagnostic(
                tested=False,
                note=f"Chow structural-break test requires >= 10 observations (available n={n}).",
            )

        X_full = np.column_stack([np.ones(n), x])
        beta_full, _, _, _ = np.linalg.lstsq(X_full, y, rcond=None)
        rss_pooled = float(np.sum((y - X_full @ beta_full) ** 2))

        start_idx = max(3, int(0.25 * n))
        end_idx = min(n - 3, int(0.75 * n))
        if end_idx <= start_idx:
            return StructuralBreakDiagnostic(
                tested=False,
                note="Insufficient interior split points for Chow structural-break test.",
            )

        best_f = -1.0
        best_idx = start_idx
        k = 2  # intercept + slope

        for split in range(start_idx, end_idx + 1):
            X1, y1 = X_full[:split], y[:split]
            X2, y2 = X_full[split:], y[split:]
            b1, _, _, _ = np.linalg.lstsq(X1, y1, rcond=None)
            b2, _, _, _ = np.linalg.lstsq(X2, y2, rcond=None)
            rss1 = float(np.sum((y1 - X1 @ b1) ** 2))
            rss2 = float(np.sum((y2 - X2 @ b2) ** 2))
            rss_split = rss1 + rss2
            denom_df = n - 2 * k
            if rss_split > 1e-12 and denom_df > 0:
                f_val = ((rss_pooled - rss_split) / k) / (rss_split / denom_df)
                if f_val > best_f:
                    best_f = f_val
                    best_idx = split

        if best_f < 0:
            return StructuralBreakDiagnostic(
                tested=False,
                note="Structural-break test could not be computed due to zero residual variance.",
            )

        p_val = float(1.0 - stats.f.cdf(best_f, dfn=k, dfd=n - 2 * k))
        break_ts = str(ts_series.iloc[best_idx])
        detected = bool(p_val < self.alpha)

        note = (
            f"Structural regime break detected around {break_ts} (Chow F={best_f:.2f}, p={p_val:.4f}); "
            "a single linear trend across the full window masks regime shifts."
            if detected
            else f"No statistically significant structural break detected (max Chow F={best_f:.2f} at {break_ts}, p={p_val:.4f})."
        )

        return StructuralBreakDiagnostic(
            tested=True,
            candidate_break_timestamp=break_ts,
            chow_f_statistic=round(best_f, 4),
            p_value=round(p_val, 6),
            break_detected=detected,
            note=note,
        )

    # --------------------------------------------------------
    # Main Execution Entrypoint
    # --------------------------------------------------------

    def analyze(self, quality_report: DataQualityReport) -> StatisticalAnalysisReport:
        """Run full econometric analysis with calendar spacing, diagnostics, and panel preservation."""
        if not quality_report.passed or not quality_report.cleaned_file_path:
            raise ValueError(
                f"Cannot analyze unverified dataset: {quality_report.rejection_reason}"
            )

        clean_path = Path(quality_report.cleaned_file_path)
        if not clean_path.is_absolute():
            clean_path = PROJECT_ROOT / clean_path
        if not clean_path.is_file():
            raise FileNotFoundError(f"Cleaned dataset not found: {clean_path}")

        df = pd.read_csv(clean_path)
        if "timestamp_iso" not in df.columns:
            raise ValueError("Cleaned dataset is missing required 'timestamp_iso' column.")

        df = df.sort_values("timestamp_iso", ascending=True).reset_index(drop=True)
        notes: list[str] = []
        granular_warnings: list[DiagnosticWarning] = []

        unit_map = {c.column_name: c.detected_unit for c in quality_report.column_audits}
        candidate_vars = (
            quality_report.usable_numeric_variables
            if quality_report.usable_numeric_variables
            else quality_report.numeric_variables
        )

        granularity = quality_report.verified_granularity
        entity_col = quality_report.entity_columns[0] if quality_report.entity_columns else None
        panel_entity_summaries: dict[str, list[EntityPanelSummary]] = {}

        if quality_report.is_panel_data:
            agg_basis: Literal["single_series", "panel_period_mean"] = "panel_period_mean"
            trend_df = (
                df.groupby("timestamp_iso", as_index=False)[candidate_vars]
                .mean(numeric_only=True)
                .sort_values("timestamp_iso")
                .reset_index(drop=True)
            )
            notes.append(
                f"Panel dataset ({quality_report.entity_count} entities via '{entity_col}'): "
                "aggregate trajectory uses cross-entity period means, while entity-level variation "
                "is preserved separately in `panel_entity_summaries`."
            )
        else:
            agg_basis = "single_series"
            trend_df = df

        analyzed_vars: list[str] = []
        summaries: list[VariableSummary] = []
        trends: list[TimeSeriesTrend] = []

        for var in candidate_vars:
            if var not in df.columns:
                continue

            sub_all = df[["timestamp_iso", var]].dropna().reset_index(drop=True)
            sub_trend = trend_df[["timestamp_iso", var]].dropna().reset_index(drop=True)

            if len(sub_trend) < 3:
                notes.append(f"Skipped '{var}': fewer than 3 unique time periods (n={len(sub_trend)}).")
                continue

            analyzed_vars.append(var)
            unit = unit_map.get(var, "numeric")
            net_unit, slope_unit = self._format_units(unit, granularity)
            unit_short = "pp" if unit == "percentage" else net_unit

            # 1. Descriptive Statistics
            vals_all = sub_all[var].astype(float)
            ts_all = sub_all["timestamp_iso"].astype(str)
            q25, q75 = np.percentile(vals_all, [25, 75])
            min_idx = int(vals_all.idxmin())
            max_idx = int(vals_all.idxmax())

            summaries.append(
                VariableSummary(
                    variable=var,
                    unit=unit,
                    valid_observations=int(len(vals_all)),
                    mean=round(float(vals_all.mean()), 4),
                    std_dev=round(float(vals_all.std(ddof=1)), 4),
                    median=round(float(vals_all.median()), 4),
                    iqr=round(float(q75 - q25), 4),
                    min_value=round(float(vals_all.iloc[min_idx]), 4),
                    min_timestamp=ts_all.iloc[min_idx],
                    max_value=round(float(vals_all.iloc[max_idx]), 4),
                    max_timestamp=ts_all.iloc[max_idx],
                )
            )

            # Preserve Entity-Level Panel Variation
            if quality_report.is_panel_data and entity_col and entity_col in df.columns:
                ent_list: list[EntityPanelSummary] = []
                for ent_val, ent_grp in df.groupby(entity_col):
                    ent_sub = ent_grp[["timestamp_iso", var]].dropna().sort_values("timestamp_iso")
                    if len(ent_sub) < 2:
                        continue
                    e_vals = ent_sub[var].astype(float).to_numpy()
                    e_x, _ = self._calendar_elapsed_units(ent_sub["timestamp_iso"], granularity)
                    if len(e_x) >= 2 and np.std(e_x) > 0:
                        e_slope = float(stats.linregress(e_x, e_vals).slope)
                    else:
                        e_slope = 0.0
                    ent_list.append(
                        EntityPanelSummary(
                            entity_column=entity_col,
                            entity_value=str(ent_val),
                            observations=int(len(e_vals)),
                            mean=round(float(np.mean(e_vals)), 4),
                            std_dev=round(float(np.std(e_vals, ddof=1)), 4) if len(e_vals) > 1 else 0.0,
                            start_value=round(float(e_vals[0]), 4),
                            end_value=round(float(e_vals[-1]), 4),
                            net_change=round(float(e_vals[-1] - e_vals[0]), 4),
                            ols_slope_per_unit_time=round(e_slope, 4),
                        )
                    )
                panel_entity_summaries[var] = ent_list

            # 2. True Calendar-Elapsed OLS Regression & Diagnostics
            vals_t = sub_trend[var].astype(float)
            ts_t = sub_trend["timestamp_iso"].astype(str)
            n_t = len(vals_t)
            df_resid = max(0, n_t - 2)
            reliable = n_t >= self.min_inference_n

            x_cal, missing_interior = self._calendar_elapsed_units(ts_t, granularity)
            y_arr = vals_t.to_numpy(dtype=float)

            if missing_interior > 0:
                granular_warnings.append(
                    DiagnosticWarning(
                        variable=var,
                        test_name="calendar_spacing_check",
                        severity="caution",
                        statistic_value=float(missing_interior),
                        message=(
                            f"[{var}] {missing_interior} interior {granularity} period(s) missing; "
                            "OLS slope estimated using true calendar-elapsed time coordinates rather than row indices."
                        ),
                    )
                )

            if not reliable:
                granular_warnings.append(
                    DiagnosticWarning(
                        variable=var,
                        test_name="sample_size_power_check",
                        severity="caution",
                        statistic_value=float(n_t),
                        message=(
                            f"[{var}] Small sample size (n={n_t}, df={df_resid} < {self.min_inference_n}); "
                            "OLS slope and p-value are exploratory only."
                        ),
                    )
                )

            start_val = float(vals_t.iloc[0])
            end_val = float(vals_t.iloc[-1])
            net_change = end_val - start_val
            rel_pct_change = (
                round(((end_val - start_val) / abs(start_val)) * 100.0, 2)
                if start_val != 0
                else None
            )

            diffs = vals_t.diff().dropna()
            mean_diff = float(diffs.mean()) if len(diffs) > 0 else 0.0
            latest_diff = float(diffs.iloc[-1]) if len(diffs) > 0 else None

            yoy_status, latest_yoy, yoy_ref_ts, yoy_note = self._exact_yoy_lookup(
                ts_t, vals_t, granularity, unit_short
            )

            if vals_t.nunique() < 2 or np.std(x_cal) == 0:
                slope, std_err, r_sq, p_val = 0.0, 0.0, 0.0, 1.0
                resid = y_arr - np.mean(y_arr)
            else:
                reg = stats.linregress(x_cal, y_arr)
                slope = float(reg.slope)
                std_err = float(reg.stderr)
                r_sq = float(reg.rvalue ** 2)
                p_val = float(reg.pvalue)
                resid = y_arr - (reg.intercept + slope * x_cal)

            ols_diag = self._diagnose_ols_residuals(x_cal, y_arr, resid)
            stat_diag = self._diagnose_stationarity(y_arr)
            seas_diag = self._diagnose_seasonality(ts_t, vals_t, granularity)
            brk_diag = self._diagnose_structural_break(ts_t, x_cal, y_arr)

            if not ols_diag.all_assumptions_passed:
                granular_warnings.append(
                    DiagnosticWarning(
                        variable=var,
                        test_name="ols_residual_diagnostics",
                        severity="caution",
                        statistic_value=ols_diag.durbin_watson,
                        p_value=min(ols_diag.autocorr_p_value, ols_diag.breusch_pagan_p_value, ols_diag.jarque_bera_p_value),
                        message=f"[{var}] {ols_diag.summary_verdict}",
                    )
                )

            if stat_diag.status == "nonstationary_unit_root_suspected":
                granular_warnings.append(
                    DiagnosticWarning(
                        variable=var,
                        test_name="stationarity_adf_test",
                        severity="caution",
                        statistic_value=stat_diag.adf_tau_statistic,
                        message=f"[{var}] {stat_diag.note}",
                    )
                )

            if seas_diag.seasonality_detected:
                granular_warnings.append(
                    DiagnosticWarning(
                        variable=var,
                        test_name="seasonality_anova_test",
                        severity="info",
                        statistic_value=seas_diag.f_statistic,
                        p_value=seas_diag.p_value,
                        message=f"[{var}] {seas_diag.note}",
                    )
                )

            if brk_diag.break_detected:
                granular_warnings.append(
                    DiagnosticWarning(
                        variable=var,
                        test_name="structural_break_chow_test",
                        severity="caution",
                        statistic_value=brk_diag.chow_f_statistic,
                        p_value=brk_diag.p_value,
                        message=f"[{var}] {brk_diag.note}",
                    )
                )

            ols_valid = reliable and ols_diag.all_assumptions_passed
            sig_at_alpha = bool(p_val < self.alpha)

            if not reliable:
                direction: Literal[
                    "upward",
                    "downward",
                    "flat_or_not_significant",
                    "inconclusive_small_sample",
                    "caution_assumption_violation",
                ] = "inconclusive_small_sample"
            elif not ols_diag.all_assumptions_passed:
                direction = "caution_assumption_violation"
            elif sig_at_alpha and slope > 0:
                direction = "upward"
            elif sig_at_alpha and slope < 0:
                direction = "downward"
            else:
                direction = "flat_or_not_significant"

            trends.append(
                TimeSeriesTrend(
                    variable=var,
                    unit=unit,
                    net_change_unit=net_unit,
                    slope_unit=slope_unit,
                    time_coordinate_basis="calendar_elapsed_periods",
                    model_specification="in_sample_ols_linear_fit",
                    is_forecast=False,
                    aggregation_basis=agg_basis,
                    periods_analyzed=n_t,
                    missing_interior_periods=missing_interior,
                    degrees_of_freedom=df_resid,
                    inference_reliable=reliable,
                    start_timestamp=ts_t.iloc[0],
                    start_value=round(start_val, 4),
                    end_timestamp=ts_t.iloc[-1],
                    end_value=round(end_val, 4),
                    net_change=round(net_change, 4),
                    relative_pct_change=rel_pct_change,
                    mean_period_diff=round(mean_diff, 4),
                    latest_period_diff=round(latest_diff, 4) if latest_diff is not None else None,
                    yoy_status=yoy_status,
                    latest_yoy_diff=latest_yoy,
                    yoy_reference_timestamp=yoy_ref_ts,
                    yoy_note=yoy_note,
                    ols_slope_per_period=round(slope, 4),
                    ols_std_error=round(std_err, 4),
                    r_squared=round(r_sq, 4),
                    p_value=round(p_val, 6),
                    ols_inference_valid=ols_valid,
                    trend_direction=direction,
                    ols_diagnostics=ols_diag,
                    stationarity=stat_diag,
                    seasonality=seas_diag,
                    structural_break=brk_diag,
                )
            )

        if not analyzed_vars:
            raise ValueError("No usable numeric variables had >= 3 valid time periods for analysis.")

        # 3. Pairwise Raw + Detrended Pearson Correlations with Fisher-z 95% CIs
        correlations: list[CorrelationPair] = []
        for i in range(len(analyzed_vars)):
            for j in range(i + 1, len(analyzed_vars)):
                vx, vy = analyzed_vars[i], analyzed_vars[j]
                pair_df = trend_df[["timestamp_iso", vx, vy]].dropna().reset_index(drop=True)
                pair_n = len(pair_df)
                if pair_n < 3 or pair_df[vx].nunique() < 2 or pair_df[vy].nunique() < 2:
                    continue

                pair_dof = max(0, pair_n - 2)
                pair_reliable = pair_n >= self.min_inference_n

                x_raw = pair_df[vx].to_numpy(dtype=float)
                y_raw = pair_df[vy].to_numpy(dtype=float)
                r_raw, p_raw = stats.pearsonr(x_raw, y_raw)
                r_raw_f = float(r_raw)
                p_raw_f = float(p_raw)
                ci_low, ci_high = self._fisher_z_ci(r_raw_f, pair_n, self.alpha)

                # Detrend both series against calendar elapsed time to test for spurious trend correlation
                t_pair, _ = self._calendar_elapsed_units(pair_df["timestamp_iso"], granularity)
                detrend_r: float | None = None
                detrend_p: float | None = None
                detrend_ci_low: float | None = None
                detrend_ci_high: float | None = None
                detrend_label: str | None = None
                spurious_risk = False

                if pair_n >= 4 and np.std(t_pair) > 0:
                    rx_fit = stats.linregress(t_pair, x_raw)
                    ry_fit = stats.linregress(t_pair, y_raw)
                    x_det = x_raw - (rx_fit.intercept + rx_fit.slope * t_pair)
                    y_det = y_raw - (ry_fit.intercept + ry_fit.slope * t_pair)

                    if np.std(x_det) > 1e-10 and np.std(y_det) > 1e-10:
                        dr, dp = stats.pearsonr(x_det, y_det)
                        detrend_r = round(float(dr), 4)
                        detrend_p = round(float(dp), 6)
                        detrend_ci_low, detrend_ci_high = self._fisher_z_ci(float(dr), pair_n, self.alpha)
                        detrend_label = self._classify_correlation(float(dr))

                        # Flag spurious correlation if raw correlation is strong/significant but detrended collapses
                        if abs(r_raw_f) >= 0.6 and (abs(float(dr)) < 0.35 or float(dp) >= self.alpha):
                            spurious_risk = True
                            granular_warnings.append(
                                DiagnosticWarning(
                                    variable=f"{vx} vs {vy}",
                                    test_name="detrended_correlation_spurious_check",
                                    severity="caution",
                                    statistic_value=detrend_r,
                                    p_value=detrend_p,
                                    message=(
                                        f"[{vx} vs {vy}] Raw level correlation is {r_raw_f:.3f} (p={p_raw_f:.4f}), "
                                        f"but linearly detrended correlation drops to {detrend_r:.3f} (p={detrend_p:.4f}), "
                                        "indicating potential spurious co-trending."
                                    ),
                                )
                            )

                interp_parts = [
                    f"Raw level correlation: r={r_raw_f:.3f}"
                    + (f" (95% CI [{ci_low:.3f}, {ci_high:.3f}])" if ci_low is not None else "")
                ]
                if detrend_r is not None:
                    interp_parts.append(
                        f"Detrended correlation: r={detrend_r:.3f} (p={detrend_p:.4f})"
                    )
                if spurious_risk:
                    interp_parts.append("WARNING: High raw correlation appears driven by shared time trends.")

                correlations.append(
                    CorrelationPair(
                        variable_x=vx,
                        variable_y=vy,
                        overlapping_n=pair_n,
                        degrees_of_freedom=pair_dof,
                        inference_reliable=pair_reliable,
                        raw_pearson_r=round(r_raw_f, 4),
                        raw_ci_95_lower=ci_low,
                        raw_ci_95_upper=ci_high,
                        raw_p_value=round(p_raw_f, 6),
                        raw_strength_label=self._classify_correlation(r_raw_f),
                        detrended_pearson_r=detrend_r,
                        detrended_ci_95_lower=detrend_ci_low,
                        detrended_ci_95_upper=detrend_ci_high,
                        detrended_p_value=detrend_p,
                        detrended_strength_label=detrend_label,
                        spurious_trend_risk=spurious_risk,
                        interpretation_note="; ".join(interp_parts) + ".",
                    )
                )

        # Combine granular warnings into human-readable analytical_notes as well
        for gw in granular_warnings:
            notes.append(gw.message)

        stem = re.sub(r"[^a-zA-Z0-9_-]+", "_", clean_path.stem.replace("_clean", "")).strip("_")
        stats_path = self.tables_dir / f"{stem}_stats.json"
        rel_stats_path = (
            str(stats_path.relative_to(PROJECT_ROOT))
            if stats_path.is_relative_to(PROJECT_ROOT)
            else str(stats_path)
        )

        report = StatisticalAnalysisReport(
            source_cleaned_file=quality_report.cleaned_file_path,
            stats_json_path=rel_stats_path,
            granularity=granularity,
            alpha_level=self.alpha,
            min_inference_sample_size=self.min_inference_n,
            is_panel_data=quality_report.is_panel_data,
            entity_count=quality_report.entity_count,
            entity_column=entity_col,
            start_date=str(df["timestamp_iso"].iloc[0]),
            end_date=str(df["timestamp_iso"].iloc[-1]),
            total_rows=int(len(df)),
            unique_periods=int(df["timestamp_iso"].nunique()),
            analyzed_variables=analyzed_vars,
            descriptive_summaries=summaries,
            trend_analyses=trends,
            correlations=correlations,
            panel_entity_summaries=panel_entity_summaries,
            granular_warnings=granular_warnings,
            analytical_notes=notes,
        )

        stats_path.write_text(report.model_dump_json(indent=2), encoding="utf-8")
        return report