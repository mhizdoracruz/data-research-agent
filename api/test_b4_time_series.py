"""
PHASE B4.1 FOCUSED TEST MODULE 3: TIME-SERIES, CHRONOLOGICAL SORTING, DUPLICATE POLICY & ADF STABILITY
(api/test_b4_time_series.py)
"""

from __future__ import annotations

import tempfile
import unittest
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

from api.discovery_explorer import InteractiveDatasetExplorer
from api.method_recommender import (
    MethodExecutionSpec,
    StatisticalExecutionRequest,
    UserControlledAnalysisEngine,
)


class TestB4TimeSeriesAndADFStability(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.engine = UserControlledAnalysisEngine(explorer=cls.explorer)

    def test_01_chronological_sorting_and_duplicate_timestamp_policy(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b4_ts_dups.csv"
            pd.DataFrame(
                {
                    "Year": [2023, 2020, 2020, 2021, 2022, 2019, 2018],
                    "Output": [70.0, 38.0, 42.0, 50.0, 60.0, 30.0, 20.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)

            with self.assertRaises(ValueError):
                self.engine.execute_selected_methods(
                    session.session_id,
                    StatisticalExecutionRequest(
                        selected_methods=[
                            MethodExecutionSpec(
                                method_id="time_series_trend_and_breaks",
                                parameters={"time_column": "Year", "target_column": "Output"},
                            )
                        ]
                    ),
                )

            res = self.engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(
                            method_id="time_series_trend_and_breaks",
                            parameters={
                                "time_column": "Year",
                                "target_column": "Output",
                                "duplicate_policy": "mean",
                            },
                        )
                    ]
                ),
            )
            r0 = res.results[0]
            self.assertEqual(r0.sample_size_used, 6)
            self.assertAlmostEqual(r0.summary_metrics["ols_slope_per_period"], 10.0, places=3)
            self.assertEqual(r0.summary_metrics["adf_status"], "omitted_insufficient_sample_size")
            self.assertIsNone(r0.summary_metrics["adf_statistic"])

    def test_02_degenerate_constant_and_alternating_series_emit_structured_adf_warnings_without_singular_matrix(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b4_ts_degenerate.csv"
            n = 16
            pd.DataFrame(
                {
                    "Year": list(range(2010, 2010 + n)),
                    "Constant_Series": [50.0] * n,
                    "Exact_Linear_Series": [10.0 + 2.5 * i for i in range(n)],
                    "Alternating_Diff_Series": [88.0 - 1.8 * i - (3.0 if i % 2 == 1 else 0.0) for i in range(n)],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)

            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always")
                res = self.engine.execute_selected_methods(
                    session.session_id,
                    StatisticalExecutionRequest(
                        selected_methods=[
                            MethodExecutionSpec(
                                method_id="time_series_trend_and_breaks",
                                parameters={"time_column": "Year", "target_column": "Constant_Series"},
                            ),
                            MethodExecutionSpec(
                                method_id="time_series_trend_and_breaks",
                                parameters={"time_column": "Year", "target_column": "Exact_Linear_Series"},
                            ),
                            MethodExecutionSpec(
                                method_id="time_series_trend_and_breaks",
                                parameters={"time_column": "Year", "target_column": "Alternating_Diff_Series"},
                            ),
                        ]
                    ),
                )

            singular_warnings = [w for w in caught if "SingularMatrix" in str(w.category.__name__)]
            self.assertEqual(len(singular_warnings), 0)

            const_res, lin_res, alt_res = res.results
            self.assertEqual(const_res.summary_metrics["adf_status"], "omitted_constant_series")
            self.assertIsNone(const_res.summary_metrics["adf_statistic"])
            self.assertEqual(lin_res.summary_metrics["adf_status"], "omitted_constant_first_differences")
            self.assertIsNone(lin_res.summary_metrics["adf_statistic"])
            self.assertIn(alt_res.summary_metrics["adf_status"], ("computed", "omitted_rank_deficient_design"))
            self.assertIn("chow_bonferroni_p_value", alt_res.summary_metrics)

    def test_03_valid_stochastic_series_computes_adf_cleanly(self):
        rng = np.random.default_rng(123)
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b4_ts_valid_adf.csv"
            n = 30
            y = np.cumsum(rng.normal(0.5, 1.2, n)) + 100.0
            pd.DataFrame(
                {
                    "Date": pd.date_range("2020-01-01", periods=n, freq="ME").strftime("%Y-%m-%d"),
                    "Index_Val": np.round(y, 4),
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            res = self.engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(
                            method_id="time_series_trend_and_breaks",
                            parameters={"time_column": "Date", "target_column": "Index_Val"},
                        )
                    ]
                ),
            )
            metrics = res.results[0].summary_metrics
            self.assertEqual(metrics["adf_status"], "computed")
            self.assertIsInstance(metrics["adf_statistic"], float)
            self.assertIsInstance(metrics["adf_p_value"], float)


if __name__ == "__main__":
    unittest.main(verbosity=2)