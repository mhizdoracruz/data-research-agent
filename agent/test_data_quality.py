"""
TEST: DATA RESEARCH AND ANALYSIS AGENT
Comprehensive 15-Scenario Data Quality Audit Suite (agent/test_data_quality.py)
"""

import tempfile
from pathlib import Path

import numpy as np
import pandas as pd

from agent.tools.data_quality import DataQualityAuditor


def run_all_tests() -> None:
    with tempfile.TemporaryDirectory() as tmp_dir:
        tmp = Path(tmp_dir)
        raw_dir = tmp / "raw"
        proc_dir = tmp / "processed"
        raw_dir.mkdir(parents=True, exist_ok=True)
        proc_dir.mkdir(parents=True, exist_ok=True)

        auditor = DataQualityAuditor(processed_dir=proc_dir, min_valid_rows=4)
        results: list[tuple[str, bool, str]] = []

        # 1. Monthly data with month abbreviations
        f1 = raw_dir / "monthly_abbr.csv"
        pd.DataFrame({
            "Year": [2023, 2023, 2023, 2023],
            "Month": ["Apr", "Jan", "MAR", "February"],
            "Inflation": [22.2, 21.8, 22.0, 21.9],
        }).to_csv(f1, index=False)
        r1 = auditor.audit_and_clean(f1)
        results.append(("1. Monthly data with month abbreviations", r1.passed and r1.verified_granularity == "monthly", f"gran={r1.verified_granularity}"))

        # 2. Quarterly data
        f2 = raw_dir / "quarterly.csv"
        pd.DataFrame({
            "Period": ["2023 Q1", "2023 Q2", "2023 Q3", "2023 Q4"],
            "GDP_Growth": [2.31, 2.51, 2.54, 3.46],
        }).to_csv(f2, index=False)
        r2 = auditor.audit_and_clean(f2)
        results.append(("2. Quarterly data", r2.passed and r2.verified_granularity == "quarterly", f"gran={r2.verified_granularity}"))

        # 3. Yearly data
        f3 = raw_dir / "yearly.csv"
        pd.DataFrame({
            "Year": [2020, 2021, 2022, 2023],
            "GDP": [432.2, 440.8, 477.4, 363.8],
        }).to_csv(f3, index=False)
        r3 = auditor.audit_and_clean(f3)
        results.append(("3. Yearly data", r3.passed and r3.verified_granularity == "yearly", f"gran={r3.verified_granularity}"))

        # 4. Daily data
        f4 = raw_dir / "daily.csv"
        pd.DataFrame({
            "Date": ["2024-01-01", "2024-01-02", "2024-01-03", "2024-01-04"],
            "FX_Rate": [895.0, 902.5, 910.0, 905.2],
        }).to_csv(f4, index=False)
        r4 = auditor.audit_and_clean(f4)
        results.append(("4. Daily data", r4.passed and r4.verified_granularity == "daily", f"gran={r4.verified_granularity}"))

        # 5. Missing monthly observations (Jan, Feb, May -> Mar & Apr missing = 2 gaps)
        f5 = raw_dir / "monthly_gaps.csv"
        pd.DataFrame({
            "Year": [2023, 2023, 2023, 2023],
            "Month": ["Jan", "Feb", "May", "Jun"],
            "CPI": [500, 510, 545, 560],
        }).to_csv(f5, index=False)
        r5 = auditor.audit_and_clean(f5)
        results.append(("5. Missing monthly observations", r5.passed and r5.temporal_gaps_detected == 2, f"gaps={r5.temporal_gaps_detected}"))

        # 6. Duplicate timestamps (without entity column -> warning)
        f6 = raw_dir / "dup_ts.csv"
        pd.DataFrame({
            "Date": ["2023-01-01", "2023-01-01", "2023-02-01", "2023-03-01"],
            "Value": [10.0, 10.5, 11.0, 12.0],
        }).to_csv(f6, index=False)
        r6 = auditor.audit_and_clean(f6)
        has_dup_warn = any(m.code == "DUPLICATE_TIMESTAMPS" for m in r6.messages)
        results.append(("6. Duplicate timestamps", r6.passed and has_dup_warn, f"dup_ts={r6.duplicate_timestamps_found}"))

        # 7. Multi-state monthly data (panel identification)
        f7 = raw_dir / "panel_states.csv"
        pd.DataFrame({
            "State": ["Lagos", "Lagos", "Rivers", "Rivers"],
            "Year": [2023, 2023, 2023, 2023],
            "Month": ["Jan", "Feb", "Jan", "Feb"],
            "Food_Price": [1200, 1250, 1180, 1220],
        }).to_csv(f7, index=False)
        r7 = auditor.audit_and_clean(f7)
        results.append(("7. Multi-state monthly data (panel)", r7.passed and r7.is_panel_data and r7.entity_count == 2, f"panel={r7.is_panel_data}, entities={r7.entity_count}"))

        # 8. Undated static table -> Reject
        f8 = raw_dir / "undated.csv"
        pd.DataFrame({
            "State": ["Lagos", "Rivers", "Kano", "Abuja"],
            "Population": [15000000, 7000000, 14000000, 3800000],
        }).to_csv(f8, index=False)
        r8 = auditor.audit_and_clean(f8)
        results.append(("8. Undated static table", not r8.passed and r8.temporal_verification_status == "rejected_no_time_dimension", f"status={r8.temporal_verification_status}"))

        # 9. Dates with no numeric observations -> Reject
        f9 = raw_dir / "no_numeric.csv"
        pd.DataFrame({
            "Date": ["2023-01-01", "2023-02-01", "2023-03-01", "2023-04-01"],
            "Headline": ["High", "Rising", "Stable", "Easing"],
        }).to_csv(f9, index=False)
        r9 = auditor.audit_and_clean(f9)
        results.append(("9. Dates with no numeric observations", not r9.passed, f"reason={r9.rejection_reason}"))

        # 10. Invalid dates -> Report and remove invalid rows
        f10 = raw_dir / "invalid_dates.csv"
        pd.DataFrame({
            "Date": ["2023-01-01", "NOT_A_DATE", "2023-02-01", "2023-03-01", "2023-04-01"],
            "Rate": [21.8, 99.9, 21.9, 22.0, 22.2],
        }).to_csv(f10, index=False)
        r10 = auditor.audit_and_clean(f10)
        results.append(("10. Invalid dates reported & removed", r10.passed and r10.invalid_timestamp_count == 1 and r10.verified_row_count == 4, f"invalid={r10.invalid_timestamp_count}"))

        # 11. Only three valid observations -> Reject under min_valid_rows=4
        f11 = raw_dir / "three_rows.csv"
        pd.DataFrame({
            "Year": [2021, 2022, 2023],
            "GDP": [1.5, 2.0, 2.5],
        }).to_csv(f11, index=False)
        r11 = auditor.audit_and_clean(f11)
        results.append(("11. Only three valid observations rejected", not r11.passed, f"rows={r11.verified_row_count}"))

        # 12. Percentage strings -> Convert correctly with unit preserved
        f12 = raw_dir / "pct_strings.csv"
        pd.DataFrame({
            "Year": [2020, 2021, 2022, 2023],
            "Inflation_Rate": ["13.25%", "16.95%", "18.85%", "24.66%"],
        }).to_csv(f12, index=False)
        r12 = auditor.audit_and_clean(f12)
        pct_audit = next(c for c in r12.column_audits if c.column_name == "Inflation_Rate")
        results.append(("12. Percentage strings converted", r12.passed and pct_audit.detected_unit == "percentage", f"unit={pct_audit.detected_unit}"))

       # 13. Infinite numeric values -> Flag and handle (6 rows -> 4 valid finite rows remaining)
        f13 = raw_dir / "inf_vals.csv"
        pd.DataFrame({
            "Year": [2019, 2020, 2021, 2022, 2023, 2024],
            "Growth": [1.8, 1.2, np.inf, 2.5, -np.inf, 3.1],
        }).to_csv(f13, index=False)
        r13 = auditor.audit_and_clean(f13)
        inf_audit = next(c for c in r13.column_audits if c.column_name == "Growth")
        results.append(("13. Infinite numeric values sanitized", r13.passed and inf_audit.infinite_values_replaced == 2, f"inf_replaced={inf_audit.infinite_values_replaced}"))
        
        # 14. Duplicate column names -> Normalize safely
        f14 = raw_dir / "dup_cols.csv"
        f14.write_text("Year,Price,Price\n2020,100,105\n2021,110,115\n2022,120,125\n2023,130,135\n", encoding="utf-8")
        r14 = auditor.audit_and_clean(f14)
        results.append(("14. Duplicate column names normalized", r14.passed and "Price_2" in r14.numeric_variables, f"vars={r14.numeric_variables}"))

        # 15. Unsafe output filename -> Sanitize safely inside processed_dir
        r15 = auditor.audit_and_clean(f3, output_stem="../../evil/../../hacked_file")
        out_p = Path(r15.cleaned_file_path)
        safe_inside_dir = out_p.parent.resolve() == proc_dir.resolve() and ".." not in out_p.name
        results.append(("15. Unsafe output filename sanitized", r15.passed and safe_inside_dir, f"saved={out_p.name}"))

        print("=" * 75)
        print("DATA QUALITY AUDITOR — 15-SCENARIO VERIFICATION SUITE")
        print("=" * 75)
        passed_count = 0
        for label, ok, detail in results:
            status = "PASS" if ok else "FAIL"
            if ok:
                passed_count += 1
            print(f"[{status}] {label:<44} ({detail})")
        print("=" * 75)
        print(f"SUMMARY: {passed_count}/{len(results)} SCENARIOS PASSED")
        print("=" * 75)


if __name__ == "__main__":
    run_all_tests()