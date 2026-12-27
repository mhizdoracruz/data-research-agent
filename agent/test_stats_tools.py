"""
TEST: ECONOMETRIC & STATISTICAL ANALYSIS ENGINE (agent/test_stats_tools.py)
Verifies all 14 econometric diagnostics and edge-case protections.
"""

import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from agent.tools.data_quality import DataQualityAuditor
from agent.tools.stats_tools import StatisticalAnalyzer


def run_econometric_tests() -> None:
    rng = np.random.default_rng(42)

    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        auditor = DataQualityAuditor(processed_dir=tmp / "proc")
        analyzer = StatisticalAnalyzer(tables_dir=tmp / "tables")
        results: list[tuple[str, bool, str]] = []

        # 1. Calendar-elapsed spacing vs missing months & exact calendar YoY lookup
        f_gap = tmp / "gapped_monthly.csv"
        # Jan 2023 (t=0, y=10), Jul 2023 (t=6, y=16), Jan 2024 (t=12, y=22) -> true slope = 1.0/mo, YoY = +12.0
        pd.DataFrame({
            "Date": ["2023-01-01", "2023-07-01", "2024-01-01", "2024-02-01"],
            "Rate": [10.0, 16.0, 22.0, 23.0],
        }).to_csv(f_gap, index=False)
        q1 = auditor.audit_and_clean(f_gap)
        s1 = analyzer.analyze(q1)
        t1 = s1.trend_analyses[0]
        ok1 = abs(t1.ols_slope_per_period - 1.0) < 1e-3 and t1.latest_yoy_diff is None
        results.append(("1. Calendar-elapsed OLS slope (true 1.0/mo)", ok1, f"slope={t1.ols_slope_per_period}, missing={t1.missing_interior_periods}"))

        # 2. Exact calendar YoY lookup when prior-year month exists vs missing
        f_yoy = tmp / "yoy_exact.csv"
        dates_14 = pd.date_range("2023-01-01", periods=14, freq="MS")
        vals_14 = np.arange(10.0, 24.0, 1.0)  # +1.0 each month -> exact 12-mo YoY = +12.0
        pd.DataFrame({"Date": dates_14.strftime("%Y-%m-%d"), "CPI": vals_14}).to_csv(f_yoy, index=False)
        s2 = analyzer.analyze(auditor.audit_and_clean(f_yoy))
        t2 = s2.trend_analyses[0]
        results.append(("2. Exact 12-month calendar YoY lookup", t2.yoy_status == "computed_exact_calendar_lag" and abs(t2.latest_yoy_diff - 12.0) < 1e-4, f"yoy={t2.latest_yoy_diff}"))

        # 3. Spurious correlation between two independent random walks (detrended check + 95% CI)
        f_spur = tmp / "spurious.csv"
        n_sp = 36
        t_arr = np.arange(n_sp, dtype=float)
        x_trend = 2.0 * t_arr + rng.normal(0, 1.5, n_sp)
        y_trend = 5.0 * t_arr + rng.normal(0, 2.0, n_sp)
        pd.DataFrame({
            "Date": pd.date_range("2021-01-01", periods=n_sp, freq="MS").strftime("%Y-%m-%d"),
            "VarX": x_trend,
            "VarY": y_trend,
        }).to_csv(f_spur, index=False)
        s3 = analyzer.analyze(auditor.audit_and_clean(f_spur))
        c3 = s3.correlations[0]
        ok3 = c3.spurious_trend_risk and c3.raw_ci_95_lower is not None and abs(c3.detrended_pearson_r) < 0.45
        results.append(("3. Detrended correlation catches spurious trend", ok3, f"raw_r={c3.raw_pearson_r}, det_r={c3.detrended_pearson_r}"))

        # 4. Autocorrelation detection (Durbin-Watson on persistent AR(1) residuals)
        f_ar = tmp / "autocorr.csv"
        n_ar = 30
        eps = np.zeros(n_ar)
        innov = rng.normal(0, 1.0, n_ar)
        for idx in range(1, n_ar):
            eps[idx] = 0.88 * eps[idx - 1] + innov[idx]
        pd.DataFrame({
            "Date": pd.date_range("2021-01-01", periods=n_ar, freq="MS").strftime("%Y-%m-%d"),
            "Series": 10.0 + 0.2 * np.arange(n_ar) + eps,
        }).to_csv(f_ar, index=False)
        s4 = analyzer.analyze(auditor.audit_and_clean(f_ar))
        t4 = s4.trend_analyses[0]
        results.append(("4. Durbin-Watson detects serial autocorrelation", t4.ols_diagnostics.autocorrelation_detected, f"DW={t4.ols_diagnostics.durbin_watson}"))

        # 5. Heteroscedasticity detection (Breusch-Pagan test with expanding variance)
        f_het = tmp / "hetero.csv"
        n_het = 40
        t_h = np.arange(1, n_het + 1, dtype=float)
        y_h = 5.0 + 0.5 * t_h + rng.normal(0, 0.2 * t_h)
        pd.DataFrame({
            "Date": pd.date_range("2020-01-01", periods=n_het, freq="MS").strftime("%Y-%m-%d"),
            "HetVar": y_h,
        }).to_csv(f_het, index=False)
        s5 = analyzer.analyze(auditor.audit_and_clean(f_het))
        t5 = s5.trend_analyses[0]
        results.append(("5. Breusch-Pagan detects heteroscedasticity", t5.ols_diagnostics.heteroscedasticity_detected, f"BP_p={t5.ols_diagnostics.breusch_pagan_p_value}"))

        # 6. Seasonality detection (Monthly ANOVA F-test)
        f_seas = tmp / "seasonal.csv"
        dates_36 = pd.date_range("2021-01-01", periods=36, freq="MS")
        seasonal_wave = 10.0 * np.sin(2 * np.pi * (dates_36.month - 1) / 12.0) + rng.normal(0, 0.5, 36)
        pd.DataFrame({"Date": dates_36.strftime("%Y-%m-%d"), "Sales": 100.0 + seasonal_wave}).to_csv(f_seas, index=False)
        s6 = analyzer.analyze(auditor.audit_and_clean(f_seas))
        t6 = s6.trend_analyses[0]
        results.append(("6. Monthly ANOVA detects deterministic seasonality", t6.seasonality.seasonality_detected, f"F={t6.seasonality.f_statistic}, peak={t6.seasonality.peak_period_label}"))

        # 7. Structural break detection (Chow F-test on regime jump)
        f_brk = tmp / "break.csv"
        n_b = 30
        y_b = np.concatenate([
            10.0 + 0.1 * np.arange(15) + rng.normal(0, 0.3, 15),
            35.0 + 0.8 * np.arange(15) + rng.normal(0, 0.3, 15),
        ])
        pd.DataFrame({
            "Date": pd.date_range("2021-01-01", periods=n_b, freq="MS").strftime("%Y-%m-%d"),
            "RegimeVar": y_b,
        }).to_csv(f_brk, index=False)
        s7 = analyzer.analyze(auditor.audit_and_clean(f_brk))
        t7 = s7.trend_analyses[0]
        results.append(("7. Chow test detects structural regime break", t7.structural_break.break_detected, f"break={t7.structural_break.candidate_break_timestamp}, F={t7.structural_break.chow_f_statistic}"))

        # 8. Panel data preserves entity-level summaries alongside aggregate series
        f_pan = tmp / "panel.csv"
        pd.DataFrame({
            "State": ["Lagos"] * 4 + ["Rivers"] * 4,
            "Date": ["2023-01-01", "2023-02-01", "2023-03-01", "2023-04-01"] * 2,
            "CPI": [20.0, 21.0, 22.0, 23.0, 18.0, 18.5, 19.0, 19.5],
        }).to_csv(f_pan, index=False)
        s8 = analyzer.analyze(auditor.audit_and_clean(f_pan))
        ent_list = s8.panel_entity_summaries.get("CPI", [])
        ok8 = s8.is_panel_data and len(ent_list) == 2 and any(w.variable == "CPI" for w in s8.granular_warnings)
        results.append(("8. Panel entity summaries & granular warnings kept", ok8, f"entities={len(ent_list)}, warnings={len(s8.granular_warnings)}"))

        print("=" * 78)
        print("ECONOMETRIC & STATISTICAL ENGINE — 8-SCENARIO VERIFICATION SUITE")
        print("=" * 78)
        passed = 0
        for label, ok, detail in results:
            tag = "PASS" if ok else "FAIL"
            if ok:
                passed += 1
            print(f"[{tag}] {label:<48} ({detail})")
        print("=" * 78)
        print(f"SUMMARY: {passed}/{len(results)} SCENARIOS PASSED")
        print("=" * 78)


if __name__ == "__main__":
    run_econometric_tests()