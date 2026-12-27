"""
PHASE B3 FOCUSED TEST MODULE 3: PAIRWISE PEARSON & SPEARMAN CORRELATIONS
(api/test_b3_correlation.py)
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from api.descriptive_stats import DescriptiveAnalysisRequest, DescriptiveStatsEngine
from api.discovery_explorer import InteractiveDatasetExplorer


class TestB3CorrelationAnalysis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.engine = DescriptiveStatsEngine(explorer=cls.explorer)

    def test_01_pearson_spearman_and_pairwise_observation_counts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "corr_pairwise.csv"
            # Monotonic non-linear relation between X and Y_Exp, plus partial missingness in Z
            pd.DataFrame(
                {
                    "X": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0],
                    "Y_Exp": [1.0, 4.0, 9.0, 16.0, 25.0, 36.0],
                    "Z_Sparse": [10.0, 20.0, 30.0, None, None, None],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            res = self.engine.analyze_session(
                session.session_id,
                DescriptiveAnalysisRequest(include_charts=False),
            )

            self.assertIsNotNone(res.pearson_correlation)
            self.assertIsNotNone(res.spearman_correlation)

            # Spearman rho for strictly monotonic X vs X^2 must be exactly 1.0
            self.assertAlmostEqual(res.spearman_correlation.matrix[0][1] or 0.0, 1.0, places=4)
            self.assertLess(res.pearson_correlation.matrix[0][1] or 1.0, 1.0)

            # Pairwise N between X (6 non-null) and Z_Sparse (3 non-null) must be 3
            self.assertEqual(res.pearson_correlation.pairwise_n_matrix[0][0], 6)
            self.assertEqual(res.pearson_correlation.pairwise_n_matrix[0][2], 3)
            self.assertEqual(res.pearson_correlation.pairwise_n_matrix[2][2], 3)
            self.assertTrue(any(w.code == "LOW_PAIRWISE_CORRELATION_N" for w in res.warnings))


if __name__ == "__main__":
    unittest.main(verbosity=2)