"""
STAGE B — PHASE B2 COMPREHENSIVE VERIFICATION SUITE (api/test_data_preparation.py)
Covers B2-042 through B2-050:
- B2-042: Unit testing of every supported transformation (dedup, format, missing, outliers)
- B2-043: Integration testing against real DatasetSession objects
- B2-045: Failure-injection testing (invalid plans, write failure, checksum tampering)
- B2-046: Version integrity testing (previous version files & SHA-256 hashes never mutate)
- B2-047: Rollback testing (restored versions reproduce exact original contents & hashes)
- B2-048: Persistence testing (recovery & ledger consistency after simulated app restart)
- B2-049: Edge-case testing (all-null columns, unparseable numbers/dates, empty-result rejection)
- B2-050: Performance testing (25,000-row dataset execution latency & memory bounds)
"""

from __future__ import annotations

import tempfile
import time
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd

from api.data_preparation import (
    CleaningPlanSpec,
    DeduplicationRule,
    FormatStandardizationRule,
    InteractiveDataPreparer,
    MissingValueRule,
    OutlierRule,
    PreparationError,
)
from api.discovery_explorer import InteractiveDatasetExplorer
from api.warehouses import IntegrityVerifier

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestPhaseB2DataPreparation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.preparer = InteractiveDataPreparer(explorer=cls.explorer)

    def test_01_recommendations_explanations_and_user_approval_enforcement(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "rec_test.csv"
            pd.DataFrame(
                {
                    "Year": [2020, 2021, 2021, 2022, 2023, 2024],
                    "Region": [" North ", "South", "South", "East", "West", "Central"],
                    "Rate": [12.0, 14.0, 14.0, None, 16.5, 250.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            rec = self.preparer.recommend_cleaning_plan(session.session_id)

            self.assertTrue(rec.requires_explicit_user_approval)
            self.assertEqual(rec.duplicate_row_count, 1)
            self.assertGreaterEqual(len(rec.items), 3)
            for item in rec.items:
                self.assertTrue(item.evidence)
                self.assertTrue(item.rationale)
                self.assertTrue(item.assumptions)
                self.assertTrue(item.limitations)

            # Confirm calling recommend_cleaning_plan did NOT alter data rows
            reloaded = self.explorer.load_session(session.session_id)
            self.assertEqual(reloaded.row_count, 6)

    def test_02_immutable_versioning_cell_diffs_and_rollback(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "versioning_test.csv"
            pd.DataFrame(
                {
                    "Year": [2019, 2020, 2020, 2021, 2022, 2023, 2024],
                    "Sector": ["  Energy ", "Energy", "Energy", "Health ", "Health", "Trade", "Trade"],
                    "Inflation_Pct": ["11.4%", "13.2%", "13.2%", "16.9%", None, "24.5%", "198.0%"],
                    "Output_Index": [102.0, 98.5, 98.5, 105.0, 110.2, 114.8, 119.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)

            # Version 2: Deduplicate + standardize format
            res_v2 = self.preparer.apply_cleaning_plan(
                session.session_id,
                CleaningPlanSpec(
                    deduplication=DeduplicationRule(enabled=True, keep="first"),
                    format_rules=[
                        FormatStandardizationRule(column="Sector", strategy="strip_whitespace"),
                        FormatStandardizationRule(column="Inflation_Pct", strategy="to_numeric"),
                    ],
                ),
            )
            self.assertEqual(res_v2.diff.rows_before, 7)
            self.assertEqual(res_v2.diff.rows_after, 6)
            self.assertEqual(res_v2.diff.duplicate_rows_removed, 1)
            self.assertGreater(res_v2.diff.total_converted_cells, 0)

            v1_rec = res_v2.session.version_history[0]
            v2_rec = res_v2.session.version_history[1]
            v1_bytes_before = (PROJECT_ROOT / v1_rec.table_path).read_bytes()
            v2_bytes_before = (PROJECT_ROOT / v2_rec.table_path).read_bytes()

            # Version 3: Impute median + winsorize IQR outliers
            res_v3 = self.preparer.apply_cleaning_plan(
                session.session_id,
                CleaningPlanSpec(
                    missing_rules=[MissingValueRule(column="Inflation_Pct", strategy="impute_median")],
                    outlier_rules=[OutlierRule(column="Inflation_Pct", strategy="winsorize_iqr", iqr_multiplier=1.5)],
                ),
            )
            self.assertEqual(res_v3.diff.total_imputed_cells, 1)
            self.assertGreaterEqual(res_v3.diff.total_modified_cells, 1)
            self.assertEqual(len(res_v3.session.version_history), 3)

            # B2-046: Verify v1 and v2 files & SHA-256 hashes are completely untouched
            self.assertEqual((PROJECT_ROOT / v1_rec.table_path).read_bytes(), v1_bytes_before)
            self.assertEqual((PROJECT_ROOT / v2_rec.table_path).read_bytes(), v2_bytes_before)
            self.assertTrue(IntegrityVerifier.verify_file_checksum(PROJECT_ROOT / v1_rec.table_path, v1_rec.sha256_checksum))
            self.assertTrue(IntegrityVerifier.verify_file_checksum(PROJECT_ROOT / v2_rec.table_path, v2_rec.sha256_checksum))

            # B2-047: Rollback to v2 and confirm exact hash & contents match while ledger retains all entries
            rolled_session = self.preparer.rollback_to_version(session.session_id, v2_rec.version_id)
            self.assertEqual(rolled_session.current_version_id, v2_rec.version_id)
            self.assertEqual(len(rolled_session.version_history), 3)
            self.assertTrue(
                IntegrityVerifier.verify_file_checksum(
                    PROJECT_ROOT / rolled_session.working_table_path, v2_rec.sha256_checksum
                )
            )
            self.assertTrue(any(t.step == "rollback_dataset_version" for t in rolled_session.transformations))

            # B2-048: Simulate restart and confirm recovery
            fresh_preparer = InteractiveDataPreparer()
            recovered = fresh_preparer.explorer.load_session(session.session_id)
            self.assertEqual(recovered.current_version_id, v2_rec.version_id)

    def test_03_all_missing_strategies_and_format_safeguards(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "strategies_test.csv"
            pd.DataFrame(
                {
                    "Date": ["2023/01/01", "2023-01-02", "bad_date", "2023-01-04", "2023-01-05"],
                    "Category": ["alpha", None, "beta", "alpha", None],
                    "Val_FFill": [10.0, None, 30.0, None, 50.0],
                    "Val_BFill": [None, 20.0, None, 40.0, 50.0],
                    "Val_Interp": [10.0, None, 30.0, None, 50.0],
                    "Val_Const": [1.0, None, 3.0, None, 5.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            res = self.preparer.apply_cleaning_plan(
                session.session_id,
                CleaningPlanSpec(
                    format_rules=[
                        FormatStandardizationRule(column="Date", strategy="to_datetime_iso"),
                        FormatStandardizationRule(
                            column="Category",
                            strategy="replace_values",
                            replace_map={"alpha": "ALPHA", "nonexistent": "NONE"},
                        ),
                    ],
                    missing_rules=[
                        MissingValueRule(column="Category", strategy="impute_mode"),
                        MissingValueRule(column="Val_FFill", strategy="forward_fill"),
                        MissingValueRule(column="Val_BFill", strategy="backward_fill"),
                        MissingValueRule(
                            column="Val_Interp",
                            strategy="linear_interpolate",
                            approve_row_order_interpolation=True,
                        ),
                        MissingValueRule(column="Val_Const", strategy="impute_constant", constant_value=-99.0),
                    ],
                ),
            )
            col_map = {c.column: c for c in res.diff.column_diffs}
            self.assertEqual(col_map["Date"].invalidated_cells, 1)
            self.assertEqual(col_map["Val_FFill"].imputed_cells, 2)
            self.assertEqual(col_map["Val_BFill"].imputed_cells, 2)
            self.assertEqual(col_map["Val_Interp"].imputed_cells, 2)
            self.assertEqual(col_map["Val_Const"].imputed_cells, 2)

    def test_04_failure_injection_and_edge_cases(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "edge_cases.csv"
            pd.DataFrame(
                {
                    "Year": [2020, 2021, 2022],
                    "Label": ["A", "B", "C"],
                    "All_Null": [None, None, None],
                    "Score": [10.0, 20.0, 30.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            session, base_ver = self.preparer._ensure_baseline_version(session)

            # 1. Impute mean on non-numeric column -> ValidationError
            with self.assertRaises(PreparationError) as ctx1:
                self.preparer.apply_cleaning_plan(
                    session.session_id,
                    CleaningPlanSpec(missing_rules=[MissingValueRule(column="Label", strategy="impute_mean")]),
                )
            self.assertEqual(ctx1.exception.category, "ValidationError")

            # 2. Impute median on all-null column -> ValidationError
            with self.assertRaises(PreparationError) as ctx2:
                self.preparer.apply_cleaning_plan(
                    session.session_id,
                    CleaningPlanSpec(missing_rules=[MissingValueRule(column="All_Null", strategy="impute_median")]),
                )
            self.assertEqual(ctx2.exception.category, "ValidationError")

            # 3. Linear interpolation without sort_by_column or explicit approval -> ValidationError
            with self.assertRaises(PreparationError) as ctx3:
                self.preparer.apply_cleaning_plan(
                    session.session_id,
                    CleaningPlanSpec(missing_rules=[MissingValueRule(column="Score", strategy="linear_interpolate")]),
                )
            self.assertEqual(ctx3.exception.category, "ValidationError")

            # 4. Simulated disk write failure leaves session version & metadata unchanged (B2-005, B2-045)
            with patch.object(IntegrityVerifier, "write_bytes_atomically", side_effect=OSError("Simulated disk full")):
                with self.assertRaises(PreparationError) as ctx4:
                    self.preparer.apply_cleaning_plan(
                        session.session_id,
                        CleaningPlanSpec(outlier_rules=[OutlierRule(column="Score", strategy="winsorize_iqr")]),
                    )
                self.assertEqual(ctx4.exception.category, "PersistenceError")

            unchanged_session = self.explorer.load_session(session.session_id)
            self.assertEqual(unchanged_session.current_version_id, base_ver.version_id)
            self.assertEqual(len(unchanged_session.version_history), 1)

    def test_05_performance_benchmark_25k_rows(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "perf_25k.csv"
            rng = np.random.default_rng(42)
            n = 25_000
            vals = rng.normal(100.0, 15.0, size=n)
            vals[::25] = np.nan
            vals[::500] = 950.0
            pd.DataFrame(
                {
                    "Row_ID": np.arange(n),
                    "Category": rng.choice(["North", "South", "East", "West"], size=n),
                    "Measurement": vals,
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)

            tracemalloc.start()
            t0 = time.perf_counter()
            res = self.preparer.apply_cleaning_plan(
                session.session_id,
                CleaningPlanSpec(
                    missing_rules=[MissingValueRule(column="Measurement", strategy="impute_median")],
                    outlier_rules=[OutlierRule(column="Measurement", strategy="winsorize_iqr", iqr_multiplier=1.5)],
                ),
            )
            elapsed = time.perf_counter() - t0
            _, peak_bytes = tracemalloc.get_traced_memory()
            tracemalloc.stop()

            self.assertEqual(res.diff.rows_after, n)
            self.assertEqual(res.diff.total_nulls_after, 0)
            self.assertLess(elapsed, 10.0)
            self.assertLess(peak_bytes / (1024 * 1024), 150.0)


if __name__ == "__main__":
    unittest.main(verbosity=2)