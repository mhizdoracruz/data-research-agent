"""
PHASE B3 FOCUSED TEST MODULE 1: NUMERIC STATISTICS & EDGE-CASE HANDLING
(api/test_b3_numeric_stats.py)
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from api.descriptive_stats import DescriptiveAnalysisRequest, DescriptiveStatsEngine
from api.discovery_explorer import InteractiveDatasetExplorer


class TestB3NumericStatistics(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.engine = DescriptiveStatsEngine(explorer=cls.explorer)

    def test_01_exact_moments_quantiles_and_cv(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "numeric_moments.csv"
            # Known distribution: [10, 20, 30, 40, 50] -> mean=30, var=250, sd=15.8114, median=30, IQR=20, CV=52.70%
            pd.DataFrame(
                {
                    "ID": [1, 2, 3, 4, 5],
                    "Measure": [10.0, 20.0, 30.0, 40.0, 50.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            res = self.engine.analyze_session(
                session.session_id,
                DescriptiveAnalysisRequest(selected_variables=["Measure"], include_charts=False),
            )
            self.assertEqual(len(res.numeric_summaries), 1)
            s = res.numeric_summaries[0]
            self.assertEqual(s.count, 5)
            self.assertEqual(s.missing, 0)
            self.assertAlmostEqual(s.mean, 30.0, places=4)
            self.assertAlmostEqual(s.variance, 250.0, places=4)
            self.assertAlmostEqual(s.std, 15.8114, places=4)
            self.assertAlmostEqual(s.median, 30.0, places=4)
            self.assertAlmostEqual(s.iqr, 20.0, places=4)
            self.assertAlmostEqual(s.cv_pct or 0.0, 52.7, places=2)

    def test_02_zero_variance_zero_mean_and_non_numeric_coercion_warnings(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "numeric_edges.csv"
            pd.DataFrame(
                {
                    "Constant_Col": [7.5, 7.5, 7.5, 7.5],
                    "Zero_Mean_Col": [-10.0, -5.0, 5.0, 10.0],
                    "Dirty_Numeric": [12.0, "N/A_str", 18.0, 24.0],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            # Force Dirty_Numeric profile role to numeric_continuous to verify coercion reporting
            for p in session.variable_profiles:
                if p.name == "Dirty_Numeric":
                    p.semantic_role = "numeric_continuous"
            self.explorer.save_session(session)

            res = self.engine.analyze_session(
                session.session_id,
                DescriptiveAnalysisRequest(include_charts=False),
            )
            by_col = {s.column: s for s in res.numeric_summaries}
            self.assertEqual(by_col["Constant_Col"].std, 0.0)
            self.assertIsNone(by_col["Constant_Col"].skewness)
            self.assertIsNone(by_col["Zero_Mean_Col"].cv_pct)
            self.assertEqual(by_col["Dirty_Numeric"].non_numeric_coerced, 1)
            self.assertEqual(by_col["Dirty_Numeric"].count, 3)

            codes = {w.code for w in res.warnings}
            self.assertIn("ZERO_VARIANCE", codes)
            self.assertIn("CV_UNDEFINED_ZERO_MEAN", codes)
            self.assertIn("NON_NUMERIC_VALUES_COERCED", codes)


if __name__ == "__main__":
    unittest.main(verbosity=2)