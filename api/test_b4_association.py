"""
PHASE B4.1 FOCUSED TEST MODULE 6: CORRELATION & CATEGORICAL ASSOCIATION EDGE CASES
(api/test_b4_association.py)
"""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from api.discovery_explorer import InteractiveDatasetExplorer
from api.method_recommender import (
    MethodExecutionSpec,
    StatisticalExecutionRequest,
    UserControlledAnalysisEngine,
)


class TestB4AssociationEdgeCases(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.explorer = InteractiveDatasetExplorer()
        cls.engine = UserControlledAnalysisEngine(explorer=cls.explorer)

    def test_01_constant_variable_and_insufficient_pairwise_n_in_correlation(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b4_corr_edges.csv"
            pd.DataFrame(
                {
                    "A": [1.0, 2.0, 3.0, 4.0, 5.0],
                    "Const_B": [9.0, 9.0, 9.0, 9.0, 9.0],
                    "Sparse_C": [10.0, 20.0, None, None, None],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)
            res = self.engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(
                            method_id="correlation_analysis",
                            parameters={"variables": ["A", "Const_B", "Sparse_C"]},
                        )
                    ]
                ),
            )
            r0 = res.results[0]
            self.assertEqual(r0.summary_metrics["pairs_defined"], 0)
            for row in r0.result_table:
                self.assertIsNone(row["Pearson_r"])
                self.assertIsNone(row["Spearman_rho"])
            self.assertGreaterEqual(len(r0.assumption_warnings), 2)

    def test_02_categorical_association_rejects_single_level_and_warns_on_low_expected_counts(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            csv_path = Path(tmpdir) / "b4_cat_edges.csv"
            pd.DataFrame(
                {
                    "SingleLevel": ["OnlyOne"] * 6,
                    "Group": ["G1", "G1", "G2", "G2", "G3", "G3"],
                    "Status": ["Yes", "No", "Yes", "No", "Yes", "No"],
                }
            ).to_csv(csv_path, index=False)

            session = self.explorer.create_session_from_local_file(csv_path)

            with self.assertRaises(ValueError):
                self.engine.execute_selected_methods(
                    session.session_id,
                    StatisticalExecutionRequest(
                        selected_methods=[
                            MethodExecutionSpec(
                                method_id="categorical_association",
                                parameters={"row_variable": "SingleLevel", "col_variable": "Status"},
                            )
                        ]
                    ),
                )

            res = self.engine.execute_selected_methods(
                session.session_id,
                StatisticalExecutionRequest(
                    selected_methods=[
                        MethodExecutionSpec(
                            method_id="categorical_association",
                            parameters={"row_variable": "Group", "col_variable": "Status"},
                        )
                    ]
                ),
            )
            self.assertTrue(any("expected count < 5" in w for w in res.results[0].assumption_warnings))


if __name__ == "__main__":
    unittest.main(verbosity=2)