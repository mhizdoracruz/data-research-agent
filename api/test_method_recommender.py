"""
STAGE B — PHASE B4 INTEGRATION VERIFICATION SUITE (api/test_method_recommender.py)
Verifies:
1. Diagnostic method recommendations grounded in VariableProfiles & research question.
2. User-controlled execution across all 6 statistical/econometric methods with clean ADF computation.
3. B2 active version SHA-256 verification, tamper rejection, and read-only immutability.
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from api.data_preparation import CleaningPlanSpec, InteractiveDataPreparer, MissingValueRule
from api.discovery_explorer import InteractiveDatasetExplorer
from api.method_recommender import (
    MethodExecutionSpec,
    StatisticalExecutionRequest,
    UserControlledAnalysisEngine,
)
from api.warehouses import IntegrityVerifier

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class TestPhaseB4MethodRecommender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.preparer = InteractiveDataPreparer(explorer=cls.explorer)
        cls.engine = UserControlledAnalysisEngine(explorer=cls.explorer, preparer=cls.preparer)

    def test_01_recommend_and_execute_all_user_selected_methods(self):
        rng = np.random.default_rng(42)
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "multi_domain_panel.csv"
            n = 24
            clinic = np.linspace(1.0, 4.2, n) + rng.normal(0.0, 0.12, n)
            staff = np.linspace(0.5, 1.8, n) + rng.normal(0.0, 0.10, n)
            mortality = 92.0 - 8.5 * clinic - 4.0 * staff + rng.normal(0.0, 0.85, n)

            df = pd.DataFrame(
                {
                    "Year": list(range(2002, 2002 + n)),
                    "Region": ["North", "South"] * (n // 2),
                    "Intervention": ["Control", "Treated"] * (n // 2),
                    "Mortality_Rate": np.round(mortality, 3),
                    "Clinic_Density": np.round(clinic, 3),
                    "Staff_Ratio": np.round(staff, 3),
                }
            )
            df.to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)

            # 1. Verify recommendations do not auto-execute
            rec_resp = self.engine.recommend_methods(
                session.session_id,
                research_question="Analyze mortality trends, drivers, and compare intervention impact across regions",
            )
            self.assertTrue(rec_resp.requires_user_selection)
            rec_ids = {r.method_id for r in rec_resp.recommendations}
            self.assertIn("time_series_trend_and_breaks", rec_ids)
            self.assertIn("ols_multiple_regression", rec_ids)
            self.assertIn("group_comparison_parametric", rec_ids)
            self.assertIn("correlation_analysis", rec_ids)

            # 2. Execute all 6 user-selected methods
            exec_resp = self.engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(
                            method_id="time_series_trend_and_breaks",
                            parameters={"time_column": "Year", "target_column": "Mortality_Rate"},
                        ),
                        MethodExecutionSpec(
                            method_id="ols_multiple_regression",
                            parameters={
                                "dependent_variable": "Mortality_Rate",
                                "independent_variables": ["Clinic_Density", "Staff_Ratio"],
                            },
                        ),
                        MethodExecutionSpec(
                            method_id="correlation_analysis",
                            parameters={"variables": ["Mortality_Rate", "Clinic_Density"]},
                        ),
                        MethodExecutionSpec(
                            method_id="group_comparison_parametric",
                            parameters={"group_variable": "Intervention", "outcome_variable": "Mortality_Rate"},
                        ),
                        MethodExecutionSpec(
                            method_id="group_comparison_nonparametric",
                            parameters={"group_variable": "Region", "outcome_variable": "Mortality_Rate"},
                        ),
                        MethodExecutionSpec(
                            method_id="categorical_association",
                            parameters={"row_variable": "Region", "col_variable": "Intervention"},
                        ),
                    ]
                ),
            )
            self.assertTrue(exec_resp.provenance.sha256_verified)
            self.assertEqual(len(exec_resp.results), 6)
            by_id = {r.method_id: r for r in exec_resp.results}
            ts_metrics = by_id["time_series_trend_and_breaks"].summary_metrics
            self.assertLess(ts_metrics["ols_slope_per_period"], 0.0)
            self.assertEqual(ts_metrics["adf_status"], "computed")
            self.assertIsNotNone(ts_metrics["adf_statistic"])
            self.assertGreater(by_id["ols_multiple_regression"].summary_metrics["r_squared"], 0.90)
            self.assertLess(by_id["correlation_analysis"].result_table[0]["Pearson_r"], -0.90)
            self.assertLess(by_id["categorical_association"].summary_metrics["p_value"], 0.05)

    def test_02_b2_version_sha256_integrity_and_validation_guards(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b4_integrity.csv"
            pd.DataFrame(
                {
                    "Year": [2018, 2019, 2020, 2021, 2022, 2023],
                    "Value": [10.0, None, 30.0, 40.0, 50.0, 60.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            prep = self.preparer.apply_cleaning_plan(
                session.session_id,
                CleaningPlanSpec(missing_rules=[MissingValueRule(column="Value", strategy="impute_mean")]),
            )
            v2 = prep.version_record
            v2_abs = PROJECT_ROOT / v2.table_path
            v2_bytes_before = v2_abs.read_bytes()

            exec_resp = self.engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(
                            method_id="time_series_trend_and_breaks",
                            parameters={"time_column": "Year", "target_column": "Value"},
                        )
                    ]
                ),
            )
            self.assertEqual(exec_resp.provenance.dataset_version_id, v2.version_id)
            self.assertEqual(v2_abs.read_bytes(), v2_bytes_before)
            self.assertTrue(IntegrityVerifier.verify_file_checksum(v2_abs, v2.sha256_checksum))

            # Unknown variable must raise ValueError
            with self.assertRaises(ValueError):
                self.engine.execute_selected_methods(
                    session.session_id,
                    StatisticalExecutionRequest(
                        selected_methods=[
                            MethodExecutionSpec(
                                method_id="correlation_analysis",
                                parameters={"variables": ["Value", "DoesNotExist"]},
                            )
                        ]
                    ),
                )

            # Tampered B2 version file must be rejected before running analysis
            v2_abs.write_text("Year,Value\n2018,99999.0\n2019,20.0\n2020,30.0\n2021,40.0\n2022,50.0\n2023,60.0\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                self.engine.execute_selected_methods(
                    session.session_id,
                    StatisticalExecutionRequest(
                        selected_methods=[
                            MethodExecutionSpec(
                                method_id="time_series_trend_and_breaks",
                                parameters={"time_column": "Year", "target_column": "Value"},
                            )
                        ]
                    ),
                )


if __name__ == "__main__":
    unittest.main(verbosity=2)